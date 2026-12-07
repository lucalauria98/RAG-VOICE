"""Test des Telefonkerns ohne Twilio, ohne Pipecat, ohne Kosten.

Start: .venv/bin/python -m voice.test_telefon_kern     (PYTHONPATH=<Ordner mit twilio-SDK> prüft die Signatur zusätzlich gegen das SDK)
"""
import json
import pathlib
import tempfile
import time
import xml.etree.ElementTree as ET

import einstellungen
from voice import telefon_kern as kern


def test_signatur() -> None:
    url, params = "https://x.ngrok-free.app/twiml", {"CallSid": "CA" + "1" * 32, "To": "+491701234567", "From": "+15005550006"}
    sig = kern.signatur("geheim", url, params)
    assert kern.signatur_ok("geheim", url, params, sig)
    assert not kern.signatur_ok("anderer", url, params, sig)
    assert not kern.signatur_ok("geheim", url + "x", params, sig)
    assert not kern.signatur_ok("geheim", url, {**params, "To": "+49"}, sig)
    assert not kern.signatur_ok("geheim", url, params, None) and not kern.signatur_ok("", url, params, sig)
    try:  # Gegenprobe mit dem offiziellen SDK, falls vorhanden
        from twilio.request_validator import RequestValidator
    except ImportError:
        print("  (twilio-SDK nicht vorhanden: Gegenprobe übersprungen)")
        return
    assert RequestValidator("geheim").compute_signature(url, params) == sig
    assert RequestValidator("geheim").validate(url, params, sig)
    print("  Signatur stimmt mit dem Twilio-SDK überein")


def test_twiml() -> None:
    x = ET.fromstring(kern.twiml("https://x.ngrok-free.app", 'tok"<&>'))
    s = x.find("./Connect/Stream")
    assert s.get("url") == "wss://x.ngrok-free.app/ws"
    assert s.find("Parameter").get("value") == 'tok"<&>' and s.find("Parameter").get("name") == "token"


def test_zustand() -> None:
    with tempfile.TemporaryDirectory() as d:
        kern.ZUSTAND = pathlib.Path(d) / "a.json"
        z = kern.neuer_anruf(5)
        assert z["sitzung"].startswith("tel-") and oct(kern.ZUSTAND.stat().st_mode & 0o777) == "0o600"
        try:
            kern.neuer_anruf(5)
            raise AssertionError("zweiter paralleler Anruf wurde nicht abgewiesen")
        except RuntimeError:
            pass
        assert kern.token_einloesen("falsch") is None and kern.token_einloesen("") is None
        assert kern.token_einloesen(z["token"])["zustand"] == "verbunden"
        assert kern.token_einloesen(z["token"]) is None, "Token ist nur einmal gültig"
        assert "token" not in kern.oeffentlich(kern.zustand_lesen()) and "call_sid" not in kern.oeffentlich(kern.zustand_lesen())
        kern.beenden("aufgelegt")
        assert not kern.laeuft()
        try:
            kern.neuer_anruf(5)
            raise AssertionError("Sperre zwischen Anrufen fehlt")
        except RuntimeError:
            pass
        # abgelaufenes Token
        j = json.loads(kern.ZUSTAND.read_text()); j.update(zustand="gewaehlt", token_benutzt=False, token_bis=time.time() - 1, token="t")
        kern.ZUSTAND.write_text(json.dumps(j))
        assert kern.token_einloesen("t") is None
        # hängender Anruf gilt nach Ablauf als beendet
        j.update(zustand="verbunden", ende_spaetestens=time.time() - 1)
        kern.ZUSTAND.write_text(json.dumps(j))
        assert not kern.laeuft()


def test_einstellungen() -> None:
    with tempfile.TemporaryDirectory() as d:
        einstellungen.SETTINGS_PATH = pathlib.Path(d) / "e.json"
        r = einstellungen.save({"telefon": {"ziel_nummer": "+49 170 1234567", "tunnel_url": "https://a.ngrok-free.app/", "max_minuten": 99, "port": 8000}})
        t = r["telefon"]
        assert t["ziel_nummer"] == "+491701234567" and t["tunnel_url"] == "https://a.ngrok-free.app" and t["max_minuten"] == 15 and t["port"] == 7861
        for schlecht in ({"ziel_nummer": "0170123"}, {"absender_nummer": "abc"}, {"tunnel_url": "http://a.de"}, {"tunnel_url": "https://a.de/pfad"}):
            try:
                einstellungen.save({"telefon": schlecht})
                raise AssertionError(f"nicht abgelehnt: {schlecht}")
            except ValueError:
                pass
        assert json.loads(einstellungen.SETTINGS_PATH.read_text())["telefon"]["ziel_nummer"] == "+491701234567", "ungültiger Wert darf nichts überschreiben"
        r = einstellungen.save({"schluessel": {"twilio_sid": "ACabcdefabcdefabcdefabcdef", "twilio_token": "geheimgeheim1234"}})
        pub = einstellungen.public(r)["schluessel"]
        assert pub["twilio_token"] == {"gesetzt": True, "ende": "1234", "aus_umgebung": False}
        assert "geheimgeheim" not in json.dumps(einstellungen.public(r))
        fehlt = kern.luecken({**r["telefon"], "sid": "x", "token": "y"})
        assert fehlt == ["Telefon ist in den Einstellungen nicht aktiviert", "Absendernummer fehlt"], fehlt


if __name__ == "__main__":
    for name, f in list(globals().items()):
        if name.startswith("test_"):
            f()
            print("ok  ", name)
