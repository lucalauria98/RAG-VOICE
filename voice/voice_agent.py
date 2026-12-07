"""Voice Agent für „Frag den Boss“ – Browser-Sprachtest (Phase 2).

Läuft als eigener Prozess und spricht über HTTP mit dem RAG-Server (der muss laufen).
Pipeline: SmallWebRTC → Silero-VAD → Mistral STT → RagBruecke → Mistral TTS → Browser.

Start:   .venv/bin/python -m voice.voice_agent      (dann http://localhost:7860 öffnen)
Hilfe:   .venv/bin/python -m voice.voice_agent --help
"""
from __future__ import annotations

import argparse
import asyncio
import base64
import hashlib
import os
import re
import struct
import sys
import uuid

from voice import sprachdienste  # lädt auch voice/.env

HIER = os.path.dirname(os.path.abspath(__file__))

STANDARD_RAG_URL = "http://127.0.0.1:8000"
STANDARD_TTS_MODELL = "voxtral-mini-tts-3"  # -2603 kennt Stimmen wie „Heidi“ nicht
GRUSS = "Hallo, hier ist der digitale Assistent. Ich bin eine KI. Was möchtest du wissen?"
NOTFALL_SATZ = "Entschuldigung, ich bin gerade nicht erreichbar. Bitte versuche es später noch einmal."
AUFWAERMFRAGE = "Wie schnell muss ich auf Kundenmails antworten?"
LIMIT_CODES = ("402", "429")  # Mistral: kein Budget / zu viele Anfragen


# ---------- Notfallsatz (vorab gespeichert, damit er auch ohne TTS-Zugang klingt) ----------

def notfall_pfad(stimme: str, satz: str = NOTFALL_SATZ) -> str:
    kurz = hashlib.sha1(satz.encode()).hexdigest()[:6]  # geänderter Satz → neue Datei
    return os.path.join(HIER, f"notfall_{stimme[:8]}_{kurz}.pcm")  # int16, 24 kHz, mono (nicht im Git)


async def notfall_sichern(api_key: str, stimme: str, modell: str, satz: str = NOTFALL_SATZ) -> str | None:
    """Erzeugt den Notfallsatz einmalig. Bei Fehler (z. B. 402) bleibt er aus, der Agent läuft trotzdem."""
    pfad = notfall_pfad(stimme, satz)
    if os.path.exists(pfad):
        return pfad
    try:
        from mistralai.client import Mistral
        r = await Mistral(api_key=api_key).audio.speech.complete_async(
            input=satz, model=modell, voice_id=stimme, response_format="pcm", stream=False)
        roh = base64.b64decode(r.audio_data)
        n = len(roh) // 4
        with open(pfad, "wb") as f:
            f.write(struct.pack(f"<{n}h", *(max(-32768, min(32767, int(x * 32767)))
                                            for x in struct.unpack(f"<{n}f", roh[: n * 4]))))
        return pfad
    except Exception as exc:
        print(f"Hinweis: Notfallsatz nicht erzeugt ({type(exc).__name__})", file=sys.stderr)
        return None


async def stimme_aufloesen(api_key: str, wert: str) -> str:
    """Akzeptiert die ID, den Namen („Heidi“) oder den Dateinamen der Hörprobe („Heidi_01a0f318“).

    Liefert die echte Voice-ID oder bricht mit Liste der passenden Stimmen ab.
    """
    from mistralai.client import Mistral
    client, stimmen, offset = Mistral(api_key=api_key), [], 0
    while True:
        seite = list((await client.audio.voices.list_async(limit=50, offset=offset)).items)
        stimmen += seite
        offset += len(seite)
        if len(seite) < 50:
            break
    w = wert.strip().lower()
    for st in stimmen:
        if w in (st.id.lower(), st.name.lower()) or w == f"{st.name}_{st.id[:8]}".lower().replace(" ", "_"):
            return st.id
    import re
    for st in stimmen:  # Dateiname der Hörprobe: Sonderzeichen wurden zu „_“
        if w == re.sub(r"[^a-z0-9_-]+", "_", f"{st.name}_{st.id[:8]}".lower()):
            return st.id
    raise SystemExit(f"MISTRAL_VOICE_ID „{wert}“ ist keine bekannte Stimme. Gültig sind die ID (z. B. "
                     f"{stimmen[0].id}) oder der Name (z. B. „{stimmen[0].name}“). Liste: python -m voice.stimmproben --liste --alle")


# ---------- Pipeline ----------

def pipeline_bauen(runner_args, rag_url: str, transport_fabrik=None, kanal: str = "browser", cfg: dict | None = None):
    """Importe stehen hier drin, damit `--help` ohne Pipecat-Start schnell bleibt.

    `transport_fabrik` (async, ohne Argumente) liefert einen anderen Transport, z. B. das Telefon; ohne sie gilt WebRTC.
    """
    from loguru import logger
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.frames.frames import EndFrame, ErrorFrame, OutputAudioRawFrame, TTSSpeakFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.pipeline.task import PipelineParams
    from pipecat.pipeline.worker import PipelineWorker
    from pipecat.processors.audio.vad_processor import VADProcessor
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
    from pipecat.runner.utils import create_transport
    from pipecat.transports.base_transport import TransportParams

    from voice.rag_bruecke import RagBruecke, antwort_holen, ereignis_melden, sitzung_beenden

    cfg = cfg or sprachdienste.konfig()  # pro Verbindung neu gelesen: Änderungen gelten ab dem nächsten Gespräch
    sprachdienste.pruefen(cfg)
    api_key, stimme = cfg["api_key"], cfg["stimme"]
    modell, saetze = cfg["tts_modell"], cfg["saetze"]

    gewuenscht = (runner_args.body or {}).get("sitzung", "") if isinstance(runner_args.body, dict) else ""
    # Die Oberfläche nennt ihre Sitzungs-ID, damit sie die Ereignisse dieses Gesprächs abonnieren kann
    anruf_id = gewuenscht if re.fullmatch(r"[A-Za-z0-9_-]{4,64}", str(gewuenscht)) else f"voice-{uuid.uuid4().hex[:8]}"

    class FehlerWaechter(FrameProcessor):
        """Sieht alle Fehler von STT/TTS (laufen upstream). Bei 402/429: Notfallsatz, dann sauberes Ende."""

        def __init__(self):
            super().__init__()
            self.task: PipelineWorker | None = None
            self._ausgeloest = False

        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if isinstance(frame, ErrorFrame) and not self._ausgeloest and any(c in str(frame.error) for c in LIMIT_CODES):
                self._ausgeloest = True
                logger.error("Mistral meldet Limit/Budget (402/429) – spiele Notfallsatz und beende.")
                asyncio.create_task(self._notfall())
            await self.push_frame(frame, direction)

        async def _notfall(self):
            pfad = notfall_pfad(stimme, saetze["notfall"])
            frames = []
            if os.path.exists(pfad):
                frames.append(OutputAudioRawFrame(open(pfad, "rb").read(), 24000, 1))
            await self.task.queue_frames(frames + [EndFrame()])

    async def aufwaermen():
        """Dummy-Frage: lädt Modell und Reranker im RAG vor, damit der erste Anruf nicht ins Timeout läuft."""
        import httpx
        async with httpx.AsyncClient() as c:
            try:
                await antwort_holen(c, rag_url, f"aufwaermen-{anruf_id}", AUFWAERMFRAGE, timeout=90)
                logger.info("RAG aufgewärmt.")
            except Exception as exc:
                logger.warning(f"Aufwärmen fehlgeschlagen ({exc}) – läuft der RAG-Server?")
            await sitzung_beenden(c, rag_url, f"aufwaermen-{anruf_id}")

    async def starten():
        nonlocal stimme
        stimme = await stimme_aufloesen(api_key, stimme)
        transport = await transport_fabrik() if transport_fabrik else await create_transport(runner_args, {
            "webrtc": lambda: TransportParams(audio_in_enabled=True, audio_out_enabled=True)})
        waechter = FehlerWaechter()
        pipeline = Pipeline([
            transport.input(),
            waechter,
            VADProcessor(vad_analyzer=SileroVADAnalyzer()),
            sprachdienste.stt(cfg),
            RagBruecke(rag_url, anruf_id, cfg=cfg, kanal=kanal),
            sprachdienste.tts(cfg, stimme),
            transport.output(),
        ])
        task = PipelineWorker(pipeline, params=PipelineParams(enable_metrics=True))
        waechter.task = task

        async def melden(typ: str):
            import httpx
            async with httpx.AsyncClient() as c:
                await ereignis_melden(c, rag_url, anruf_id, typ)

        gemeldet = {"verbunden": False}

        @transport.event_handler("on_client_connected")
        async def _verbunden(_transport, _client):
            if gemeldet["verbunden"]:  # der Transport meldet die Verbindung mehrfach (Audio-/Datenkanal): nur einmal begrüßen
                return
            gemeldet["verbunden"] = True
            await melden("verbunden")
            await task.queue_frames([TTSSpeakFrame(saetze["begruessung"])])

        @transport.event_handler("on_client_disconnected")
        async def _getrennt(_transport, _client):
            await melden("getrennt")
            await task.cancel()

        asyncio.create_task(aufwaermen())
        asyncio.create_task(notfall_sichern(api_key, stimme, modell, saetze["notfall"]))
        from pipecat.workers.runner import WorkerRunner
        runner = WorkerRunner(handle_sigint=runner_args.handle_sigint)
        await runner.add_workers(task)
        await runner.run()

    return starten()


async def bot(runner_args):
    """Einstieg für den Pipecat-Runner (pro Browser-Verbindung einmal)."""
    await pipeline_bauen(runner_args, os.getenv("RAG_URL", STANDARD_RAG_URL))


def parser_bauen() -> argparse.ArgumentParser:
    return argparse.ArgumentParser(
        prog="python -m voice.voice_agent",
        description="Voice Agent für „Frag den Boss“. Öffnet einen Test-Server für den Browser "
                    "(Standard: http://localhost:7860). Der RAG-Server (RAG_URL, Standard "
                    f"{STANDARD_RAG_URL}) muss laufen. Konfiguration: Einstellungen (Abschnitt „stimme“), Fallback voice/.env.")


def main() -> None:
    from pipecat.runner.run import main as runner_main
    runner_main(parser_bauen())


if __name__ == "__main__":
    main()
