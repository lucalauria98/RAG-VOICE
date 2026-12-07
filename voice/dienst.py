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


async def _beide_servern(app, port: int, telefon_app, telefon_port: int | None) -> None:
    """Hauptport immer, Telefon-Port nur wenn aktiviert. Ein Signal beendet beide."""
    import contextlib

    import uvicorn

    haupt = uvicorn.Server(uvicorn.Config(app, host=HOST, port=port, log_level="info"))
    if telefon_app is None:
        await haupt.serve()
        return

    class OhneSignale(uvicorn.Server):  # Signale behandelt nur der Hauptserver
        @contextlib.contextmanager
        def capture_signals(self):
            yield

    tel = OhneSignale(uvicorn.Config(telefon_app, host=HOST, port=telefon_port, log_level="info"))
    tel_task = asyncio.create_task(tel.serve())
    try:
        await haupt.serve()
    finally:
        tel.should_exit = True
        await tel_task


def main() -> None:
    p = argparse.ArgumentParser(prog="python -m voice.dienst",
                                description="Voice-Dienst für „Frag den Boss“ (nur 127.0.0.1). "
                                            "Der RAG-Server (RAG_URL) muss laufen.")
    p.add_argument("--port", type=int, default=int(sprachdienste.konfig()["dienst"]["port"]))
    a = p.parse_args()
    rag_url = os.getenv("RAG_URL", STANDARD_RAG_URL)
    app = app_bauen(rag_url, a.port)
    telefon = sprachdienste.telefon_konfig()
    telefon_app = telefon_port = None
    if telefon["aktiv"]:  # eigener Port, nur er geht durch den Tunnel
        from voice.telefon import app_bauen as telefon_bauen
        telefon_app, telefon_port = telefon_bauen(rag_url), int(telefon["port"])
    asyncio.run(_beide_servern(app, a.port, telefon_app, telefon_port))


if __name__ == "__main__":
    sys.exit(main())
