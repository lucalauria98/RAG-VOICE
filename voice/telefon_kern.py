"""Kern der Telefonanbindung (Twilio): Signaturprüfung, TwiML, Anrufzustand, REST-Aufrufe.

Bewusst ohne Pipecat, damit der RAG-Server (Port 8000) und der Telefon-Port (7861) denselben Code nutzen
und er ohne Twilio testbar ist. Geteilter Zustand liegt in data/telefon_anruf.json (nur für den Besitzer lesbar).
Schlüssel (Account-SID, Auth-Token) kommen aus `einstellungen.api_key` und stehen nie in Antworten oder Logs.
"""
import base64
import hashlib
import hmac
import json
import os
import re
import secrets
import time
from xml.sax.saxutils import quoteattr

import httpx

import einstellungen
from config import DATA

ZUSTAND = DATA / "telefon_anruf.json"
TOKEN_GUELTIG_S = 60  # so lange darf Twilio nach dem Wählen den Media-Stream öffnen
SPERRE_S = 10  # Mindestabstand zwischen zwei Anrufen
RESERVE_S = 90  # Zeit über TimeLimit hinaus, bevor ein hängender Anruf als beendet gilt
API = os.getenv("TWILIO_API_BASIS", "https://api.twilio.com").rstrip("/")  # nur für Tests änderbar
LAUFEND = ("gewaehlt", "verbunden")
ENDE_STATUS = {"completed": "aufgelegt", "busy": "besetzt", "no-answer": "nicht angenommen",
               "failed": "fehlgeschlagen", "canceled": "abgebrochen"}


# ---------- Konfiguration ----------

def konfig() -> dict:
    """Abschnitt „telefon“ plus Schlüssel. Aufrufer dürfen den Schlüssel nie weitergeben."""
    einst = einstellungen.load()
    t = dict(einst["telefon"])
    t["sid"] = einstellungen.api_key("twilio_sid", einst)
    t["token"] = einstellungen.api_key("twilio_token", einst)
    return t


def luecken(t: dict) -> list[str]:
    """Was zum Anrufen noch fehlt (leer = bereit)."""
    fehlt = []
    if not t["aktiv"]:
        fehlt.append("Telefon ist in den Einstellungen nicht aktiviert")
    if not (t["sid"] and t["token"]):
        fehlt.append("Twilio-Account-SID und Auth-Token fehlen")
    for key, name in (("ziel_nummer", "Zielnummer"), ("absender_nummer", "Absendernummer"), ("tunnel_url", "Tunnel-Adresse")):
        if not t[key]:
            fehlt.append(f"{name} fehlt")
    return fehlt


# ---------- Signatur (X-Twilio-Signature) ----------

def signatur(token: str, url: str, params: dict[str, str]) -> str:
    """base64(HMAC-SHA1(token, url + Parameter alphabetisch als Name+Wert)), wie in der Twilio-Doku."""
    text = url + "".join(k + params[k] for k in sorted(params))
    return base64.b64encode(hmac.new(token.encode(), text.encode(), hashlib.sha1).digest()).decode()


def signatur_ok(token: str, url: str, params: dict[str, str], kopf: str | None) -> bool:
    return bool(token and kopf) and hmac.compare_digest(signatur(token, url, params), kopf)


# ---------- TwiML ----------

def stream_url(tunnel_url: str) -> str:
    return "wss://" + tunnel_url.removeprefix("https://") + "/ws"


def twiml(tunnel_url: str, token: str) -> str:
    return ('<?xml version="1.0" encoding="UTF-8"?><Response><Connect>'
            f"<Stream url={quoteattr(stream_url(tunnel_url))}><Parameter name=\"token\" value={quoteattr(token)}/></Stream>"
            "</Connect></Response>")


# ---------- Anrufzustand ----------

def zustand_lesen() -> dict:
    try:
        z = json.loads(ZUSTAND.read_text())
    except (FileNotFoundError, ValueError):
        return {}
    if z.get("zustand") in LAUFEND and time.time() > z.get("ende_spaetestens", 0):
        z["zustand"] = "beendet"  # hängender Anruf (Absturz, fehlender Callback)
    return z


def zustand_schreiben(z: dict) -> None:
    DATA.mkdir(exist_ok=True)
    tmp = ZUSTAND.with_suffix(".tmp")
    tmp.write_text(json.dumps(z))
    tmp.chmod(0o600)
    os.replace(tmp, ZUSTAND)


def laeuft() -> bool:
    return zustand_lesen().get("zustand") in LAUFEND


def neuer_anruf(max_minuten: int) -> dict:
    """Legt einen Anruf an. Wirft RuntimeError, wenn schon einer läuft oder die Sperre gilt."""
    alt = zustand_lesen()
    if alt.get("zustand") in LAUFEND:
        raise RuntimeError("Es läuft schon ein Anruf.")
    if time.time() - alt.get("beendet_um", 0) < SPERRE_S:
        raise RuntimeError(f"Bitte {SPERRE_S} Sekunden zwischen zwei Anrufen warten.")
    jetzt = time.time()
    z = {"zustand": "gewaehlt", "sitzung": f"tel-{secrets.token_hex(4)}", "token": secrets.token_urlsafe(24),
         "token_bis": jetzt + TOKEN_GUELTIG_S, "token_benutzt": False, "call_sid": "",
         "ende_spaetestens": jetzt + max_minuten * 60 + RESERVE_S, "gestartet": jetzt}
    zustand_schreiben(z)
    return z


def token_einloesen(token: str) -> dict | None:
    """Einmalig: gültiges, unbenutztes Token → Anruf wird „verbunden“, sonst None."""
    z = zustand_lesen()
    if (z.get("zustand") != "gewaehlt" or z.get("token_benutzt") or time.time() > z.get("token_bis", 0)
            or not token or not hmac.compare_digest(z.get("token", ""), token)):
        return None
    z["token_benutzt"], z["zustand"] = True, "verbunden"
    zustand_schreiben(z)
    return z


def beenden(grund: str = "aufgelegt") -> dict:
    z = zustand_lesen()
    if z and z.get("zustand") in LAUFEND:
        z.update(zustand="beendet", grund=grund, beendet_um=time.time())
        zustand_schreiben(z)
    return z


def oeffentlich(z: dict) -> dict:
    """Ohne Token und Anruf-SID – das, was die Oberfläche sehen darf."""
    return {k: z.get(k) for k in ("zustand", "sitzung", "grund") if k in z}


# ---------- Twilio REST (httpx, ohne SDK) ----------

def _fehler(r: httpx.Response) -> str:
    try:
        d = r.json()
        return f"Twilio {r.status_code}: {d.get('message', '')} (Code {d.get('code', '?')})"[:300]
    except ValueError:
        return f"Twilio {r.status_code}"


async def anruf_starten(t: dict, z: dict) -> str:
    """Wählt die Zielnummer. Gibt die Call-SID zurück; Fehler als RuntimeError ohne Schlüssel."""
    daten = {"To": t["ziel_nummer"], "From": t["absender_nummer"], "Url": t["tunnel_url"] + "/twiml", "Method": "POST",
             "StatusCallback": t["tunnel_url"] + "/status", "StatusCallbackMethod": "POST",
             "StatusCallbackEvent": ["initiated", "ringing", "answered", "completed"],
             "TimeLimit": str(int(t["max_minuten"]) * 60)}
    try:
        async with httpx.AsyncClient() as c:
            r = await c.post(f"{API}/2010-04-01/Accounts/{t['sid']}/Calls.json", data=daten, auth=(t["sid"], t["token"]), timeout=20)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Twilio nicht erreichbar ({type(exc).__name__}).") from exc
    if r.status_code not in (200, 201):
        raise RuntimeError(_fehler(r))
    return r.json().get("sid", "")


async def anruf_beenden(t: dict, call_sid: str) -> None:
    if not call_sid or not re.fullmatch(r"CA[0-9a-f]{32}", call_sid):
        return
    try:
        async with httpx.AsyncClient() as c:
            await c.post(f"{API}/2010-04-01/Accounts/{t['sid']}/Calls/{call_sid}.json", data={"Status": "completed"},
                         auth=(t["sid"], t["token"]), timeout=15)
    except httpx.HTTPError:
        pass
