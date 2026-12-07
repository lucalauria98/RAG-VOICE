"""Schmale Anbieter-Schnittstelle für Sprache (nach dem Muster von anbieter.py).

`konfig()` liest den Abschnitt "stimme" aus `einstellungen.load()` (bei jeder Verbindung neu, damit
Änderungen ohne Neustart gelten). Fehlt ein Wert, greifen die Umgebungsvariablen aus voice/.env
und zuletzt die Standardwerte. Den Mistral-Key liefert `einstellungen.api_key("mistral")`
(Einstellungen, sonst MISTRAL_API_KEY aus der Umgebung bzw. voice/.env). Der Key steht nie in Logs.
"""
from __future__ import annotations

import os
import sys

HIER = os.path.dirname(os.path.abspath(__file__))
WURZEL = os.path.dirname(HIER)
if WURZEL not in sys.path:
    sys.path.insert(0, WURZEL)

from dotenv import load_dotenv  # noqa: E402

import einstellungen  # noqa: E402

load_dotenv(os.path.join(HIER, ".env"))  # Fallback: Key/Stimme aus voice/.env, falls nicht in den Einstellungen


def telefon_konfig() -> dict:
    """Abschnitt „telefon“ (ohne Schlüssel). Bei Fehlern: Telefon aus."""
    try:
        return dict(einstellungen.load()["telefon"])
    except Exception:
        return {"aktiv": False, "port": 7861}


def konfig() -> dict:
    """Aktueller Abschnitt "stimme" plus aufgelöster Key. Fällt bei Fehlern auf die Defaults zurück."""
    try:
        gesamt = einstellungen.load()
    except Exception as exc:  # kaputte JSON o. Ä.: Voice soll trotzdem laufen
        print(f"Hinweis: Einstellungen nicht lesbar ({type(exc).__name__}), Standardwerte gelten", file=sys.stderr)
        gesamt = einstellungen._merge(einstellungen.DEFAULTS, {})
    s = einstellungen._merge(einstellungen.DEFAULTS["stimme"], gesamt.get("stimme", {}))
    s["api_key"] = einstellungen.api_key(s["anbieter"], gesamt)
    s["stimme"] = s["stimme"] or os.getenv("MISTRAL_VOICE_ID", "")
    s["tts_modell"] = os.getenv("MISTRAL_TTS_MODELL") or s["tts_modell"]
    if os.getenv("STIMME_KLONEN", "").strip().lower() in ("1", "true", "ja", "yes"):
        s["klonen"] = True
    return s


def pruefen(s: dict) -> None:
    """Bricht mit klarer Meldung ab, wenn Key oder Stimme fehlen oder der Anbieter unbekannt ist."""
    if s["anbieter"] != "mistral":
        raise SystemExit(f"Sprachanbieter „{s['anbieter']}“ ist nicht umgesetzt (nur „mistral“).")
    if not s["api_key"]:
        raise SystemExit("Mistral-API-Key fehlt: in den Einstellungen eintragen oder MISTRAL_API_KEY in voice/.env setzen.")
    if s["klonen"]:
        raise SystemExit("Stimme klonen ist noch nicht umgesetzt (kommt später, über `ref_audio`).")
    if not s["stimme"]:
        raise SystemExit("Keine Stimme gewählt (Einstellungen „stimme“ oder MISTRAL_VOICE_ID) – erst `python -m voice.stimmproben` hören.")


def stt(s: dict):
    """Pipecat-STT-Service. Leeres `stt_modell` = Standard des Services."""
    from pipecat.services.mistral.stt import MistralSTTService
    if s["stt_modell"]:
        return MistralSTTService(api_key=s["api_key"], settings=MistralSTTService.Settings(model=s["stt_modell"]))
    return MistralSTTService(api_key=s["api_key"])


def tts(s: dict, stimme_id: str):
    """Pipecat-TTS-Service mit aufgelöster Voice-ID."""
    from pipecat.services.mistral.tts import MistralTTSService
    return MistralTTSService(api_key=s["api_key"], settings=MistralTTSService.Settings(model=s["tts_modell"], voice=stimme_id))
