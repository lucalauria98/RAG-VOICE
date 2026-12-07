"""Eigener Voice-Dienst: FastAPI auf 127.0.0.1, nimmt WebRTC-Verbindungen an und startet je Verbindung eine Pipeline.

Start:  .venv/bin/python -m voice.dienst [--port 7860]
Endpunkte (nur lokal, der RAG-Server leitet sie später durch):
  GET   /status   Zustand als JSON
  POST  /offer    WebRTC-Angebot (SDP), Antwort wie beim Pipecat-Runner
  PATCH /offer    ICE-Kandidaten nachreichen
Das Offer-/ICE-Handling entspricht `pipecat/runner/run.py` (Pipecat 1.18, `SmallWebRTCRequestHandler`).
Ohne ICE-Server gibt es nur Host-Kandidaten, die Verbindung bleibt also auf diesem Rechner.
"""
import argparse
import asyncio
import os
import sys
import time
import uuid

from voice import sprachdienste  # lädt auch voice/.env

HOST = "127.0.0.1"
STANDARD_RAG_URL = "http://127.0.0.1:8000"

_sitzungen: dict[str, asyncio.Task] = {}
_gestartet = time.time()


def app_bauen(rag_url: str, port: int):
    from fastapi import FastAPI, HTTPException
    from loguru import logger
    from pipecat.runner.types import SmallWebRTCRunnerArguments
    from pipecat.transports.smallwebrtc.request_handler import (
        SmallWebRTCPatchRequest,
        SmallWebRTCRequest,
        SmallWebRTCRequestHandler,
    )

    from voice.voice_agent import pipeline_bauen

    app = FastAPI(title="Frag den Boss – Voice-Dienst", docs_url=None, redoc_url=None)
    handler = SmallWebRTCRequestHandler()  # keine ICE-Server: nur Host-Kandidaten

    async def sitzung_lauf(fabrik, sitzung: str):
        try:
            await fabrik()
        except SystemExit as exc:  # Konfigurationsfehler aus pipeline_bauen
            logger.error(f"Sitzung {sitzung}: {exc}")
        except Exception:
            logger.exception(f"Sitzung {sitzung} abgebrochen")
        finally:
            _sitzungen.pop(sitzung, None)

    @app.get("/status")
    async def status():
        cfg = sprachdienste.konfig()
        return {"dienst": "laeuft", "port": port, "pid": os.getpid(), "anbieter": cfg["anbieter"],
                "sitzungen": len(_sitzungen), "laeuft_seit_s": int(time.time() - _gestartet)}

    @app.post("/offer")
    async def offer(request: SmallWebRTCRequest):
        try:
            sprachdienste.pruefen(sprachdienste.konfig())  # klare Meldung statt stummer Sitzung
        except SystemExit as exc:
            raise HTTPException(status_code=503, detail=str(exc)) from exc
        sitzung = uuid.uuid4().hex[:8]

        async def verbunden(connection):
            args = SmallWebRTCRunnerArguments(webrtc_connection=connection, body=request.request_data,
                                              session_id=sitzung)
            _sitzungen[sitzung] = asyncio.create_task(sitzung_lauf(lambda: pipeline_bauen(args, rag_url), sitzung))

        return await handler.handle_web_request(request=request, webrtc_connection_callback=verbunden)

    @app.patch("/offer")
    async def ice(request: SmallWebRTCPatchRequest):
        await handler.handle_patch_request(request)
        return {"status": "success"}

    return app


def main() -> None:
    import uvicorn
    p = argparse.ArgumentParser(prog="python -m voice.dienst",
                                description="Voice-Dienst für „Frag den Boss“ (nur 127.0.0.1). "
                                            "Der RAG-Server (RAG_URL) muss laufen.")
    p.add_argument("--port", type=int, default=int(sprachdienste.konfig()["dienst"]["port"]))
    a = p.parse_args()
    app = app_bauen(os.getenv("RAG_URL", STANDARD_RAG_URL), a.port)
    uvicorn.run(app, host=HOST, port=a.port, log_level="info")


if __name__ == "__main__":
    sys.exit(main())
