"""Einstellungen: Anbieter, Modelle, Suche & Ranking, Ansicht.

Gespeichert in data/einstellungen.json (nicht im Git, nur für den eigenen Benutzer lesbar), weil dort auch
API-Keys stehen. Fehlt ein Wert, gilt der Standard aus DEFAULTS. API-Keys dürfen auch als Umgebungsvariable
gesetzt sein (z. B. VENICE_API_KEY).
"""

import copy
import hashlib
import json
import math
import os
import re
from urllib.parse import urlparse

from config import SETTINGS_PATH

# "art": wie mit dem Anbieter gesprochen wird. "openai" = OpenAI-Format (/chat/completions, /embeddings, /models),
# "ollama" = Ollama-API, "fastembed" = Modell läuft in der App selbst (ONNX, ohne Server).
# "kann": wofür der Anbieter taugt – "llm" (Sprachmodell), "embedding", "rerank". "rerank_url": Adresse der
# Rerank-Schnittstelle, falls sie nicht unter "url" liegt. Ein eigener Server deckt alles ab, was OpenAI-kompatibel ist.
ANBIETER = {
    "ollama": {"name": "Ollama", "url": "http://localhost:11434", "art": "ollama", "kann": ["llm", "embedding"]},
    "fastembed": {"name": "In der App (fastembed, ohne Ollama)", "url": "", "art": "fastembed", "kann": ["embedding"]},
    "lmstudio": {"name": "LM Studio", "url": "http://localhost:1234/v1", "art": "openai", "kann": ["llm", "embedding"]},
    "venice": {"name": "Venice", "url": "https://api.venice.ai/api/v1", "art": "openai", "env": "VENICE_API_KEY",
               "kann": ["llm", "embedding"]},
    "openai": {"name": "OpenAI", "url": "https://api.openai.com/v1", "art": "openai", "env": "OPENAI_API_KEY",
               "kann": ["llm", "embedding"]},
    "openrouter": {"name": "OpenRouter", "url": "https://openrouter.ai/api/v1", "art": "openai", "env": "OPENROUTER_API_KEY",
                   "kann": ["llm", "embedding"]},
    "mistral": {"name": "Mistral", "url": "https://api.mistral.ai/v1", "art": "openai", "env": "MISTRAL_API_KEY",
                "kann": ["llm", "embedding"]},
    "groq": {"name": "Groq", "url": "https://api.groq.com/openai/v1", "art": "openai", "env": "GROQ_API_KEY", "kann": ["llm"]},
    "gemini": {"name": "Google Gemini", "url": "https://generativelanguage.googleapis.com/v1beta/openai", "art": "openai",
               "env": "GEMINI_API_KEY", "kann": ["llm", "embedding"]},
    "anthropic": {"name": "Anthropic (Claude)", "url": "https://api.anthropic.com/v1", "art": "openai",
                  "env": "ANTHROPIC_API_KEY", "kann": ["llm"]},
    "deepseek": {"name": "DeepSeek", "url": "https://api.deepseek.com/v1", "art": "openai", "env": "DEEPSEEK_API_KEY",
                 "kann": ["llm"]},
    "xai": {"name": "xAI (Grok)", "url": "https://api.x.ai/v1", "art": "openai", "env": "XAI_API_KEY", "kann": ["llm"]},
    "together": {"name": "Together AI", "url": "https://api.together.xyz/v1", "art": "openai", "env": "TOGETHER_API_KEY",
                 "kann": ["llm", "embedding", "rerank"]},
    "cohere": {"name": "Cohere", "url": "https://api.cohere.ai/compatibility/v1", "rerank_url": "https://api.cohere.com/v2",
               "art": "openai", "env": "COHERE_API_KEY", "kann": ["llm", "embedding", "rerank"]},
    "jina": {"name": "Jina AI", "url": "https://api.jina.ai/v1", "art": "openai", "env": "JINA_API_KEY",
             "kann": ["embedding", "rerank"]},
    "voyage": {"name": "Voyage AI", "url": "https://api.voyageai.com/v1", "art": "openai", "env": "VOYAGE_API_KEY",
               "kann": ["embedding", "rerank"]},
    "eigene": {"name": "Eigener Server (OpenAI-kompatibel)", "url": "", "art": "openai", "env": "CUSTOM_API_KEY",
               "kann": ["llm", "embedding", "rerank"]},
}

# Weitere Schlüssel (kein Sprachmodell-Anbieter, daher nicht in ANBIETER): Name → Umgebungsvariable
EXTRA_SCHLUESSEL = {"twilio_sid": "TWILIO_ACCOUNT_SID", "twilio_token": "TWILIO_AUTH_TOKEN"}

RERANKER = {
    "aus": "Aus (nur Vektor- bzw. Hybridsuche)",
    "lokal": "Cross-Encoder, lokal",
    "api": "Rerank-API (Cohere, Jina, Voyage, Together oder eigener Server)",
    "llm": "Bewertung durch ein Sprachmodell",
}
# Embedding-Modelle, die Präfixe oder Parameter für Frage und Dokument brauchen (laut Modellkarte bzw. API-Doku).
# "muster" ist ein regulärer Ausdruck auf den Modellnamen; die Oberfläche schlägt die Werte beim Wählen vor.
EMBEDDING_HINWEISE = [
    {"muster": r"multilingual-e5|\be5-(small|base|large)", "praefix_frage": "query: ", "praefix_dokument": "passage: "},
    {"muster": r"nomic-embed", "praefix_frage": "search_query: ", "praefix_dokument": "search_document: "},
    {"muster": r"mxbai-embed-large|snowflake-arctic-embed(?!2)",
     "praefix_frage": "Represent this sentence for searching relevant passages: ", "praefix_dokument": ""},
    {"muster": r"qwen3-embedding",
     "praefix_frage": "Instruct: Given a web search query, retrieve relevant passages that answer the query\nQuery:",
     "praefix_dokument": ""},
    {"muster": r"embeddinggemma", "praefix_frage": "task: search result | query: ", "praefix_dokument": "title: none | text: "},
    {"muster": r"^voyage", "parameter_frage": '{"input_type": "query"}', "parameter_dokument": '{"input_type": "document"}'},
    {"muster": r"jina-embeddings-v3", "parameter_frage": '{"task": "retrieval.query"}',
     "parameter_dokument": '{"task": "retrieval.passage"}'},
]
RERANK_FORMATE = {"cohere": "Cohere/Jina-Format (/rerank mit documents)", "tei": "Hugging Face TEI (/rerank mit texts)"}
# Empfohlene lokale Cross-Encoder mit deutscher Beschreibung; alle anderen aus fastembed und eigene ONNX-Modelle gehen auch.
RERANKER_MODELLE = {
    "BAAI/bge-reranker-v2-m3-int8": "bge-reranker-v2-m3 (mehrsprachig, 0,6 GB)",
    "jinaai/jina-reranker-v2-base-multilingual": "jina-reranker-v2 (mehrsprachig, 1,1 GB)",
    "BAAI/bge-reranker-v2-m3": "bge-reranker-v2-m3 voll (mehrsprachig, 2,3 GB)",
    "Xenova/ms-marco-MiniLM-L-6-v2": "ms-marco-MiniLM (nur Englisch, 0,1 GB)",
}

DEFAULTS = {
    "ansicht": {"info": False},  # rechte Spalte "Was im Hintergrund passiert"
    # kontext: Kontextlänge in Tokens (nur Ollama, num_ctx); 0 = Standard von Ollama bzw. des Modells
    "llm": {"anbieter": "ollama", "modell": "gemma3:12b", "url": "", "temperatur": 0.2, "kontext": 0},
    # Optionales zweites Modell für Hilfsaufgaben: Folgefrage, Umformulieren, Varianten beim Einlesen, LLM-Ranking
    "llm_hilfe": {"aktiv": False, "anbieter": "ollama", "modell": "", "url": "", "temperatur": 0.2, "kontext": 0},
    # Präfixe und Zusatzparameter (JSON-Text) getrennt für Fragen und Dokumente – manche Modelle brauchen sie
    # (e5: "query: "/"passage: ", nomic: "search_query: "/"search_document: ", Voyage: {"input_type": …})
    "embedding": {"anbieter": "ollama", "modell": "bge-m3", "url": "", "praefix_frage": "", "praefix_dokument": "",
                  "parameter_frage": "", "parameter_dokument": ""},
    "schluessel": {},  # API-Keys je Anbieter
    "suche": {
        "hybrid": True,  # Vektorsuche + Stichwortsuche (BM25), zusammengeführt per Reciprocal Rank Fusion
        "reranker": "aus",  # aus | lokal | api | llm
        "reranker_modell": "BAAI/bge-reranker-v2-m3-int8",  # lokal: fastembed-Modell oder Hugging-Face-Repo mit ONNX
        "reranker_onnx": "onnx/model.onnx",  # nur für eigene Modelle: Pfad der ONNX-Datei im Repo
        "reranker_api": {"anbieter": "cohere", "modell": "", "url": "", "format": "cohere"},
        "top_k": 4,  # so viele Treffer gehen als Kontext ans Sprachmodell
        "kandidaten": 12,  # so viele Treffer werden gerankt
        "umformulieren": True,  # bei unsicherem Treffer 3 Umformulierungen und nochmal suchen
        "varianten": 5,  # Frage-Varianten pro Eintrag der Wissensbasis
        # Relevanz 0–1 (höher = passender). Ab "antwort" wird geantwortet, ab "rueckfrage" nachgefragt.
        # "aehnlichkeit" gilt ohne Reranker: 1 − Kosinus-Abstand; 0,58/0,45 entspricht den alten 0,42/0,55.
        "schwellen": {
            "aehnlichkeit": {"antwort": 0.58, "rueckfrage": 0.45},
            "lokal": {"antwort": 0.6, "rueckfrage": 0.3},
            "api": {"antwort": 0.6, "rueckfrage": 0.3},
            "llm": {"antwort": 0.6, "rueckfrage": 0.3},
        },
        # Eigene Schwellen pro Modell (Schlüssel aus relevance_key, z. B. "lokal:BAAI/bge-reranker-v2-m3-int8"),
        # Vorrang vor "schwellen". Vorschläge dafür liefert „Bewerten“ in den Einstellungen.
        "schwellen_modell": {},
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


def parameter(text: str | None) -> dict:
    """Zusatzparameter aus dem Einstellungsfeld (JSON-Objekt als Text); leer = keine."""
    if not text or not str(text).strip():
        return {}
    wert = json.loads(text)
    if not isinstance(wert, dict):
        raise ValueError("kein JSON-Objekt")
    return wert


def _zahl(wert, lo: float, hi: float, standard: float) -> float:
    try:
        x = float(wert)
    except (TypeError, ValueError):
        return standard
    return standard if math.isnan(x) else min(hi, max(lo, x))


def _modelle_begrenzen(stored: dict) -> None:
    """Neue Felder für austauschbare Modelle prüfen: JSON-Parameter, Kontextlänge, Reranker-Art, Schwellen pro Modell."""
    emb = stored.get("embedding")
    if isinstance(emb, dict):
        for key in ("parameter_frage", "parameter_dokument"):
            if key in emb:
                try:
                    parameter(emb[key])
                except (ValueError, json.JSONDecodeError) as exc:
                    raise ValueError(f"Embeddings, {key}: bitte ein JSON-Objekt wie {{\"input_type\": \"query\"}} angeben ({exc}).") from exc
                emb[key] = str(emb[key] or "").strip()
    for bereich in ("llm", "llm_hilfe"):
        sec = stored.get(bereich)
        if isinstance(sec, dict) and "kontext" in sec:
            sec["kontext"] = int(_zahl(sec["kontext"], 0, 1_048_576, 0))
    su = stored.get("suche")
    if not isinstance(su, dict):
        return
    if "reranker" in su and su["reranker"] not in RERANKER:
        su["reranker"] = DEFAULTS["suche"]["reranker"]
    api = su.get("reranker_api")
    if isinstance(api, dict):
        if api.get("format") not in RERANK_FORMATE:
            api["format"] = "cohere"
        if api.get("anbieter") and api["anbieter"] not in ANBIETER:
            api["anbieter"] = "eigene"
    eigene = su.get("schwellen_modell")
    if isinstance(eigene, dict):
        for key in list(eigene):
            w = eigene[key]
            if not isinstance(w, dict):  # None = „Standardwerte“ gewählt → eigene Werte löschen
                eigene.pop(key)
                continue
            antwort = _zahl(w.get("antwort"), 0, 1, 0.6)
            eigene[key] = {"antwort": antwort, "rueckfrage": min(antwort, _zahl(w.get("rueckfrage"), 0, 1, 0.3))}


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
    _modelle_begrenzen(stored)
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


def url_is_local(url: str) -> bool:
    host = urlparse(url).hostname or ""
    return host in {"localhost", "127.0.0.1", "::1"} or host.endswith(".local")


def is_local(section: dict) -> bool:
    if ANBIETER.get(section.get("anbieter"), {}).get("art") == "fastembed":
        return True  # läuft in der App selbst
    return url_is_local(base_url(section))


def rerank_url(api: dict) -> str:
    """Basisadresse der Rerank-API (ohne /rerank): eingetragene Adresse, sonst die bekannte des Anbieters."""
    preset = ANBIETER.get(api.get("anbieter"), {})
    url = (api.get("url") or preset.get("rerank_url") or preset.get("url") or "").strip().rstrip("/")
    return url.removesuffix("/rerank")


def llm_section(settings: dict, rolle: str = "antwort") -> dict:
    """Welcher Abschnitt gilt: das Hilfsmodell für Hilfsaufgaben, wenn es eingeschaltet und gesetzt ist."""
    hilfe = settings.get("llm_hilfe") or {}
    if rolle == "hilfe" and hilfe.get("aktiv") and hilfe.get("modell"):
        return hilfe
    return settings["llm"]


def _modellname(section: dict) -> str:
    # "bge-m3" und "bge-m3:latest" sind bei Ollama dasselbe Modell
    return section["modell"].removesuffix(":latest") if section["anbieter"] == "ollama" else section["modell"]


def embedding_id(settings: dict) -> str:
    """Kennung des Embedding-Modells samt Präfixen und Parametern. Ändert sie sich, muss neu eingelesen werden.

    Ohne Präfixe und Parameter bleibt sie wie früher "anbieter:modell" – bestehende Indizes gelten weiter.
    """
    e = settings["embedding"]
    out = f"{e['anbieter']}:{_modellname(e)}"
    extra = [e.get("praefix_frage") or "", e.get("praefix_dokument") or ""]
    for key in ("parameter_frage", "parameter_dokument"):
        try:
            extra.append(json.dumps(parameter(e.get(key)), sort_keys=True) if e.get(key) else "")
        except (ValueError, json.JSONDecodeError):
            extra.append(str(e.get(key)))
    if any(extra):
        out += "#" + hashlib.sha1("\x00".join(extra).encode()).hexdigest()[:8]
    return out


def relevance_mode(settings: dict) -> str:
    """Welche Standardschwellen gelten: Ähnlichkeit ohne Reranker, sonst die der Reranker-Art."""
    mode = settings["suche"]["reranker"]
    return mode if mode in RERANKER and mode != "aus" else "aehnlichkeit"


def relevance_key(settings: dict) -> str:
    """Wer die Relevanz liefert – jedes Modell hat seine eigene Werteverteilung und deshalb eigene Schwellen."""
    s = settings["suche"]
    mode = relevance_mode(settings)
    if mode == "lokal":
        return f"lokal:{s['reranker_modell']}"
    if mode == "api":
        return f"api:{s['reranker_api']['anbieter']}:{s['reranker_api']['modell']}"
    if mode == "llm":
        sec = llm_section(settings, "hilfe")
        return f"llm:{sec['anbieter']}:{_modellname(sec)}"
    return f"aehnlichkeit:{settings['embedding']['anbieter']}:{_modellname(settings['embedding'])}"


def thresholds(settings: dict) -> dict:
    """Eigene Schwellen des Modells, sonst die Standardschwellen der Art."""
    own = (settings["suche"].get("schwellen_modell") or {}).get(relevance_key(settings))
    if isinstance(own, dict) and {"antwort", "rueckfrage"} <= own.keys():
        return {"antwort": float(own["antwort"]), "rueckfrage": float(own["rueckfrage"])}
    return settings["suche"]["schwellen"].get(relevance_mode(settings)) or DEFAULTS["suche"]["schwellen"]["lokal"]


def thresholds_own(settings: dict) -> bool:
    """Gelten eigene Schwellen für das aktuelle Modell?"""
    return isinstance((settings["suche"].get("schwellen_modell") or {}).get(relevance_key(settings)), dict)


def public(settings: dict | None = None) -> dict:
    """Für die Oberfläche: API-Keys nur als "ist gesetzt" plus die letzten 4 Zeichen."""
    settings = copy.deepcopy(settings or load())
    settings["schluessel"] = {
        p: {"gesetzt": bool(k := api_key(p, settings)), "ende": k[-4:] if len(k) > 8 else "", "aus_umgebung": not settings["schluessel"].get(p) and bool(k)}
        for p in [*ANBIETER, *EXTRA_SCHLUESSEL]
    }
    return settings
