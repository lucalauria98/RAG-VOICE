"""End-to-End-Test des Telefon-Ports mit gefälschtem Twilio (kein Anruf, keine Twilio-Kosten).

Start (RAG-Server auf Port 8000 muss laufen, Mistral-Key nötig – eine kurze TTS- und STT-Anfrage kostet Cent-Bruchteile):
  .venv/bin/python -m voice.test_telefon
Prüft: Signatur (/twiml, /status), Einmal-Token, Handshake, Begrüßung als µ-law-Audio, eine gesprochene Frage → Antwort-Audio,
Ereignisse im Bus, Aufräumen. Einstellungen und Anrufzustand liegen dabei in einem Temp-Ordner, nichts Echtes wird verändert.
"""
import asyncio
import base64
import json
import pathlib
import tempfile
import threading
import time

import httpx
import numpy as np

import einstellungen
from voice import sprachdienste, telefon_kern as kern

RAG = "http://127.0.0.1:8000"
TUNNEL = "https://test.example.ngrok-free.app"
FRAGE = "Wie schnell muss ich auf Kundenmails antworten?"
TOKEN = "test-auth-token-0123456789"


def ulaw(x16: np.ndarray) -> bytes:
    x = x16.astype(np.int32)
    vorz = np.where(x < 0, 0x80, 0)
    x = np.minimum(np.abs(x), 32635) + 0x84
    exp = np.clip(np.floor(np.log2(x)).astype(int) - 7, 0, 7)
    mant = (x >> (exp + 3)) & 0x0F
    return bytes((~(vorz | (exp << 4) | mant) & 0xFF).astype(np.uint8))


async def frage_als_audio() -> bytes:
    """Die Testfrage per Mistral-TTS sprechen lassen, auf 8 kHz µ-law umrechnen."""
    from mistralai.client import Mistral
    from voice.voice_agent import stimme_aufloesen
    cfg = sprachdienste.konfig()
    stimme = await stimme_aufloesen(cfg["api_key"], cfg["stimme"])
    r = await Mistral(api_key=cfg["api_key"]).audio.speech.complete_async(
        input=FRAGE, model=cfg["tts_modell"], voice_id=stimme, response_format="pcm", stream=False)
    roh = np.frombuffer(base64.b64decode(r.audio_data), dtype="<f4")  # 24 kHz
    acht = roh[: len(roh) // 3 * 3].reshape(-1, 3).mean(axis=1)  # → 8 kHz
    return ulaw((acht * 32767).astype(np.int16))


def sse_sammeln(sitzung: str, ziel: list, stop: threading.Event) -> None:
    with httpx.stream("GET", f"{RAG}/api/voice/ereignisse", params={"sitzung": sitzung}, timeout=None) as r:
        for zeile in r.iter_lines():
            if stop.is_set():
                return
            if zeile.startswith("data: "):
                ziel.append(json.loads(zeile[6:]))


def main() -> None:
    from fastapi.testclient import TestClient
    from voice.telefon import app_bauen

    audio = asyncio.run(frage_als_audio())
    print(f"Testfrage: {len(audio) / 8000:.1f} s Audio")
    with tempfile.TemporaryDirectory() as d:
        einstellungen.SETTINGS_PATH = pathlib.Path(d) / "e.json"
        kern.ZUSTAND = pathlib.Path(d) / "anruf.json"
        einstellungen.save({"telefon": {"aktiv": True, "ziel_nummer": "+491701234567", "absender_nummer": "+15005550006", "tunnel_url": TUNNEL},
                            "schluessel": {"twilio_sid": "AC" + "0" * 32, "twilio_token": TOKEN}})
        client = TestClient(app_bauen(RAG))
        z = kern.neuer_anruf(5)
        sitzung = z["sitzung"]

        # --- öffentliche Endpunkte: Signatur ---
        form = {"CallSid": "CA" + "a" * 32, "To": "+491701234567"}
        assert client.post("/twiml", data=form).status_code == 403, "ohne Signatur muss 403 kommen"
        assert client.post("/twiml", data=form, headers={"X-Twilio-Signature": "falsch"}).status_code == 403
        assert client.post("/status", data={"CallStatus": "completed"}).status_code == 403
        assert client.get("/offer").status_code == 404 and client.post("/offer").status_code in (404, 405), "kein /offer auf dem Telefon-Port"
        sig = kern.signatur(TOKEN, TUNNEL + "/twiml", form)
        r = client.post("/twiml", data=form, headers={"X-Twilio-Signature": sig})
        assert r.status_code == 200 and z["token"] in r.text and "wss://test.example.ngrok-free.app/ws" in r.text, r.text
        print("ok   /twiml: ohne/falsche Signatur 403, gültig 200 mit Stream und Token; /offer existiert nicht")

        # --- WebSocket: falsches Token wird abgewiesen ---
        sid_stream, sid_call = "MZ" + "b" * 32, "CA" + "c" * 32
        def start(token):
            return [json.dumps({"event": "connected", "protocol": "Call", "version": "1.0.0"}),
                    json.dumps({"event": "start", "streamSid": sid_stream, "start": {"streamSid": sid_stream, "callSid": sid_call, "customParameters": {"token": token}}})]
        try:
            with client.websocket_connect("/ws") as ws:
                for m in start("falsch"):
                    ws.send_text(m)
                ws.receive_text()
            raise AssertionError("falsches Token wurde angenommen")
        except Exception as exc:
            assert "AssertionError" not in type(exc).__name__, exc
        assert kern.zustand_lesen()["zustand"] == "gewaehlt"
        print("ok   /ws: falsches Token wird abgewiesen, Anruf bleibt „gewählt“")

        # --- echter Ablauf ---
        ereignisse, stop = [], threading.Event()
        threading.Thread(target=sse_sammeln, args=(sitzung, ereignisse, stop), daemon=True).start()
        time.sleep(0.5)
        ausgang = {"n": 0, "bytes": 0, "letztes": 0.0, "andere": set()}
        with client.websocket_connect("/ws") as ws:
            for m in start(z["token"]):
                ws.send_text(m)

            def leser():
                try:
                    while True:
                        m = json.loads(ws.receive_text())
                        if m.get("event") == "media":
                            ausgang["n"] += 1
                            ausgang["bytes"] += len(base64.b64decode(m["media"]["payload"]))
                            ausgang["letztes"] = time.time()
                        else:
                            ausgang["andere"].add(m.get("event"))
                except Exception:
                    pass
            threading.Thread(target=leser, daemon=True).start()

            t0 = time.time()
            while ausgang["bytes"] < 8000 and time.time() - t0 < 60:  # Begrüßung abwarten (≥ 1 s Audio)
                time.sleep(0.2)
            assert ausgang["bytes"] >= 8000, "keine Begrüßung gekommen"
            print(f"ok   Begrüßung nach {time.time() - t0:.1f} s: {ausgang['bytes'] / 8000:.1f} s Audio (µ-law)")
            while time.time() - ausgang["letztes"] < 2.5:  # Begrüßung ausklingen lassen
                time.sleep(0.2)
            vor = ausgang["bytes"]

            ende_frage = None
            for i in range(0, len(audio) + 8000 * 3, 160):  # Frage, dann 3 s Stille, in Echtzeit
                block = audio[i:i + 160] if i < len(audio) else b"\xff" * 160  # 0xFF = Stille
                block = block.ljust(160, b"\xff")
                ws.send_text(json.dumps({"event": "media", "streamSid": sid_stream, "media": {"payload": base64.b64encode(block).decode(), "track": "inbound"}}))
                if i >= len(audio) and ende_frage is None:
                    ende_frage = time.time()
                time.sleep(0.02)
            t1 = time.time()
            while time.time() - t1 < 60 and not any(e["typ"] == "fertig" for e in ereignisse):
                time.sleep(0.2)
            time.sleep(6)  # Antwort ausspielen lassen
            antwort_s = (ausgang["bytes"] - vor) / 8000
            print(f"     Antwort-Audio: {antwort_s:.1f} s, Ereignisse: {[e['typ'] for e in ereignisse]}")
            fragen = [e for e in ereignisse if e["typ"] == "frage"]
            assert fragen and fragen[0].get("kanal") == "telefon", ereignisse
            print(f"ok   erkannte Frage: „{fragen[0]['text']}“ (Kanal telefon)")
            assert any(e["typ"] == "fertig" for e in ereignisse), "keine Antwort vom RAG"
            assert antwort_s > 1.0, "keine Antwort als Audio"
            print("ok   Antwort vom RAG kam als Telefon-Audio zurück")
        time.sleep(2)
        stop.set()
        arten = [e["typ"] for e in ereignisse]
        assert "verbunden" in arten and "getrennt" in arten, arten
        assert not kern.laeuft(), kern.zustand_lesen()
        print("ok   nach dem Auflegen: Ereignisse verbunden/getrennt, Anrufzustand beendet")
        httpx.delete(f"{RAG}/api/voice/sitzung/{sitzung}", headers={"X-Voice-Token": pathlib.Path('data/voice_token').read_text().strip()})


if __name__ == "__main__":
    main()
