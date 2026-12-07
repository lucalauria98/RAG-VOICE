"""Steuerung des Voice-Dienstes (`voice/dienst.py`) aus dem RAG-Server: Start/Stopp, Status, Stimmen, Hörprobe.

Die Oberfläche spricht nur mit Port 8000. WebRTC-Angebote (`/api/voice/offer`) werden 1:1 an den Dienst
(127.0.0.1, eigener Port) weitergereicht. Den Mistral-Key liefert `einstellungen.api_key("mistral")`; er steht nie in Antworten.
Schreibende Endpunkte lehnen fremde `Origin`-/`Host`-Header ab, damit keine fremde Webseite den Dienst bedienen kann.
"""
import asyncio
import base64
import hashlib
import hmac
import json
import os
import secrets
import signal
import subprocess
import sys
import threading
import time
from collections import deque

import httpx
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import einstellungen
from config import DATA, ROOT
from graph import Session

router = APIRouter(prefix="/api/voice")

LOG = DATA / "voice.log"
PID = DATA / "voice.pid"
TOKEN = DATA / "voice_token"
PROBEN = DATA / "voice_proben"
ERLAUBTE_ORIGINS = {"http://localhost:8000", "http://127.0.0.1:8000"}
ERLAUBTE_HOSTS = {"localhost:8000", "127.0.0.1:8000"}
START_FRIST_S = 60
STIMMEN_CACHE_S = 600
PROBE_MAX_ZEICHEN = 300
BUS_HISTORIE = 50  # so viele Ereignisse pro Sitzung bleiben für neu verbundene Zuschauer
BUS_LEERLAUF_S = 3600  # Sitzungen ohne Ereignis und Zuschauer werden danach vergessen

_start_zeit = 0.0
_letzter_fehler = ""
_stimmen_cache: tuple[float, list] = (0.0, [])


def nur_lokal(request: Request) -> None:
    """Abhängigkeit für schreibende Endpunkte: kein fremder Origin, kein fremder Host (DNS-Rebinding)."""
    origin = request.headers.get("origin")
    if origin and origin not in ERLAUBTE_ORIGINS:
        raise HTTPException(403, "Fremder Origin")
    if request.headers.get("host", "") not in ERLAUBTE_HOSTS:
        raise HTTPException(403, "Fremder Host")


def _port() -> int:
    return int(einstellungen.load()["stimme"]["dienst"]["port"])


def _url() -> str:
    return f"http://127.0.0.1:{_port()}"


def _pid_lebt(pid: int) -> bool:
    """Lebt der Prozess und ist es wirklich unser Dienst (nicht eine wiederverwendete PID)?"""
    try:
        os.kill(pid, 0)
        befehl = subprocess.run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True).stdout
    except (ProcessLookupError, PermissionError):
        return False
    return "voice.dienst" in befehl


def _pid_lesen() -> int | None:
    try:
        pid = int(PID.read_text().strip())
    except (FileNotFoundError, ValueError):
        return None
    return pid if _pid_lebt(pid) else None


async def _dienst_status() -> dict | None:
    try:
        async with httpx.AsyncClient() as c:
            r = await c.get(f"{_url()}/status", timeout=1.5)
        return r.json() if r.status_code == 200 else None
    except (httpx.HTTPError, ValueError):
        return None


async def status_holen() -> dict:
    cfg = einstellungen.load()["stimme"]
    antwort = await _dienst_status()
    pid = _pid_lesen() or (antwort or {}).get("pid")
    meldung = ""
    if antwort:
        zustand = "laeuft"
    elif pid and time.time() - _start_zeit < START_FRIST_S:
        zustand = "startet"
    elif pid:
        zustand, meldung = "fehler", "Dienst antwortet nicht (Log: data/voice.log)"
    elif _letzter_fehler:
        zustand, meldung = "fehler", _letzter_fehler
    else:
        zustand = "gestoppt"
    return {"dienst": zustand, "port": cfg["dienst"]["port"], "pid": pid, "anbieter": cfg["anbieter"],
            "extern": einstellungen.ANBIETER.get(cfg["anbieter"], {}).get("url", "").startswith("https://"),
            "stimme_name": cfg["stimme_name"], "meldung": meldung}


@router.get("/status")
async def status() -> dict:
    return await status_holen()


@router.post("/start", dependencies=[Depends(nur_lokal)])
async def start() -> dict:
    global _start_zeit, _letzter_fehler
    if (await status_holen())["dienst"] in ("laeuft", "startet"):
        return await status_holen()
    DATA.mkdir(exist_ok=True)
    TOKEN.write_text(secrets.token_urlsafe(32))  # Dienst → Server (ab 2b.4), nur für den Besitzer lesbar
    TOKEN.chmod(0o600)
    log = open(LOG, "ab")
    proc = subprocess.Popen([sys.executable, "-m", "voice.dienst", "--port", str(_port())], cwd=ROOT,
                            stdout=log, stderr=log, start_new_session=True)
    log.close()
    PID.write_text(str(proc.pid))
    _start_zeit, _letzter_fehler = time.time(), ""
    for _ in range(40):  # bis ~20 s auf die Antwort warten; schlägt der Start fehl, endet der Prozess früh
        await asyncio.sleep(0.5)
        if proc.poll() is not None:
            _letzter_fehler = f"Dienst beendet sich mit Code {proc.returncode} (Log: data/voice.log)"
            PID.unlink(missing_ok=True)
            break
        if await _dienst_status():
            break
    return await status_holen()


@router.post("/stopp", dependencies=[Depends(nur_lokal)])
async def stopp() -> dict:
    global _letzter_fehler
    pid = _pid_lesen() or ((await _dienst_status()) or {}).get("pid")
    if pid:
        os.kill(pid, signal.SIGTERM)
        for _ in range(20):
            await asyncio.sleep(0.25)
            if not _pid_lebt(pid):
                break
        else:
            os.kill(pid, signal.SIGKILL)
    PID.unlink(missing_ok=True)
    _letzter_fehler = ""
    return await status_holen()


# ---------- Stimmen und Hörprobe ----------

def _mistral():
    key = einstellungen.api_key("mistral")
    if not key:
        raise HTTPException(400, "Mistral-API-Key fehlt (Einstellungen oder MISTRAL_API_KEY).")
    from mistralai.client import Mistral
    return Mistral(api_key=key)


def _mistral_fehler(exc: Exception) -> HTTPException:
    code = getattr(exc, "status_code", None)
    if code in (401, 402, 403, 429):
        return HTTPException(502, f"Mistral antwortet mit {code} (Key, Budget oder Limit prüfen).")
    return HTTPException(502, f"Mistral nicht erreichbar ({type(exc).__name__}).")


@router.get("/stimmen")
async def stimmen() -> dict:
    global _stimmen_cache
    if time.time() - _stimmen_cache[0] < STIMMEN_CACHE_S and _stimmen_cache[1]:
        return {"stimmen": _stimmen_cache[1]}
    client, alle, offset = _mistral(), [], 0
    try:
        while True:
            seite = list((await client.audio.voices.list_async(limit=50, offset=offset)).items)
            alle += seite
            offset += len(seite)
            if len(seite) < 50:
                break
    except Exception as exc:
        raise _mistral_fehler(exc) from exc
    liste = [{"id": s.id, "name": s.name, "sprache": ",".join(s.languages or []) or None,
              "geschlecht": s.gender if isinstance(s.gender, str) else None} for s in alle]
    _stimmen_cache = (time.time(), liste)
    return {"stimmen": liste}


class ProbeIn(BaseModel):
    stimme: str
    text: str | None = None
    modell: str | None = None


@router.post("/hoerprobe", dependencies=[Depends(nur_lokal)])
async def hoerprobe(body: ProbeIn) -> Response:
    cfg = einstellungen.load()["stimme"]
    text = (body.text or cfg["saetze"]["begruessung"]).strip()[:PROBE_MAX_ZEICHEN]
    modell = body.modell or cfg["tts_modell"]
    if not text:
        raise HTTPException(400, "Kein Text")
    pfad = PROBEN / (hashlib.sha1(f"{body.stimme}|{modell}|{text}".encode()).hexdigest()[:20] + ".wav")
    if not pfad.exists():  # Cache: dieselbe Probe kostet nur einmal
        try:
            r = await _mistral().audio.speech.complete_async(
                input=text, model=modell, voice_id=body.stimme, response_format="wav", stream=False)
        except HTTPException:
            raise
        except Exception as exc:
            raise _mistral_fehler(exc) from exc
        PROBEN.mkdir(parents=True, exist_ok=True)
        pfad.write_bytes(base64.b64decode(r.audio_data))
    return Response(pfad.read_bytes(), media_type="audio/wav")


# ---------- WebRTC-Proxy ----------

async def _durchreichen(request: Request, methode: str) -> Response:
    try:
        async with httpx.AsyncClient() as c:
            r = await c.request(methode, f"{_url()}/offer", content=await request.body(),
                                headers={"content-type": request.headers.get("content-type", "application/json")},
                                timeout=30)
    except httpx.HTTPError as exc:
        raise HTTPException(503, "Voice-Dienst nicht erreichbar – erst starten.") from exc
    return Response(r.content, status_code=r.status_code, media_type=r.headers.get("content-type", "application/json"))


@router.post("/offer", dependencies=[Depends(nur_lokal)])
async def offer(request: Request) -> Response:
    return await _durchreichen(request, "POST")


@router.patch("/offer", dependencies=[Depends(nur_lokal)])
async def offer_ice(request: Request) -> Response:
    return await _durchreichen(request, "PATCH")


# ---------- Dienst → Server: Token, Fragen, Ereignisse ----------

def token_pruefen(x_voice_token: str | None = Header(default=None)) -> None:
    """Nur der Voice-Dienst kennt das Token (data/voice_token, beim Start erzeugt)."""
    try:
        erwartet = TOKEN.read_text().strip()
    except FileNotFoundError:
        erwartet = ""
    if not erwartet or not x_voice_token or not hmac.compare_digest(erwartet, x_voice_token):
        raise HTTPException(401, "Voice-Token fehlt oder ist falsch.")


class Bus:
    """Ereignisse einer Sitzung: die letzten BUS_HISTORIE für spät Verbundene, dazu eine Warteschlange je Zuschauer."""

    def __init__(self) -> None:
        self.historie: deque = deque(maxlen=BUS_HISTORIE)
        self.zuschauer: list[asyncio.Queue] = []
        self.zaehler = 0
        self.zuletzt = time.time()


_busse: dict[str, Bus] = {}
_sessions: dict[str, Session] = {}


def veroeffentlichen(sitzung: str, ereignis: dict) -> None:
    """Nur im Event-Loop aufrufen (nicht aus Threads)."""
    now = time.time()
    for k in [k for k, b in _busse.items() if now - b.zuletzt > BUS_LEERLAUF_S and not b.zuschauer]:
        _busse.pop(k, None)
    bus = _busse.setdefault(sitzung, Bus())
    bus.zaehler += 1
    bus.zuletzt = now
    ev = {"id": bus.zaehler, "sitzung": sitzung, **ereignis}
    bus.historie.append(ev)
    for q in bus.zuschauer:
        q.put_nowait(ev)


class FrageIn(BaseModel):
    sitzung: str
    text: str
    kanal: str = "browser"  # browser | telefon


@router.post("/frage", dependencies=[Depends(token_pruefen)])
async def frage(body: FrageIn) -> StreamingResponse:
    """Wie /api/chat (NDJSON, gleicher Vertrag), zusätzlich geht jedes Ereignis in den Bus der Sitzung."""
    if not body.text.strip():
        raise HTTPException(400, "Leere Nachricht.")
    session = _sessions.setdefault(body.sitzung, Session(body.sitzung))
    loop = asyncio.get_running_loop()
    ereignisse: asyncio.Queue = asyncio.Queue()
    start = time.perf_counter()

    def ein(ev: dict | None) -> None:  # aus dem Arbeits-Thread
        loop.call_soon_threadsafe(ereignisse.put_nowait, ev)

    def lauf() -> None:
        try:
            ergebnis = session.handle(body.text, on_step=lambda st: ein({"typ": "schritt", "t": round(time.perf_counter() - start, 2), **st}))
            ein({"typ": "fertig", "t": round(time.perf_counter() - start, 2), **ergebnis})
        except Exception as exc:
            ein({"typ": "fehler", "meldung": f"{type(exc).__name__}: {exc}"})
        ein(None)

    async def erzeugen():
        veroeffentlichen(body.sitzung, {"typ": "frage", "text": body.text.strip(), "kanal": body.kanal})
        threading.Thread(target=lauf, daemon=True).start()
        while (ev := await ereignisse.get()) is not None:
            if not (ev.get("typ") == "schritt" and ev.get("schritt") in ("token", "token_reset")):  # Tokens würden die Historie fluten
                veroeffentlichen(body.sitzung, ev)
            yield json.dumps(ev, ensure_ascii=False) + "\n"

    return StreamingResponse(erzeugen(), media_type="application/x-ndjson")


class EreignisIn(BaseModel):
    model_config = {"extra": "allow"}
    sitzung: str
    typ: str


EREIGNIS_TYPEN = {"gesprochen", "barge_in", "verbunden", "getrennt", "anruf"}


@router.post("/ereignis", dependencies=[Depends(token_pruefen)])
async def ereignis(body: EreignisIn) -> dict:
    if body.typ not in EREIGNIS_TYPEN:
        raise HTTPException(400, f"Unbekannter Ereignistyp „{body.typ}“.")
    daten = {k: v for k, v in body.model_dump().items() if k not in ("sitzung", "typ")}
    veroeffentlichen(body.sitzung, {"typ": body.typ, **daten})
    return {"ok": True}


@router.get("/ereignisse")
async def ereignisse(sitzung: str, request: Request, last_event_id: str | None = Header(default=None)) -> StreamingResponse:
    """Server-Sent Events. Nach Wiederverbindung (Last-Event-ID) kommen nur noch neuere Ereignisse."""
    bus = _busse.setdefault(sitzung, Bus())
    try:
        ab = int(last_event_id or 0)
    except ValueError:
        ab = 0
    q: asyncio.Queue = asyncio.Queue()
    for ev in bus.historie:
        if ev["id"] > ab:
            q.put_nowait(ev)
    bus.zuschauer.append(q)

    async def erzeugen():
        try:
            while not await request.is_disconnected():
                try:
                    ev = await asyncio.wait_for(q.get(), 15)
                except asyncio.TimeoutError:
                    yield ": ping\n\n"
                    continue
                yield f"id: {ev['id']}\ndata: {json.dumps(ev, ensure_ascii=False)}\n\n"
        finally:
            if q in bus.zuschauer:
                bus.zuschauer.remove(q)

    return StreamingResponse(erzeugen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.delete("/sitzung/{sitzung}", dependencies=[Depends(token_pruefen)])
async def sitzung_beenden(sitzung: str) -> dict:
    session = _sessions.pop(sitzung, None)
    if session:
        session.reset()
    bus = _busse.get(sitzung)
    if bus and not bus.zuschauer:
        _busse.pop(sitzung, None)
    return {"ok": True}
