"""Bewerten: Wie gut finden Embedding-Modell und Reranker den richtigen Eintrag – und welche Schwellen passen?

Testfragen sind Varianten aus der eigenen Wissensbasis (je Eintrag eine, zufällig mit festem Startwert, also bei jedem
Lauf dieselben). Ihr eigener Vektor zählt dabei nicht mit, sonst fände sich die Variante einfach selbst.
Gemessen wird:
- Vektorsuche: Platz des richtigen Eintrags (Treffer@1, Treffer@K, MRR) – vergleicht Embedding-Modelle,
- nach dem Ranking: Platz des richtigen Eintrags mit dem eingestellten Reranker,
- Zeit pro Frage für Suche und Ranking,
- Relevanz des richtigen Eintrags („positiv“) und des stärksten falschen („negativ“). Der stärkste falsche Treffer
  steht für eine Frage, zu der nichts hinterlegt ist: Liegt er über „Antworten ab“, würde aus dem falschen Eintrag
  geantwortet (das Sprachmodell prüft dann zwar noch, aber das ist die riskante Richtung).
Vorschlag: „Antworten ab“ trennt positiv und negativ am besten (Youden-Index, bei Gleichstand der höhere Wert;
am echten Index ergibt das für bge-reranker-v2-m3 genau die von Hand kalibrierten 0,60), „Nachfragen ab“ liegt so,
dass höchstens 5 % der richtigen Einträge darunter fallen und notiert würden.
Grenzen: Varianten sind vom Sprachmodell erzeugt und ähneln dem Original oft stärker als echte Mitarbeiterfragen.
"""

import random
import time
from collections.abc import Callable

import numpy as np

import anbieter
import einstellungen
import suche

SEED = 42


def _testfragen(col, anzahl: int) -> list[tuple[str, str]]:
    """(Einheit, Variante) – je FAQ-Eintrag mit Varianten eine, reproduzierbar ausgewählt."""
    data = col.get(where={"vektor": "variante"}, include=["metadatas"])
    by_unit: dict[str, list[str]] = {}
    for m in data["metadatas"]:
        by_unit.setdefault(m["unit"], []).append(m["via"])
    units = sorted(by_unit)
    rng = random.Random(SEED)
    rng.shuffle(units)
    return [(u, rng.choice(sorted(by_unit[u]))) for u in units[:anzahl]]


def _norm(m: np.ndarray) -> np.ndarray:
    return m / np.linalg.norm(m, axis=-1, keepdims=True)


def _aehnlichkeit_ohne(col, unit: str, frage: str, qvec: np.ndarray) -> float:
    """Beste Kosinus-Ähnlichkeit der Einheit zur Frage, ohne den Vektor der Frage selbst."""
    data = col.get(where={"unit": unit}, include=["embeddings", "metadatas"])
    vecs = [e for e, m in zip(data["embeddings"], data["metadatas"]) if m.get("via") != frage]
    if not len(vecs):
        return 0.0
    return float((_norm(np.asarray(vecs, dtype=float)) @ qvec).max())


def _vektor_rang(col, unit: str, frage: str, qvec: list[float], n: int) -> int | None:
    """Platz des richtigen Eintrags in der reinen Vektorsuche, ohne den Vektor der Frage selbst."""
    res = col.query(query_embeddings=[qvec], n_results=min(col.count(), n), include=["metadatas"])
    order: list[str] = []
    for m in res["metadatas"][0]:
        if m["unit"] == unit and m.get("via") == frage:
            continue
        if m["unit"] not in order:
            order.append(m["unit"])
    return order.index(unit) + 1 if unit in order else None


def _quantil(werte: list[float], q: float) -> float:
    return float(np.quantile(np.asarray(werte, dtype=float), q)) if werte else 0.0


def vorschlag(positiv: list[float], negativ: list[float]) -> dict:
    """Schwellen aus den Relevanzen der richtigen und der stärksten falschen Treffer."""
    werte = sorted({round(x, 4) for x in positiv + negativ})
    best_t, best_j = werte[-1] if werte else 0.6, -2.0
    for t in werte:
        j = np.mean([p >= t for p in positiv]) - np.mean([n >= t for n in negativ])
        if j > best_j + 1e-9 or (abs(j - best_j) <= 1e-9 and t > best_t):
            best_t, best_j = t, j
    darunter = [w for w in werte if w < best_t]
    antwort = round(min(max((best_t + darunter[-1]) / 2 if darunter else best_t, 0.07), 1.0), 2)  # mitten in die Lücke
    # Nachfragen ab: höchstens 5 % der richtigen Einträge darunter (bei wenigen Testfragen: der niedrigste)
    unten = sorted(positiv)[int(len(positiv) * 0.05)] if positiv else antwort
    rueckfrage = round(min(max(unten - 0.01, 0.05), antwort - 0.05), 2)
    return {"antwort": antwort, "rueckfrage": rueckfrage}


def auswirkung(positiv: list[float], negativ: list[float], schwellen: dict) -> dict:
    """Was mit diesen Schwellen passieren würde – für passende Fragen und für Fragen ohne Eintrag."""
    a, r = schwellen["antwort"], schwellen["rueckfrage"]

    def anteile(werte):
        n = len(werte) or 1
        return {"antworten": round(sum(w >= a for w in werte) / n, 3),
                "nachfragen": round(sum(r <= w < a for w in werte) / n, 3),
                "notieren": round(sum(w < r for w in werte) / n, 3)}

    return {"passend": anteile(positiv), "ohne_eintrag": anteile(negativ)}


def bewerten(settings: dict | None = None, anzahl: int = 30, log: Callable[[str], None] = print) -> dict:
    settings = settings or einstellungen.load()
    s = settings["suche"]
    col = suche.check_ready(settings)
    info = suche.corpus(col)
    fragen = _testfragen(col, max(3, min(int(anzahl), 200)))
    if len(fragen) < 3:
        raise RuntimeError("Zu wenige Einträge mit Varianten – erst Fragen & Antworten anlegen und einlesen.")
    mode = s["reranker"]
    log(f"{len(fragen)} Testfragen aus deiner Wissensbasis, Ranking: {einstellungen.RERANKER[mode]}")

    embedder = anbieter.embedder(settings)
    t0 = time.perf_counter()
    qvecs = embedder.embed([q for _, q in fragen], art="frage")
    zeit_embedding = (time.perf_counter() - t0) / len(fragen)
    n_dense = max(60, s["kandidaten"] * 10)

    positiv, negativ, vektor_raenge, raenge, beispiele = [], [], [], [], []
    zeit_suche = zeit_ranking = 0.0
    for i, ((unit, frage), qvec) in enumerate(zip(fragen, qvecs), 1):
        q = _norm(np.asarray(qvec, dtype=float))
        vektor_raenge.append(_vektor_rang(col, unit, frage, qvec, n_dense))

        t0 = time.perf_counter()
        hits = suche.search([frage], settings)
        zeit_suche += time.perf_counter() - t0
        pos = next((h for h in hits if h["unit"] == unit), None)
        if pos is None:  # Suche hat ihn nicht unter die Kandidaten gebracht: trotzdem bewerten lassen
            pos = {**info["units"][unit], "abstand": 0.0, "via": "", "vektor": "", "suchtext": frage}
            hits.append(pos)
        sim = _aehnlichkeit_ohne(col, unit, frage, q)
        pos["aehnlichkeit"] = pos["relevanz"] = round(sim, 4)
        pos["abstand"] = round(1 - sim, 4)

        t0 = time.perf_counter()
        ranked = suche.rerank([frage], hits, settings)
        zeit_ranking += time.perf_counter() - t0
        ranked = sorted(ranked, key=lambda h: h["relevanz"], reverse=True)
        rang = next(k for k, h in enumerate(ranked, 1) if h["unit"] == unit)
        falsche = [h for h in ranked if h["unit"] != unit]
        staerkster = falsche[0] if falsche else None
        p = float(next(h["relevanz"] for h in ranked if h["unit"] == unit))
        n = float(staerkster["relevanz"]) if staerkster else 0.0
        positiv.append(p)
        negativ.append(n)
        raenge.append(rang)
        beispiele.append({"frage": frage, "eintrag": info["units"][unit]["titel"], "rang": rang, "relevanz": round(p, 3),
                          "falsch": staerkster["titel"] if staerkster else "", "relevanz_falsch": round(n, 3)})
        if i % 5 == 0 or i == len(fragen):
            log(f"  {i}/{len(fragen)} bewertet")

    def treffer(raenge_, k):
        return round(sum(1 for r in raenge_ if r is not None and r <= k) / len(raenge_), 3)

    def mrr(raenge_):
        return round(float(np.mean([1 / r if r else 0 for r in raenge_])), 3)

    aktuell = einstellungen.thresholds(settings)
    neu = vorschlag(positiv, negativ)
    # Die auffälligsten Fälle zuerst: richtiger Eintrag nicht vorn oder knapp vor dem falschen
    beispiele.sort(key=lambda b: (b["rang"] == 1, b["relevanz"] - b["relevanz_falsch"]))
    return {
        "schluessel": einstellungen.relevance_key(settings),
        "modus": einstellungen.relevance_mode(settings),
        "embedding": embedder.label,
        "ranking": einstellungen.RERANKER[mode],
        "fragen": len(fragen),
        "vektor": {"treffer_1": treffer(vektor_raenge, 1), "treffer_k": treffer(vektor_raenge, s["kandidaten"]),
                   "k": s["kandidaten"], "mrr": mrr(vektor_raenge)},
        "ergebnis": {"treffer_1": treffer(raenge, 1), "treffer_3": treffer(raenge, 3), "mrr": mrr(raenge)},
        "zeit_ms": {"embedding": round(zeit_embedding * 1000), "suche": round(zeit_suche / len(fragen) * 1000),
                    "ranking": round(zeit_ranking / len(fragen) * 1000)},
        "positiv": {"median": round(_quantil(positiv, 0.5), 3), "p10": round(_quantil(positiv, 0.1), 3)},
        "negativ": {"median": round(_quantil(negativ, 0.5), 3), "p90": round(_quantil(negativ, 0.9), 3)},
        "aktuell": {"schwellen": aktuell, **auswirkung(positiv, negativ, aktuell)},
        "vorschlag": {"schwellen": neu, **auswirkung(positiv, negativ, neu)},
        "beispiele": beispiele[:6],
    }
