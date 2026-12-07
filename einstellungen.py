"""Einstellungen: Anbieter, Modelle, Suche & Ranking, Ansicht.

Gespeichert in data/einstellungen.json (nicht im Git, nur für den eigenen Benutzer lesbar), weil dort auch
API-Keys stehen. Fehlt ein Wert, gilt der Standard aus DEFAULTS. API-Keys dürfen auch als Umgebungsvariable
gesetzt sein (z. B. VENICE_API_KEY).
"""

import copy
import json
import os
import re
from urllib.parse import urlparse

from config import SETTINGS_PATH

# Alle außer Ollama sprechen das OpenAI-Format (/chat/completions, /embeddings, /models).
ANBIETER = {
    "ollama": {"name": "Ollama", "url": "http://localhost:11434", "art": "ollama"},
    "lmstudio": {"name": "LM Studio", "url": "http://localhost:1234/v1", "art": "openai"},
    "venice": {"name": "Venice", "url": "https://api.venice.ai/api/v1", "art": "openai", "env": "VENICE_API_KEY"},
    "openai": {"name": "OpenAI", "url": "https://api.openai.com/v1", "art": "openai", "env": "OPENAI_API_KEY"},
    "openrouter": {"name": "OpenRouter", "url": "https://openrouter.ai/api/v1", "art": "openai", "env": "OPENROUTER_API_KEY"},
    "mistral": {"name": "Mistral", "url": "https://api.mistral.ai/v1", "art": "openai", "env": "MISTRAL_API_KEY"},
    "groq": {"name": "Groq", "url": "https://api.groq.com/openai/v1", "art": "openai", "env": "GROQ_API_KEY"},
    "eigene": {"name": "Eigener Server (OpenAI-kompatibel)", "url": "", "art": "openai", "env": "CUSTOM_API_KEY"},
}

# Weitere Schlüssel (kein Sprachmodell-Anbieter, daher nicht in ANBIETER): Name → Umgebungsvariable
EXTRA_SCHLUESSEL = {"twilio_sid": "TWILIO_ACCOUNT_SID", "twilio_token": "TWILIO_AUTH_TOKEN"}

RERANKER = {
    "aus": "Aus (nur Vektor- bzw. Hybridsuche)",
    "lokal": "Cross-Encoder, lokal",
    "llm": "Bewertung durch das Sprachmodell",
}
RERANKER_MODELLE = {
    "BAAI/bge-reranker-v2-m3-int8": "bge-reranker-v2-m3 (mehrsprachig, 0,6 GB)",
    "jinaai/jina-reranker-v2-base-multilingual": "jina-reranker-v2 (mehrsprachig, 1,1 GB)",
    "BAAI/bge-reranker-v2-m3": "bge-reranker-v2-m3 voll (mehrsprachig, 2,3 GB)",
    "Xenova/ms-marco-MiniLM-L-6-v2": "ms-marco-MiniLM (nur Englisch, 0,1 GB)",
}

DEFAULTS = {
    "ansicht": {"info": False},  # rechte Spalte "Was im Hintergrund passiert"
    "llm": {"anbieter": "ollama", "modell": "gemma3:12b", "url": "", "temperatur": 0.2},
    "embedding": {"anbieter": "ollama", "modell": "bge-m3", "url": ""},
    "schluessel": {},  # API-Keys je Anbieter
    "suche": {
        "hybrid": True,  # Vektorsuche + Stichwortsuche (BM25), zusammengeführt per Reciprocal Rank Fusion
        "reranker": "aus",
        "reranker_modell": "BAAI/bge-reranker-v2-m3-int8",
        "top_k": 4,  # so viele Treffer gehen als Kontext ans Sprachmodell
        "kandidaten": 12,  # so viele Treffer werden gerankt
        "umformulieren": True,  # bei unsicherem Treffer 3 Umformulierungen und nochmal suchen
        "varianten": 5,  # Frage-Varianten pro Eintrag der Wissensbasis
        # Relevanz 0–1 (höher = passender). Ab "antwort" wird geantwortet, ab "rueckfrage" nachgefragt.
        # "aehnlichkeit" gilt ohne Reranker: 1 − Kosinus-Abstand; 0,58/0,45 entspricht den alten 0,42/0,55.
        "schwellen": {
            "aehnlichkeit": {"antwort": 0.58, "rueckfrage": 0.45},
            "lokal": {"antwort": 0.6, "rueckfrage": 0.3},
            "llm": {"antwort": 0.6, "rueckfrage": 0.3},
        },
    },
    "dokumente": {"chunk_groesse": 1000, "ueberlappung": 150},
    "stimme": {  # Voice Agent (voice/); der Key kommt aus api_key("mistral"), nicht von hier
        "anbieter": "mistral",
        "stt_modell": "",  # "" = Standard des Pipecat-MistralSTTService
        "tts_modell": "voxtral-mini-tts-3",  # -2603 kennt Stimmen wie „Heidi“ nicht
        "stimme": "",  # Voice-ID (auch Name wird noch aufgelöst)
        "stimme_name": "",  # nur zur Anzeige
        "sprache": "de",
        "saetze": {
            "begruessung": "Hallo, hier ist der digitale Assistent. Ich bin eine KI. Was möchtest du wissen?",
            "fuellsatz": "Moment, ich schaue kurz nach.",
            "fehler": "Da ist gerade etwas schiefgelaufen, versuch es bitte nochmal.",
            "notfall": "Der Sprachdienst ist gerade nicht erreichbar. Bitte versuch es später nochmal.",
        },
        "fuellsatz_nach_s": 0.7,
        "zeitlimit_s": 20,
        "barge_in": True,
        "barge_in_min_s": 0.4,  # erst unterbrechen, wenn der Nutzer so lange spricht (gegen Echo)
        "klonen": False,  # vorbereitet, ohne Funktion
        "dienst": {"port": 7860, "autostart": True},
    },
    "telefon": {  # Phase 3: Twilio-Dial-out an genau eine Nummer; Schlüssel unter EXTRA_SCHLUESSEL
        "aktiv": False,  # ohne Haken kein Anruf-Knopf und kein Telefon-Port
        "ziel_nummer": "",  # E.164, z. B. +491701234567
        "absender_nummer": "",  # Twilio-Nummer oder verifizierte Caller-ID
        "tunnel_url": "",  # https://… (öffentliche Adresse für den Telefon-Port)
        "max_minuten": 5,  # harte Obergrenze pro Anruf (Twilio TimeLimit)
        "port": 7861,
    },
    "persona": (
        'Du bist "Frag den Boss" und antwortest im Namen des Chefs auf Fragen von Mitarbeitern. '
        "Antworte kurz, auf Deutsch, in der Du-Form."
    ),
}


def _merge(base: dict, patch: dict) -> dict:
    out = copy.deepcopy(base)
    for key, value in patch.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _merge(out[key], value)
        else:
            out[key] = value
    return out


def load() -> dict:
    stored = json.loads(SETTINGS_PATH.read_text(encoding="utf-8")) if SETTINGS_PATH.exists() else {}
    return _merge(DEFAULTS, stored)


def _stimme_begrenzen(st: dict | None) -> None:
    """Zahlen im Abschnitt „stimme“ auf sinnvolle Bereiche, kaputte Werte auf den Standard."""
    if not isinstance(st, dict):
        return
    d = DEFAULTS["stimme"]
    for key, lo, hi in (("fuellsatz_nach_s", 0, 10), ("zeitlimit_s", 5, 120), ("barge_in_min_s", 0, 3)):
        if key in st:
            try:
                st[key] = min(hi, max(lo, float(st[key])))
            except (TypeError, ValueError):
                st[key] = d[key]
    dienst = st.get("dienst")
    if isinstance(dienst, dict) and "port" in dienst:
        try:
            port = int(dienst["port"])
            dienst["port"] = port if 1024 <= port <= 65535 and port != 8000 else d["dienst"]["port"]
        except (TypeError, ValueError):
            dienst["port"] = d["dienst"]["port"]
    saetze = st.get("saetze")
    if isinstance(saetze, dict):
        for key, wert in list(saetze.items()):
            if not isinstance(wert, str) or not wert.strip():
                saetze[key] = d["saetze"].get(key, "")


NUMMER = re.compile(r"\+[1-9]\d{6,14}")


def _telefon_begrenzen(t: dict | None) -> None:
    """Nummern nur als E.164, Tunnel nur als https-Adresse, Dauer und Port in sinnvollen Grenzen."""
    if not isinstance(t, dict):
        return
    d = DEFAULTS["telefon"]
    for key in ("ziel_nummer", "absender_nummer"):
        if key in t:
            wert = re.sub(r"[ \-()/]", "", str(t[key] or ""))
            if wert and not NUMMER.fullmatch(wert):
                raise ValueError(f"{key}: Nummer im Format +491701234567 angeben.")
            t[key] = wert
    if "tunnel_url" in t:
        url = str(t["tunnel_url"] or "").strip().rstrip("/")
        teile = urlparse(url)
        if url and (teile.scheme != "https" or not teile.hostname or teile.path or teile.query):
            raise ValueError("tunnel_url: nur die https-Adresse ohne Pfad angeben, z. B. https://name.ngrok-free.app")
        t["tunnel_url"] = url
    if "max_minuten" in t:
        try:
            t["max_minuten"] = min(15, max(1, int(t["max_minuten"])))
        except (TypeError, ValueError):
            t["max_minuten"] = d["max_minuten"]
    if "port" in t:
        try:
            port = int(t["port"])
            frei = 1024 <= port <= 65535 and port not in (8000, int(DEFAULTS["stimme"]["dienst"]["port"]))
            t["port"] = port if frei else d["port"]
        except (TypeError, ValueError):
            t["port"] = d["port"]


def save(patch: dict) -> dict:
    """Änderungen übernehmen. Ein API-Key "" löscht ihn, ein fehlender bleibt, wie er ist."""
    stored = json.loads(SETTINGS_PATH.read_text(encoding="utf-8")) if SETTINGS_PATH.exists() else {}
    keys = patch.pop("schluessel", None) or {}
    stored = _merge(stored, patch)
    for provider, key in keys.items():
        if key is None:
            continue
        stored.setdefault("schluessel", {})
        if key.strip():
            stored["schluessel"][provider] = key.strip()
        else:
            stored["schluessel"].pop(provider, None)
    _stimme_begrenzen(stored.get("stimme"))
    _telefon_begrenzen(stored.get("telefon"))
    SETTINGS_PATH.parent.mkdir(exist_ok=True)
    SETTINGS_PATH.write_text(json.dumps(stored, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    SETTINGS_PATH.chmod(0o600)
    return load()


def api_key(provider: str, settings: dict | None = None) -> str:
    settings = settings or load()
    env = ANBIETER.get(provider, {}).get("env") or EXTRA_SCHLUESSEL.get(provider)
    return settings["schluessel"].get(provider) or (os.environ.get(env, "") if env else "")


def base_url(section: dict) -> str:
    """URL aus der Einstellung, sonst die bekannte URL des Anbieters."""
    return (section.get("url") or ANBIETER[section["anbieter"]]["url"]).rstrip("/")


def is_local(section: dict) -> bool:
    host = urlparse(base_url(section)).hostname or ""
    return host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local")


def relevance_mode(settings: dict) -> str:
    """Welche Schwellen gelten: Ähnlichkeit ohne Reranker, sonst die des Rerankers."""
    return settings["suche"]["reranker"] if settings["suche"]["reranker"] != "aus" else "aehnlichkeit"


def thresholds(settings: dict) -> dict:
    return settings["suche"]["schwellen"][relevance_mode(settings)]


def public(settings: dict | None = None) -> dict:
    """Für die Oberfläche: API-Keys nur als "ist gesetzt" plus die letzten 4 Zeichen."""
    settings = copy.deepcopy(settings or load())
    settings["schluessel"] = {
        p: {"gesetzt": bool(k := api_key(p, settings)), "ende": k[-4:] if len(k) > 8 else "", "aus_umgebung": not settings["schluessel"].get(p) and bool(k)}
        for p in [*ANBIETER, *EXTRA_SCHLUESSEL]
    }
    return settings
