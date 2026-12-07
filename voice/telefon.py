"""Telefon-Port des Voice-Dienstes (Twilio Media Streams). Läuft im Prozess von `voice.dienst` auf 127.0.0.1:<telefon.port>.

NUR dieser Port geht durch den Tunnel (ngrok). Er kennt deshalb bewusst nur:
  POST /twiml    Twilio holt hier die Anweisung (Signatur geprüft) → <Connect><Stream> mit Einmal-Token
  WS   /ws       Media Stream (Token aus den Stream-Parametern, einmal einlösbar, ein Anruf gleichzeitig)
  POST /status   Status-Callback von Twilio (Signatur geprüft)
  GET  /status   nur Lebenszeichen für den RAG-Server (verrät nichts)
Der Anruf wird vom RAG-Server ausgelöst (`voice_telefon.py`); Zustand teilen beide über `voice/telefon_kern.py`.
"""
import asyncio
import json
import os
import re
import time
from types import SimpleNamespace

from voice import sprachdienste, telefon_kern as kern

STANDARD_RAG_URL = "http://127.0.0.1:8000"
HANDSHAKE_S = 10  # so lange darf Twilio für „connected“ und „start“ brauchen


async def _melden(rag_url: str, sitzung: str, typ: str, **daten) -> None:
    import httpx
    from voice.rag_bruecke import ereignis_melden
    async with httpx.AsyncClient() as c:
        await ereignis_melden(c, rag_url, sitzung, typ, **daten)


def app_bauen(rag_url: str):
    from fastapi import FastAPI, Request, Response, WebSocket
    from loguru import logger

    app = FastAPI(title="Frag den Boss – Telefon", docs_url=None, redoc_url=None, openapi_url=None)

    async def signiert(request: Request, pfad: str) -> dict | None:
        """Formularparameter, wenn die Signatur zur eingestellten Tunnel-Adresse passt; sonst None."""
        t = kern.konfig()
        if not (t["aktiv"] and t["token"] and t["tunnel_url"]):
            return None
        form = {k: str(v) for k, v in (await request.form()).items()}
        ok = kern.signatur_ok(t["token"], t["tunnel_url"] + pfad, form, request.headers.get("x-twilio-signature"))
        return form if ok else None

    @app.get("/status")
    async def lebt():
        return {"telefon": "bereit"}

    @app.post("/twiml")
    async def twiml_holen(request: Request):
        if await signiert(request, "/twiml") is None:
            return Response("Forbidden", status_code=403)
        z = kern.zustand_lesen()
        if z.get("zustand") != "gewaehlt" or z.get("token_benutzt") or time.time() > z.get("token_bis", 0):
            return Response("Gone", status_code=410)
        t = kern.konfig()
        return Response(kern.twiml(t["tunnel_url"], z["token"]), media_type="text/xml")

    @app.post("/status")
    async def status_rueckruf(request: Request):
        form = await signiert(request, "/status")
        if form is None:
            return Response("Forbidden", status_code=403)
        z = kern.zustand_lesen()
        status = form.get("CallStatus", "")
        if z and status in kern.ENDE_STATUS:
            grund = kern.ENDE_STATUS[status]
            if z.get("zustand") in kern.LAUFEND:
                kern.beenden(grund)
            await _melden(rag_url, z["sitzung"], "getrennt", grund=grund)
        elif z and status in ("ringing", "in-progress"):
            await _melden(rag_url, z["sitzung"], "anruf", zustand="klingelt" if status == "ringing" else "angenommen")
        return Response(status_code=204)

    @app.websocket("/ws")
    async def media_stream(ws: WebSocket):
        await ws.accept()
        # Handshake: Twilio sendet „connected“, dann „start“ mit den Stream-Parametern
        try:
            async def lesen(n: int) -> list[dict]:
                return [json.loads(await ws.receive_text()) for _ in range(n)]
            nachrichten = await asyncio.wait_for(lesen(2), HANDSHAKE_S)
            start = next((m["start"] for m in nachrichten if m.get("event") == "start"), None)
        except Exception:
            await ws.close(code=1008)
            return
        if not start:
            await ws.close(code=1008)
            return
        z = kern.token_einloesen((start.get("customParameters") or {}).get("token", ""))
        if z is None:  # falsches, abgelaufenes oder schon benutztes Token / kein Anruf aktiv
            logger.warning("Telefon-WebSocket abgelehnt (Token)")
            await ws.close(code=1008)
            return
        stream_sid, call_sid = str(start.get("streamSid", "")), str(start.get("callSid", ""))
        if not (re.fullmatch(r"MZ[0-9a-f]{32}", stream_sid) and re.fullmatch(r"CA[0-9a-f]{32}", call_sid)):
            kern.beenden("fehlgeschlagen")
            await ws.close(code=1008)
            return
        z["call_sid"] = call_sid
        kern.zustand_schreiben(z)
        await _pipeline(ws, rag_url, z, stream_sid, call_sid)

    async def _pipeline(ws: WebSocket, rag_url: str, z: dict, stream_sid: str, call_sid: str) -> None:
        from pipecat.serializers.twilio import TwilioFrameSerializer
        from pipecat.transports.websocket.fastapi import FastAPIWebsocketParams, FastAPIWebsocketTransport

        from voice.voice_agent import pipeline_bauen

        t = kern.konfig()
        sitzung = z["sitzung"]

        async def transport():
            serializer = TwilioFrameSerializer(stream_sid=stream_sid, call_sid=call_sid, account_sid=t["sid"], auth_token=t["token"])
            return FastAPIWebsocketTransport(websocket=ws, params=FastAPIWebsocketParams(
                audio_in_enabled=True, audio_out_enabled=True, add_wav_header=False, serializer=serializer))

        args = SimpleNamespace(body={"sitzung": sitzung}, handle_sigint=False)
        try:
            await pipeline_bauen(args, rag_url, transport_fabrik=transport, kanal="telefon")
        except SystemExit as exc:  # fehlender Mistral-Key o. Ä.
            logger.error(f"Telefon-Sitzung {sitzung}: {exc}")
            await _melden(rag_url, sitzung, "getrennt", grund="fehlgeschlagen", meldung=str(exc)[:200])
            await kern.anruf_beenden(t, call_sid)
        except Exception:
            logger.exception(f"Telefon-Sitzung {sitzung} abgebrochen")
        finally:
            if kern.zustand_lesen().get("zustand") in kern.LAUFEND:
                kern.beenden("aufgelegt")
            await kern.anruf_beenden(t, call_sid)  # falls Twilio noch verbunden ist; sonst folgenlos

    return app


def rag_url() -> str:
    return os.getenv("RAG_URL", STANDARD_RAG_URL)
