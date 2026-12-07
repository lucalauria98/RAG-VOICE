"""RagBruecke: verbindet das Transkript mit dem RAG-Server (POST /api/chat).

Aufbau:
- Reine Funktionen (`sprechbar`, `saetze`) – ohne Netz testbar.
- `antwort_holen` – streamt NDJSON von /api/chat und liefert erst die fertige Antwort.
- `RagBruecke` – Pipecat-FrameProcessor: Transkript rein, ein TextFrame pro Satz raus.
"""
from __future__ import annotations

import asyncio
import json
import re
import time
from dataclasses import dataclass, field

import httpx

FUELLSATZ = "Moment, ich schaue kurz nach."
FEHLERSATZ = "Da ist gerade etwas schiefgelaufen, versuch es bitte nochmal."
FUELLSATZ_NACH_S = 0.7
TIMEOUT_S = 20.0

# Abkürzungen, nach denen kein Satz endet
_ABKUERZUNGEN = ("z. B.", "d. h.", "u. a.", "z. T.", "ca.", "bzw.", "usw.", "ggf.", "evtl.", "Nr.", "inkl.", "max.", "min.")


# ---------- Reine Textfunktionen ----------

def sprechbar(text: str) -> str:
    """Entfernt Quellenverweise [n] und Markdown. Zahlen und Uhrzeiten bleiben."""
    t = text.replace("\r", "")
    t = re.sub(r"\[\s*\d+(?:\s*[,;–-]\s*\d+)*\s*\]", "", t)       # [1], [1, 2], [1-3]
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)                 # [Text](url) -> Text
    t = re.sub(r"```.*?```", " ", t, flags=re.S)                   # Codeblöcke
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)            # Überschriften
    t = re.sub(r"^\s*>\s?", "", t, flags=re.M)                     # Zitate
    t = re.sub(r"^\s*[-*•+]\s+", "", t, flags=re.M)                # Aufzählungszeichen
    t = re.sub(r"^\s*\d+[.)]\s+", "", t, flags=re.M)               # nummerierte Listen
    t = re.sub(r"^\s*[-=_*]{3,}\s*$", "", t, flags=re.M)           # Trennlinien
    t = t.replace("|", " ")                                        # Tabellen
    t = re.sub(r"(\*\*|__|\*|_|`|~~)", "", t)                      # Hervorhebungen
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\s+([.,;:!?])", r"\1", t)                         # Leerraum vor Satzzeichen
    t = re.sub(r"[ \t]*\n[ \t]*", "\n", t)
    t = re.sub(r"\n{2,}", "\n", t)
    return t.strip()


def saetze(text: str) -> list[str]:
    """Teilt sprechbaren Text in Sätze. Zeilenumbrüche trennen ebenfalls."""
    geschuetzt = text
    for abk in _ABKUERZUNGEN:
        geschuetzt = geschuetzt.replace(abk + " ", abk.replace(" ", "\x01") + "\x02")
    teile: list[str] = []
    for zeile in geschuetzt.split("\n"):
        teile += re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ„\"(0-9])", zeile)
    return [t.replace("\x01", " ").replace("\x02", " ").strip() for t in teile if t.strip()]


def sprechsaetze(text: str) -> list[str]:
    return saetze(sprechbar(text))


# ---------- Verbindung zum RAG ----------

class BrueckenFehler(Exception):
    """Der RAG-Server hat einen Fehler gemeldet, war nicht erreichbar oder zu langsam."""


@dataclass
class RagAntwort:
    text: str
    quellen: list = field(default_factory=list)
    wartet_auf_ja_nein: bool = False


async def antwort_holen(client: httpx.AsyncClient, rag_url: str, sitzung: str, text: str,
                        timeout: float = TIMEOUT_S) -> RagAntwort:
    """Fragt den RAG und gibt erst die fertige Antwort zurück.

    Tokens werden nur gepuffert, `token_reset` leert den Puffer. Gesprochen wird
    ausschließlich der Text aus dem `fertig`-Ereignis, denn Gesprochenes lässt sich nicht zurücknehmen.
    """
    async def lauf() -> RagAntwort:
        async with client.stream("POST", f"{rag_url}/api/chat", json={"sitzung": sitzung, "text": text},
                                 timeout=httpx.Timeout(timeout, connect=5.0)) as r:
            if r.status_code != 200:
                raise BrueckenFehler(f"HTTP {r.status_code}")
            puffer: list[str] = []
            async for zeile in r.aiter_lines():
                if not zeile.strip():
                    continue
                try:
                    e = json.loads(zeile)
                except json.JSONDecodeError:
                    continue
                if e.get("typ") == "fehler":
                    raise BrueckenFehler(e.get("meldung", "unbekannt"))
                if e.get("typ") == "schritt":
                    if e.get("schritt") == "token":
                        puffer.append(e.get("text", ""))
                    elif e.get("schritt") == "token_reset":
                        puffer.clear()
                elif e.get("typ") == "fertig":
                    antwort = e.get("antwort") or "".join(puffer)
                    return RagAntwort(antwort, e.get("quellen") or [], bool(e.get("wartet_auf_ja_nein")))
            raise BrueckenFehler("Stream endete ohne Ergebnis")

    try:
        return await asyncio.wait_for(lauf(), timeout)
    except asyncio.TimeoutError as exc:
        raise BrueckenFehler("Zeitüberschreitung") from exc
    except httpx.HTTPError as exc:
        raise BrueckenFehler(f"{type(exc).__name__}") from exc


def _stimme_konfig() -> dict:
    """Abschnitt "stimme" aus den Einstellungen; ohne lesbare Einstellungen gelten die Konstanten oben."""
    try:
        from voice import sprachdienste
        return sprachdienste.konfig()
    except Exception:
        return {}


async def sprechtexte(client: httpx.AsyncClient, rag_url: str, sitzung: str, text: str,
                      timeout: float = TIMEOUT_S, fehlersatz: str = FEHLERSATZ) -> list[str]:
    """Frage → Liste sprechbarer Sätze. Bei Fehler/Timeout der Fehlersatz.

    Bei `wartet_auf_ja_nein` ist die Rückfrage Teil der Antwort und wird mitgelesen.
    Die Ja/Nein-Antwort des Anrufers geht als normaler Text in dieselbe Sitzung.
    """
    try:
        a = await antwort_holen(client, rag_url, sitzung, text, timeout)
    except BrueckenFehler:
        return [fehlersatz]
    return sprechsaetze(a.text) or [fehlersatz]


async def sitzung_beenden(client: httpx.AsyncClient, rag_url: str, sitzung: str) -> None:
    try:
        await client.delete(f"{rag_url}/api/chat/{sitzung}", timeout=5.0)
    except httpx.HTTPError:
        pass


# ---------- Pipecat-Baustein ----------

try:
    from loguru import logger
    from pipecat.frames.frames import (
        BotStartedSpeakingFrame, BotStoppedSpeakingFrame, Frame, InterruptionFrame,
        LLMFullResponseEndFrame, LLMFullResponseStartFrame, TextFrame, TranscriptionFrame,
        TTSSpeakFrame, VADUserStartedSpeakingFrame, VADUserStoppedSpeakingFrame)
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
except ImportError:  # Tests der reinen Funktionen laufen auch ohne Pipecat
    FrameProcessor = None


if FrameProcessor is not None:
    class RagBruecke(FrameProcessor):
        """Transkript → /api/chat → ein TextFrame pro Satz (Füllsatz nach 700 ms).

        Wartet das Mikrofon-Ende (VAD) ab, misst pro Antwort die Zeiten und macht Barge-in:
        spricht der Nutzer, während der Agent redet oder nachschlägt, wird beides abgebrochen.
        """

        def __init__(self, rag_url: str, sitzung: str, timeout: float | None = None, cfg: dict | None = None, **kwargs):
            super().__init__(**kwargs)
            cfg = cfg or _stimme_konfig()
            self._rag_url = rag_url
            self._sitzung = sitzung
            self._timeout = float(timeout if timeout is not None else cfg.get("zeitlimit_s", TIMEOUT_S))
            self._fuellsatz = cfg.get("saetze", {}).get("fuellsatz", FUELLSATZ)
            self._fehlersatz = cfg.get("saetze", {}).get("fehler", FEHLERSATZ)
            self._fuellsatz_nach_s = float(cfg.get("fuellsatz_nach_s", FUELLSATZ_NACH_S))
            self._client = httpx.AsyncClient()
            self._aufgabe: asyncio.Task | None = None
            self._bot_spricht = False
            self._t_vad_ende = 0.0
            self._t_transkript = 0.0
            self._t_fertig = 0.0
            self._mit_fuellsatz = False
            self._ton_offen = False
            self._frage = ""
            self._ausgabe_laeuft = False

        async def process_frame(self, frame: Frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if isinstance(frame, BotStartedSpeakingFrame):
                self._bot_spricht = True
                if self._ton_offen and direction == FrameDirection.UPSTREAM:
                    self._ton_offen = False
                    self._zeiten_loggen()
            elif isinstance(frame, BotStoppedSpeakingFrame):
                self._bot_spricht = False
            elif isinstance(frame, VADUserStartedSpeakingFrame):
                if self._bot_spricht or (self._aufgabe and not self._aufgabe.done()):
                    logger.info(f"Barge-in: Nutzer spricht (Bot spricht: {self._bot_spricht}) – Ausgabe wird abgebrochen")
                    await self._abbrechen()
                    await self.broadcast_interruption()  # Barge-in: Ton stoppen
            elif isinstance(frame, VADUserStoppedSpeakingFrame):
                self._t_vad_ende = time.perf_counter()
            elif isinstance(frame, InterruptionFrame):
                await self._abbrechen()
            elif type(frame) is TranscriptionFrame and frame.text.strip():  # Mistral setzt `finalized` nicht
                text = frame.text.strip()
                if self._aufgabe and not self._aufgabe.done() and not self._ausgabe_laeuft and self._frage:
                    text = f"{self._frage} {text}"  # Satz wurde vom STT zerteilt und noch nichts beantwortet: zusammenfügen
                    logger.info("Zweites Transkript vor der Antwort – Fragen zusammengefügt")
                await self._abbrechen()
                self._t_transkript = time.perf_counter()
                self._frage = text
                self._ausgabe_laeuft = False
                self._aufgabe = self.create_task(self._beantworten(text))
                return
            await self.push_frame(frame, direction)

        async def _beantworten(self, text: str):
            logger.info(f"Frage: {text}")
            anfrage = asyncio.ensure_future(sprechtexte(self._client, self._rag_url, self._sitzung, text, self._timeout, self._fehlersatz))
            fertig, _ = await asyncio.wait({anfrage}, timeout=self._fuellsatz_nach_s)
            self._mit_fuellsatz = not fertig
            if not fertig:
                await self.push_frame(TTSSpeakFrame(self._fuellsatz))
            try:
                teile = await anfrage
            except asyncio.CancelledError:
                anfrage.cancel()
                raise
            self._t_fertig = time.perf_counter()
            self._ton_offen = True
            self._ausgabe_laeuft = True
            await self.push_frame(LLMFullResponseStartFrame())
            for satz in teile:
                await self.push_frame(TextFrame(satz))
            await self.push_frame(LLMFullResponseEndFrame())

        def _zeiten_loggen(self):
            t = time.perf_counter()
            ms = lambda a, b: f"{(b - a) * 1000:5.0f}" if a and b else "    -"
            logger.info(
                "Zeiten (ms) | Sprechende→Transkript {} | Transkript→fertig {} | fertig→erster Ton {} | "
                "Transkript→erster Ton {} | Füllsatz {}".format(
                    ms(self._t_vad_ende, self._t_transkript), ms(self._t_transkript, self._t_fertig),
                    ms(self._t_fertig, t), ms(self._t_transkript, t), "ja" if self._mit_fuellsatz else "nein"))

        async def _abbrechen(self):
            self._ton_offen = False
            if self._aufgabe and not self._aufgabe.done():
                await self.cancel_task(self._aufgabe)
            self._aufgabe = None

        async def cleanup(self):
            await super().cleanup()
            await self._abbrechen()
            await sitzung_beenden(self._client, self._rag_url, self._sitzung)
            await self._client.aclose()
