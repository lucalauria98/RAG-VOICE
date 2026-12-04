"""Suchen und Ranken.

1. Vektorsuche: Frage einbetten, nächste Vektoren holen. Pro Einheit (FAQ-Eintrag oder Dokument-Abschnitt)
   zählt der nächste ihrer Vektoren – bei FAQ-Einträgen also Original oder eine der Varianten.
2. Stichwortsuche (BM25): findet, was Embeddings gern übersehen – Namen, Nummern, Fachbegriffe.
3. Reciprocal Rank Fusion: beide Ranglisten zu einer zusammenführen (wie in Elasticsearch, OpenSearch, Weaviate).
4. Optional Reranking: ein Cross-Encoder oder das Sprachmodell liest Frage und Text zusammen und bewertet neu.

Ergebnis ist pro Kandidat eine "relevanz" von 0 bis 1 (höher = passender), an der graph.py entscheidet,
ob geantwortet, nachgefragt oder notiert wird.
"""

import json
import math
import re
from collections import Counter

import chromadb
import numpy as np

import anbieter
import einstellungen
from config import COLLECTION, DB_PATH, INDEX_PATH, MODELS_PATH

RRF_K = 60  # Standardwert aus dem RRF-Paper (Cormack et al. 2009)

client = chromadb.PersistentClient(path=str(DB_PATH))


def collection():
    try:
        return client.get_collection(COLLECTION)
    except Exception:
        return None


def index_info() -> dict:
    return json.loads(INDEX_PATH.read_text(encoding="utf-8")) if INDEX_PATH.exists() else {}


# ---------- Stichwortsuche (BM25) ----------

STOP = set(
    "der die das den dem des ein eine einer eines einem einen und oder aber ich du er sie es wir ihr mich dich mir dir "
    "uns euch sich ist sind bin bist war waren wird werden wurde kann kannst können darf darfst dürfen muss musst müssen "
    "soll sollst sollen will willst wollen mit von zu zum zur für auf aus bei nach über unter vor im in an am als wie "
    "was wer wo wann warum wieso welche welcher welches nicht kein keine noch auch schon nur mal so dann denn doch ja "
    "nein hey chef bitte eigentlich gibt gibts gibt's da dass ob wenn man habe hast hat haben the a an of to is".split()
)
SUFFIXES = ("ungen", "ung", "heit", "keit", "en", "er", "es", "e", "n", "s")


def tokens(text: str) -> list[str]:
    """Kleingeschrieben, ohne Füllwörter, mit grobem Stemming ("Kunden" und "Kunde" → "kund")."""
    out = []
    for word in re.findall(r"\w+", text.lower()):
        if len(word) < 2 or word in STOP:
            continue
        for suffix in SUFFIXES:
            if len(word) - len(suffix) >= 4 and word.endswith(suffix):
                word = word[: -len(suffix)]
                break
        out.append(word)
    return out


class BM25:
    """Okapi BM25 (k1 = 1,5, b = 0,75) – der Standard der klassischen Volltextsuche."""

    def __init__(self, docs: dict[str, str], k1: float = 1.5, b: float = 0.75) -> None:
        self.ids = list(docs)
        self.tf = [Counter(tokens(docs[i])) for i in self.ids]
        self.len = [sum(t.values()) for t in self.tf]
        self.avg = (sum(self.len) / len(self.len)) if self.len else 0
        df = Counter(term for t in self.tf for term in t)
        n = len(self.ids)
        self.idf = {term: math.log(1 + (n - f + 0.5) / (f + 0.5)) for term, f in df.items()}
        self.k1, self.b = k1, b

    def _expand(self, term: str) -> dict[str, float]:
        """Suchbegriff plus Teilwort-Treffer für zusammengesetzte Wörter: „kilometergeld“ findet auch
        „kilomet(er)“, „pauschale“ auch „verpflegungspauschale“ – mit halbem Gewicht."""
        if term in self.idf:
            return {term: 1.0}
        if len(term) < 5:
            return {}
        return {
            known: 0.5
            for known in self.idf
            if len(known) >= 5 and (term.startswith(known) or term.endswith(known) or known.startswith(term) or known.endswith(term))
        }

    def scores(self, query: str) -> dict[str, float]:
        terms: dict[str, float] = {}
        for term in tokens(query):
            for known, weight in self._expand(term).items():
                terms[known] = max(terms.get(known, 0), weight)
        out = {}
        for uid, tf, length in zip(self.ids, self.tf, self.len):
            score = 0.0
            for term, weight in terms.items():
                if term in tf:
                    f = tf[term]
                    score += weight * self.idf[term] * f * (self.k1 + 1) / (f + self.k1 * (1 - self.b + self.b * length / self.avg))
            if score > 0:
                out[uid] = score
        return out


_corpus_cache: dict = {}


def corpus(col) -> dict:
    """Alle Einheiten mit Text und Metadaten plus BM25-Index – neu gebaut, sobald neu eingelesen wurde."""
    key = (col.id, col.count(), index_info().get("stand"))
    if _corpus_cache.get("key") == key:
        return _corpus_cache
    data = col.get(include=["documents", "metadatas"])
    units: dict[str, dict] = {}
    lexical: dict[str, list[str]] = {}
    for doc, meta in zip(data["documents"], data["metadatas"]):
        uid = meta["unit"]
        if uid not in units:
            units[uid] = {"unit": uid, "art": meta["art"], "titel": meta["titel"], "text": doc,
                          "quelle": meta["quelle"], "pfad": meta.get("pfad", ""), "seite": meta.get("seite", 0)}
            lexical[uid] = [meta["titel"], doc]
        if meta.get("vektor") == "variante":
            lexical[uid].append(meta["via"])  # Varianten helfen auch der Stichwortsuche
    _corpus_cache.update(key=key, units=units, bm25=BM25({u: " ".join(t) for u, t in lexical.items()}))
    return _corpus_cache


# ---------- Suche ----------


def check_ready(settings: dict):
    col = collection()
    if col is None or col.count() == 0:
        raise RuntimeError("Die Wissensbasis ist noch nicht eingelesen – unter „Wissen“ auf „Einlesen“ klicken.")
    stored = index_info().get("embedding")
    current = anbieter.embedder(settings).id
    if stored and stored != current:
        raise RuntimeError(
            f"Das Embedding-Modell wurde geändert ({stored} → {current}). Bitte unter „Wissen“ neu einlesen."
        )
    return col


def search(queries: list[str], settings: dict | None = None) -> list[dict]:
    """Kandidaten für alle Suchtexte, sortiert nach der fusionierten Rangliste (bzw. nach Ähnlichkeit)."""
    settings = settings or einstellungen.load()
    s = settings["suche"]
    col = check_ready(settings)
    info = corpus(col)
    units = info["units"]
    query_vectors = anbieter.embedder(settings).embed(queries)

    # Vektorsuche: genug Vektoren holen, damit auch nach dem Zusammenfassen pro Einheit genug übrig bleiben.
    n = min(col.count(), max(60, s["kandidaten"] * 10))
    result = col.query(query_embeddings=query_vectors, n_results=n, include=["distances", "metadatas"])
    dense: dict[str, dict] = {}
    rank_lists: list[list[str]] = []
    for query, distances, metas in zip(queries, result["distances"], result["metadatas"]):
        order: list[str] = []
        for d, m in zip(distances, metas):
            uid = m["unit"]
            if uid not in order:
                order.append(uid)
            if uid not in dense or d < dense[uid]["abstand"]:
                dense[uid] = {"abstand": d, "via": m.get("via", ""), "vektor": m.get("vektor", ""), "suchtext": query}
        rank_lists.append(order)
    vector_rank = {u: i + 1 for i, u in enumerate(sorted(dense, key=lambda u: dense[u]["abstand"]))}

    # Stichwortsuche
    lexical_rank: dict[str, int] = {}
    if s["hybrid"]:
        best: dict[str, float] = {}
        for query in queries:
            scores = info["bm25"].scores(query)
            ranked = sorted(scores, key=scores.get, reverse=True)[:n]
            rank_lists.append(ranked)
            for uid, score in scores.items():
                best[uid] = max(best.get(uid, 0), score)
        lexical_rank = {u: i + 1 for i, u in enumerate(sorted(best, key=best.get, reverse=True))}

    # Reciprocal Rank Fusion: Summe von 1 / (60 + Rang) über alle Ranglisten.
    rrf: dict[str, float] = {}
    for ranking in rank_lists:
        for position, uid in enumerate(ranking, 1):
            rrf[uid] = rrf.get(uid, 0) + 1 / (RRF_K + position)
    if s["hybrid"]:
        chosen = sorted(rrf, key=rrf.get, reverse=True)[: s["kandidaten"]]
    else:
        chosen = sorted(dense, key=lambda u: dense[u]["abstand"])[: s["kandidaten"]]

    # Kandidaten nur aus der Stichwortsuche: Abstand trotzdem exakt nachrechnen.
    missing = [u for u in chosen if u not in dense]
    if missing:
        extra = col.get(where={"unit": {"$in": missing}}, include=["embeddings", "metadatas"])
        q = np.array(query_vectors, dtype=float)
        q /= np.linalg.norm(q, axis=1, keepdims=True)
        for vector, meta in zip(extra["embeddings"], extra["metadatas"]):
            v = np.asarray(vector, dtype=float)
            sims = q @ (v / np.linalg.norm(v))
            d = float(1 - sims.max())
            uid = meta["unit"]
            if uid not in dense or d < dense[uid]["abstand"]:
                dense[uid] = {"abstand": d, "via": meta.get("via", ""), "vektor": meta.get("vektor", ""),
                              "suchtext": queries[int(sims.argmax())]}

    out = []
    for uid in chosen:
        hit = {**units[uid], **dense[uid]}
        hit["aehnlichkeit"] = round(1 - hit["abstand"], 4)
        hit["relevanz"] = hit["aehnlichkeit"]
        hit["vektor_rang"] = vector_rank.get(uid)
        hit["bm25_rang"] = lexical_rank.get(uid)
        hit["rrf"] = round(rrf.get(uid, 0), 5)
        out.append(hit)
    return out


# ---------- Reranking ----------

_cross_encoders: dict = {}

# Logit → Relevanz 0…1: sigmoid((logit − mitte) / breite). Für die bge-Reranker an Testfragen kalibriert:
# passende Abschnitte liegen über −3, indirekt passende um −6, unpassende unter −9 – die normale Sigmoid-Kurve
# würde alles unter −5 auf 0 drücken. Andere Modelle: normale Sigmoid-Kurve.
CALIBRATION = {"BAAI/bge-reranker-v2-m3": (-5.0, 2.0), "BAAI/bge-reranker-v2-m3-int8": (-5.0, 2.0)}


def reranker_ready(model: str) -> bool:
    """Ist das Modell schon heruntergeladen? (ohne es zu laden)"""
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    spec = next((m for m in TextCrossEncoder.list_supported_models() if m["model"] == model), None)
    if spec is None or not spec.get("sources", {}).get("hf"):
        return False
    folder = MODELS_PATH / f"models--{spec['sources']['hf'].replace('/', '--')}"
    return any(folder.glob(f"snapshots/*/{spec['model_file']}"))


def _cross_encoder(model: str):
    if model not in _cross_encoders:
        from fastembed.rerank.cross_encoder import TextCrossEncoder  # erst laden, wenn er gebraucht wird

        MODELS_PATH.mkdir(parents=True, exist_ok=True)
        _cross_encoders[model] = TextCrossEncoder(model_name=model, cache_dir=str(MODELS_PATH))
    return _cross_encoders[model]


def rerank_text(hit: dict) -> str:
    return hit["text"] if hit["art"] == "faq" else f"{hit['titel']}\n{hit['text']}"


def rerank(questions: str | list[str], hits: list[dict], settings: dict | None = None) -> list[dict]:
    """Kandidaten neu bewerten. Ohne Reranker bleibt die Reihenfolge, Relevanz = Ähnlichkeit.

    Mehrere Fassungen der Frage (nach dem Umformulieren): Der Cross-Encoder bewertet jeden Kandidaten mit jeder
    Fassung, es zählt die beste. Das Sprachmodell bekommt die Fassungen als Hinweis dazu.
    """
    settings = settings or einstellungen.load()
    questions = [questions] if isinstance(questions, str) else list(questions)
    question = questions[0]
    mode = settings["suche"]["reranker"]
    for i, h in enumerate(hits, 1):
        h["vorher"] = i
    if mode == "aus" or not hits:
        return hits
    if mode == "lokal":
        model = _cross_encoder(settings["suche"]["reranker_modell"])
        texts = [rerank_text(h) for h in hits]
        best = [(-math.inf, "")] * len(hits)
        for q in questions:
            for i, score in enumerate(model.rerank(q, texts)):
                if score > best[i][0]:
                    best[i] = (float(score), q)
        center, width = CALIBRATION.get(settings["suche"]["reranker_modell"], (0.0, 1.0))
        for h, (score, q) in zip(hits, best):
            h["logit"] = round(score, 2)
            h["rerank"] = round(1 / (1 + math.exp(-(score - center) / width)), 4)
            if len(questions) > 1:
                h["rerank_frage"] = q
    else:
        listing = "\n\n".join(f"[{i}] {rerank_text(h)[:600]}" for i, h in enumerate(hits, 1))
        schema = {
            "type": "object",
            "properties": {"bewertungen": {"type": "array", "items": {
                "type": "object", "properties": {"nr": {"type": "integer"}, "punkte": {"type": "integer"}},
                "required": ["nr", "punkte"]}}},
            "required": ["bewertungen"],
        }
        result = anbieter.llm(settings).json(
            f"Frage eines Mitarbeiters: {question}\n"
            + (f"Gemeint sein könnte auch: {' / '.join(questions[1:])}\n" if len(questions) > 1 else "")
            + f"\nQuellen:\n\n{listing}\n\n"
            "Bewerte jede Quelle danach, ob sie die Frage beantwortet: 10 = beantwortet sie direkt, "
            "5 = verwandtes Thema, beantwortet sie aber nicht, 0 = hat nichts damit zu tun. "
            'Antworte als JSON: {"bewertungen": [{"nr": 1, "punkte": 7}, …]} mit einem Eintrag pro Quelle.',
            schema,
        )
        points = {int(b["nr"]): max(0, min(10, int(b["punkte"]))) for b in result["bewertungen"]}
        for i, h in enumerate(hits, 1):
            h["rerank"] = points.get(i, 0) / 10
    for h in hits:
        h["relevanz"] = h["rerank"]
    return sorted(hits, key=lambda h: h["relevanz"], reverse=True)


def zone(relevance: float, settings: dict | None = None) -> str:
    """Was bei dieser Relevanz passiert: antworten, nachfragen oder notieren."""
    t = einstellungen.thresholds(settings or einstellungen.load())
    if relevance >= t["antwort"]:
        return "antwort"
    if relevance >= t["rueckfrage"]:
        return "rueckfrage"
    return "nichts"
