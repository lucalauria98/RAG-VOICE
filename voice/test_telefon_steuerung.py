"""Test von /api/voice/anruf und /auflegen gegen ein gefälschtes Twilio-REST (lokaler Mini-Server, kein echter Anruf).

Start: .venv/bin/python -m voice.test_telefon_steuerung
"""
import json
import pathlib
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.parse import parse_qs

import einstellungen
from voice import telefon_kern as kern

SID, TOKEN = "AC" + "1" * 32, "geheimer-auth-token"
CALL = "CA" + "2" * 32
aufrufe: list[dict] = []
antwort = {"code": 201, "body": {"sid": CALL}}


class FakeTwilio(BaseHTTPRequestHandler):
    def do_POST(self):
        roh = self.rfile.read(int(self.headers.get("content-length", 0))).decode()
        aufrufe.append({"pfad": self.path, "auth": self.headers.get("authorization"), "daten": parse_qs(roh)})
        body = json.dumps(antwort["body"]).encode()
        self.send_response(antwort["code"]); self.send_header("content-type", "application/json"); self.end_headers(); self.wfile.write(body)

    def log_message(self, *a):
        pass


def main() -> None:
    srv = HTTPServer(("127.0.0.1", 0), FakeTwilio)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    kern.API = f"http://127.0.0.1:{srv.server_port}"
    from fastapi.testclient import TestClient
    import server, voice_telefon

    async def bereit(port):
        return True
    voice_telefon._port_bereit = bereit

    with tempfile.TemporaryDirectory() as d:
        einstellungen.SETTINGS_PATH = pathlib.Path(d) / "e.json"
        kern.ZUSTAND = pathlib.Path(d) / "anruf.json"
        c = TestClient(server.app, base_url="http://localhost:8000")
        ok = {"Origin": "http://localhost:8000"}

        r = c.post("/api/voice/anruf", headers=ok)
        assert r.status_code == 400 and "nicht aktiviert" in r.json()["detail"], r.text
        r = c.put("/api/einstellungen", json={"telefon": {"ziel_nummer": "12345"}})
        assert r.status_code == 400, r.text
        c.put("/api/einstellungen", json={"telefon": {"aktiv": True, "ziel_nummer": "+491701234567", "absender_nummer": "+15005550006",
                                                      "tunnel_url": "https://t.ngrok-free.app", "max_minuten": 3},
                                          "schluessel": {"twilio_sid": SID, "twilio_token": TOKEN}})
        assert TOKEN not in c.get("/api/einstellungen").text and TOKEN not in c.get("/api/voice/telefon").text
        st = c.get("/api/voice/telefon").json()
        assert st["aktiv"] and st["bereit"] and not st["laeuft"] and st["ziel_ende"] == "4567", st
        print("ok   Status: bereit, Zielnummer nur als Endung, Token nirgends in Antworten")

        assert c.post("/api/voice/anruf", headers={"Origin": "https://boese.de"}).status_code == 403
        assert c.post("/api/voice/anruf", json={"ziel_nummer": "+49999"}, headers={**ok, "Host": "evil.de"}).status_code == 403
        r = c.post("/api/voice/anruf", json={"ziel_nummer": "+49999"}, headers=ok)  # fremde Nummer im Body wird ignoriert
        assert r.status_code == 200, r.text
        a = aufrufe[-1]
        assert a["pfad"] == f"/2010-04-01/Accounts/{SID}/Calls.json" and a["auth"].startswith("Basic ")
        assert a["daten"]["To"] == ["+491701234567"] and a["daten"]["From"] == ["+15005550006"]
        assert a["daten"]["Url"] == ["https://t.ngrok-free.app/twiml"] and a["daten"]["TimeLimit"] == ["180"]
        assert r.json()["sitzung"].startswith("tel-") and "token" not in json.dumps(r.json())
        print("ok   Anruf: nur Zielnummer aus den Einstellungen, TimeLimit 180 s, Basic-Auth, Antwort ohne Token")

        assert c.post("/api/voice/anruf", headers=ok).status_code == 409
        assert c.get("/api/voice/telefon").json()["laeuft"]
        r = c.post("/api/voice/auflegen", headers=ok)
        assert aufrufe[-1]["pfad"].endswith(f"/Calls/{CALL}.json") and aufrufe[-1]["daten"]["Status"] == ["completed"]
        assert not c.get("/api/voice/telefon").json()["laeuft"]
        assert c.post("/api/voice/anruf", headers=ok).status_code == 409, "10-s-Sperre"
        print("ok   zweiter Anruf 409, Auflegen beendet bei Twilio und lokal, Sperre nach dem Ende")

        kern.zustand_schreiben({**kern.zustand_lesen(), "beendet_um": time.time() - 60})
        antwort.update(code=400, body={"code": 21215, "message": "Geo-Permissions are not enabled"})
        r = c.post("/api/voice/anruf", headers=ok)
        assert r.status_code == 502 and "21215" in r.json()["detail"] and TOKEN not in r.text, r.text
        assert not c.get("/api/voice/telefon").json()["laeuft"]
        print("ok   Twilio-Fehler (Geo-Freigabe) kommt verständlich zurück, Anruf gilt als beendet")


if __name__ == "__main__":
    main()
