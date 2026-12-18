"""Reranking frei wählbar: lokaler Cross-Encoder (fastembed/ONNX) oder eine Rerank-API.

Rerank-APIs: Cohere, Jina, Voyage, Together und selbst gehostete Server (Infinity, vLLM, llama.cpp, LocalAI) sprechen
das Cohere-/Jina-Format (POST …/rerank mit "documents"), Hugging Face TEI ein eigenes (POST …/rerank mit "texts").
bewerten() liefert Rohwerte pro Text, relevanzen() macht daraus die Relevanz 0–1, mit der suche.py und graph.py arbeiten.
Das Ranking durch ein Sprachmodell bleibt in suche.py.
"""

import math

import httpx

import einstellungen
import modelle_lokal
from einstellungen import ANBIETER

# Logit → Relevanz für bekannte Modelle: sigmoid((logit − mitte) / breite). Für die bge-Reranker an Testfragen
# kalibriert: passende Abschnitte liegen über −3, indirekt passende um −6, unpassende unter −9 – die normale
# Sigmoid-Kurve würde alles unter −5 auf 0 drücken. Andere Modelle: normale Sigmoid-Kurve, Schwellen per „Bewerten“.
KALIBRIERUNG = {"BAAI/bge-reranker-v2-m3": (-5.0, 2.0), "BAAI/bge-reranker-v2-m3-int8": (-5.0, 2.0)}
TEXT_MAX = 4000  # Zeichen pro Kandidat an eine API (Kosten und Limits)
TIMEOUT_S = 30


def beschreibung(settings: dict) -> dict:
    """Wer rankt, über wen, lokal oder extern, startklar? Für Status, Info-Ansicht und Hinweise."""
    s = settings["suche"]
    mode = s["reranker"]
    if mode == "lokal":
        datei = s.get("reranker_onnx") or modelle_lokal.STANDARD_ONNX
        return {"art": "lokal", "modell": s["reranker_modell"], "anbieter": "in der App", "lokal": True,
                "bereit": modelle_lokal.bereit("reranker", s["reranker_modell"], datei)}
    if mode == "api":
        api = s["reranker_api"]
        url = einstellungen.rerank_url(api)
        return {"art": "api", "modell": api["modell"], "anbieter": ANBIETER.get(api["anbieter"], {}).get("name", api["anbieter"]),
                "lokal": bool(url) and einstellungen.url_is_local(url),
                "bereit": bool(url) and (bool(api["modell"]) or api.get("format") == "tei")}
    if mode == "llm":
        sec = einstellungen.llm_section(settings, "hilfe")
        return {"art": "llm", "modell": sec["modell"], "anbieter": ANBIETER[sec["anbieter"]]["name"],
                "lokal": einstellungen.is_local(sec), "bereit": True}
    return {"art": "aus", "modell": "", "anbieter": "", "lokal": True, "bereit": True}


def bewerten(settings: dict, frage: str, texte: list[str]) -> list[float]:
    """Rohwerte (Logits oder 0–1) für jeden Text, in derselben Reihenfolge."""
    s = settings["suche"]
    if s["reranker"] == "lokal":
        model = modelle_lokal.laden("reranker", s["reranker_modell"], s.get("reranker_onnx") or modelle_lokal.STANDARD_ONNX)
        return [float(x) for x in model.rerank(frage, texte)]
    if s["reranker"] == "api":
        api = s["reranker_api"]
        return api_bewerten(api, einstellungen.api_key(api["anbieter"], settings), frage, texte)
    raise ValueError(f"Reranker-Art „{s['reranker']}“ bewertet nicht über reranker.py")


def api_bewerten(api: dict, key: str, frage: str, texte: list[str]) -> list[float]:
    url = einstellungen.rerank_url(api)
    if not url:
        raise RuntimeError("Für die Rerank-API fehlt die Adresse.")
    texte = [t[:TEXT_MAX] for t in texte]
    if api.get("format") == "tei":
        body = {"query": frage, "texts": texte, "truncate": True}
    else:
        body = {"query": frage, "documents": texte}  # ohne top_n: alle APIs liefern dann jeden Text zurück
        if api.get("modell"):
            body["model"] = api["modell"]
    headers = {"Authorization": f"Bearer {key}"} if key else {}
    try:
        r = httpx.post(f"{url}/rerank", json=body, headers=headers, timeout=TIMEOUT_S)
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Rerank-API unter {url} nicht erreichbar ({type(exc).__name__}).") from exc
    if r.status_code != 200:
        raise RuntimeError(f"Rerank-API antwortet mit {r.status_code}: {_meldung(r)}")
    try:
        return _werte(r.json(), len(texte))
    except ValueError as exc:
        raise RuntimeError(f"Rerank-API: unerwartete Antwort ({exc}). Stimmt das Format (Cohere/Jina oder TEI)?") from exc


def _werte(daten, n: int) -> list[float]:
    """Cohere/Jina/Together: {"results": [{index, relevance_score}]}, Voyage: {"data": […]}, TEI: [{index, score}]."""
    eintraege = daten if isinstance(daten, list) else (daten.get("results") or daten.get("data") or [])
    werte: list[float | None] = [None] * n
    for e in eintraege:
        if not isinstance(e, dict):
            continue
        i, w = e.get("index"), e.get("relevance_score", e.get("score"))
        if isinstance(i, int) and 0 <= i < n and isinstance(w, int | float):
            werte[i] = float(w)
    if any(w is None for w in werte):
        raise ValueError(f"nur {sum(w is not None for w in werte)} von {n} Texten bewertet")
    return werte


def _meldung(r: httpx.Response) -> str:
    try:
        d = r.json()
    except ValueError:
        return r.text[:200] or "keine Details"
    if isinstance(d, dict):
        m = d.get("message") or d.get("detail") or d.get("error") or d
        if isinstance(m, dict):
            m = m.get("message") or m
        return str(m)[:300]
    return str(d)[:300]


def _sigmoid(z: float) -> float:
    return 1 / (1 + math.exp(-max(-50.0, min(50.0, z))))


def relevanzen(settings: dict, werte: list[float], alle: list[float] | None = None) -> tuple[list[float], bool]:
    """Rohwerte → Relevanz 0–1. Gibt zusätzlich zurück, ob umgerechnet wurde (dann waren es Logits).

    Lokale Cross-Encoder liefern Logits (bekannte Modelle mit Kalibrierung, sonst Sigmoid). APIs liefern meist schon
    0–1; liegen Werte außerhalb (z. B. llama.cpp), wird die Sigmoid-Kurve angewendet. `alle`: sämtliche Rohwerte
    dieses Durchgangs, damit die Entscheidung für alle Fassungen einer Frage gleich ausfällt.
    """
    s = settings["suche"]
    if s["reranker"] == "lokal":
        mitte, breite = KALIBRIERUNG.get(s["reranker_modell"], (0.0, 1.0))
    elif all(0.0 <= w <= 1.0 for w in (alle if alle is not None else werte)):
        return [round(w, 4) for w in werte], False
    else:
        mitte, breite = 0.0, 1.0
    return [round(_sigmoid((w - mitte) / breite), 4) for w in werte], True


def test(settings: dict) -> dict:
    """Probelauf mit einer Frage und drei Texten: Der passende sollte vorn liegen."""
    import time

    frage = "Darf ich Kunden duzen?"
    texte = ["Kunden werden grundsätzlich gesiezt, außer sie bieten selbst das Du an.",
             "Die Kaffeemaschine wird jeden Freitag entkalkt.",
             "Urlaub beantragst du mindestens zwei Wochen vorher im Personalportal."]
    start = time.perf_counter()
    roh = bewerten(settings, frage, texte)
    rel, umgerechnet = relevanzen(settings, roh)
    return {"ok": True, "sekunden": round(time.perf_counter() - start, 2), "relevanz": rel,
            "rohwerte": [round(w, 3) for w in roh] if umgerechnet else None, "passend_vorn": rel[0] == max(rel)}
