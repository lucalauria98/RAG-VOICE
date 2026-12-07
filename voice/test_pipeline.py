"""Pipeline-Test ohne Browser, mit echten Diensten (kostet wenige Cent).

Eine gesprochene Frage (Mistral TTS) läuft durch VAD → STT → RagBruecke → TTS. Geprüft wird,
dass ein Transkript entsteht und Antwort-Audio zurückkommt. RAG-Server und voice/.env nötig.
Start: .venv/bin/python -m voice.test_pipeline
"""
import asyncio
import base64
import os
import struct
import time

import numpy as np
from dotenv import load_dotenv

HIER = os.path.dirname(os.path.abspath(__file__))
load_dotenv(os.path.join(HIER, ".env"))
FRAGE = os.getenv("TEST_FRAGE", "Wie schnell muss ich auf Kundenmails antworten?")


async def soll(rag: str, frage: str) -> list[str]:
    import httpx
    from voice.rag_bruecke import sprechtexte
    async with httpx.AsyncClient() as c:
        return await sprechtexte(c, rag, "test-soll", frage)


async def main() -> None:
    from mistralai.client import Mistral
    from pipecat.audio.vad.silero import SileroVADAnalyzer
    from pipecat.frames.frames import EndFrame, InputAudioRawFrame, OutputAudioRawFrame, TranscriptionFrame
    from pipecat.pipeline.pipeline import Pipeline
    from pipecat.workers.runner import WorkerRunner
    from pipecat.pipeline.task import PipelineParams, PipelineTask
    from pipecat.processors.audio.vad_processor import VADProcessor
    from pipecat.processors.frame_processor import FrameProcessor
    from pipecat.services.mistral.stt import MistralSTTService
    from pipecat.services.mistral.tts import MistralTTSService

    from voice.rag_bruecke import RagBruecke
    from voice.voice_agent import STANDARD_TTS_MODELL, stimme_aufloesen

    key, stimme = os.environ["MISTRAL_API_KEY"], os.environ["MISTRAL_VOICE_ID"]
    stimme = await stimme_aufloesen(key, stimme)
    modell = os.getenv("MISTRAL_TTS_MODELL", STANDARD_TTS_MODELL)
    rag = os.getenv("RAG_URL", "http://127.0.0.1:8000")

    # Frage einsprechen: 24 kHz float32 → 16 kHz int16, danach 2 s Stille für das VAD-Ende
    r = await Mistral(api_key=key).audio.speech.complete_async(
        input=FRAGE, model=modell, voice_id=stimme, response_format="pcm", stream=False)
    f24 = np.frombuffer(base64.b64decode(r.audio_data), dtype="<f4")
    f16 = np.interp(np.arange(0, len(f24), 1.5), np.arange(len(f24)), f24)
    pcm = np.concatenate([np.zeros(8000), f16, np.zeros(32000)])
    pcm = (np.clip(pcm, -1, 1) * 32767).astype("<i2").tobytes()

    ergebnis = {"transkript": [], "audio_bytes": 0, "erster_ton": None, "pcm": b"", "rate": 24000}

    class Rekorder(FrameProcessor):
        def __init__(self, art):
            super().__init__()
            self.art = art

        async def process_frame(self, frame, direction):
            await super().process_frame(frame, direction)
            if self.art == "stt" and isinstance(frame, TranscriptionFrame):
                ergebnis["transkript"].append(frame.text)
            if self.art == "aus" and isinstance(frame, OutputAudioRawFrame):
                ergebnis["audio_bytes"] += len(frame.audio)
                ergebnis["pcm"] += frame.audio
                ergebnis["rate"] = frame.sample_rate
                ergebnis["erster_ton"] = ergebnis["erster_ton"] or time.perf_counter()
            await self.push_frame(frame, direction)

    pipeline = Pipeline([
        VADProcessor(vad_analyzer=SileroVADAnalyzer()),
        MistralSTTService(api_key=key),
        Rekorder("stt"),
        RagBruecke(rag, "test-pipeline"),
        MistralTTSService(api_key=key, settings=MistralTTSService.Settings(model=modell, voice=stimme)),
        Rekorder("aus"),
    ])
    task = PipelineTask(pipeline, params=PipelineParams(audio_in_sample_rate=16000))

    async def einspeisen():
        await asyncio.sleep(1.5)
        t0 = time.perf_counter()
        for i in range(0, len(pcm), 640):  # 20-ms-Blöcke in Echtzeit
            await task.queue_frames([InputAudioRawFrame(pcm[i:i + 640], 16000, 1)])
            await asyncio.sleep(0.02)
        for _ in range(300):  # bis zu 30 s auf die Antwort warten
            await asyncio.sleep(0.1)
            if ergebnis["audio_bytes"] > 24000 * 2 * 2:  # > 2 s Antwort-Audio
                break
        await asyncio.sleep(3)
        await task.queue_frame(EndFrame())

    einspeiser = asyncio.create_task(einspeisen())
    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(task)
    await runner.run()
    await einspeiser
    print("\nTranskript:", ergebnis["transkript"])
    print(f"Antwort-Audio: {ergebnis['audio_bytes'] / 48000:.1f} s")
    assert ergebnis["transkript"], "kein Transkript"
    assert ergebnis["audio_bytes"] > 48000, "keine Antwort gesprochen"
    # Rücktranskription: wurde die Antwort bis zum letzten Wort gesprochen?
    import io
    import wave
    buf = io.BytesIO()
    w = wave.open(buf, "wb")
    w.setnchannels(1); w.setsampwidth(2); w.setframerate(ergebnis["rate"])
    w.writeframes(ergebnis["pcm"] + b"\0\0" * ergebnis["rate"])
    w.close()
    t = await Mistral(api_key=key).audio.transcriptions.complete_async(
        model="voxtral-mini-latest", file={"file_name": "a.wav", "content": buf.getvalue()}, language="de")
    print("Gesprochen:", t.text)
    print("Soll      :", " ".join(await soll(rag, FRAGE)))
    print("Pipeline-Test bestanden.")


if __name__ == "__main__":
    asyncio.run(main())
