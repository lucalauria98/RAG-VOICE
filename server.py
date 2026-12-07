"""Weboberfläche für "Frag den Boss": python server.py → http://localhost:8000

Der Server hört nur auf diesem Rechner (127.0.0.1). Die Seite selbst lädt nichts aus dem Internet. Ob Fragen
den Rechner verlassen, hängt allein vom gewählten Anbieter ab (Einstellungen) – die Oberfläche zeigt es an.
"""

import hashlib
import json
import queue
import threading
import time
from collections.abc import Callable, Iterator
from pathlib import Path

import numpy as np
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import anbieter
import einstellungen
import ingest
import suche
from antworten import append_entry, group, nearest, resolve, suggest_question
from boss_core import load_open_questions
from config import DOC_PATH, ROOT
from dokumente import ENDUNGEN
from graph import Session
from voice_steuerung import router as voice_router
from voice_telefon import router as telefon_router

UI_DIR = ROOT / "ui"

app = FastAPI(title="Frag den Boss")
app.mount("/ui", StaticFiles(directory=UI_DIR), name="ui")
app.include_router(voice_router)
app.include_router(telefon_router)

ingest_lock = threading.Lock()  # Einlesen ändert die Collection – nie zweimal gleichzeitig


# ---------- Hilfen ----------


def stream(work: Callable[[Callable[[dict], None]], dict]) -> StreamingResponse:
    """work(emit) im Hintergrund ausführen und jede Zwischenmeldung sofort als JSON-Zeile schicken.

    Jede Meldung bekommt "t" (Sekunden seit Start). Am Ende kommt {"typ": "fertig", …} oder {"typ": "fehler"}.
    """
    events: queue.Queue = queue.Queue()
    start = time.perf_counter()

    def emit(step: dict) -> None:
        events.put({"typ": "schritt", "t": round(time.perf_counter() - start, 2), **step})

    def run() -> None:
        try:
            events.put({"typ": "fertig", "t": round(time.perf_counter() - start, 2), **work(emit)})
        except Exception as exc:  # an die Oberfläche melden statt still abzubrechen
            events.put({"typ": "fehler", "meldung": f"{type(exc).__name__}: {exc}"})
        events.put(None)

    threading.Thread(target=run, daemon=True).start()

    def lines() -> Iterator[str]:
        while (event := events.get()) is not None:
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


def run_ingest(emit: Callable[[dict], None]) -> dict:
    with ingest_lock:
        return ingest.main(log=lambda text: emit({"schritt": "log", "text": text}))


def find_chunk(chunks: list[dict], key: str) -> int:
    for i, c in enumerate(chunks):
        if ingest.entry_key(c) == key:
            return i
    raise HTTPException(404, "Eintrag nicht gefunden – wurde die Datei inzwischen geändert? Bitte neu laden.")


def check_unique(chunks: list[dict], question: str, skip: int | None = None) -> None:
    for i, c in enumerate(chunks):
        if i != skip and c["question"].strip().lower() == question.strip().lower():
            raise HTTPException(409, f"Die Frage „{question}“ gibt es schon.")


def bad_request(exc: Exception) -> HTTPException:
    return HTTPException(400, str(exc))


# ---------- Seite & Status ----------


@app.get("/")
def index() -> FileResponse:
    return FileResponse(UI_DIR / "index.html")


def _reachable(section: dict) -> bool:
    """Läuft der lokale Server (Ollama, LM Studio)? Externe APIs werden nicht bei jedem Status angepingt."""
    if not einstellungen.is_local(section):
        return True
    try:
        anbieter.list_models(section, "text")
        return True
    except Exception:
        return False


@app.get("/api/status")
def status() -> dict:
    settings = einstellungen.load()
    s = settings["suche"]
    llm, emb = settings["llm"], settings["embedding"]
    info = suche.index_info()
    col = suche.collection()
    state = ingest.pending()
    rerank_ready = s["reranker"] != "lokal" or suche.reranker_ready(s["reranker_modell"])
    return {
        "llm": {"label": f"{llm['modell']}", "anbieter": einstellungen.ANBIETER[llm["anbieter"]]["name"],
                "lokal": einstellungen.is_local(llm), "erreichbar": _reachable(llm)},
        "embedding": {"label": emb["modell"], "anbieter": einstellungen.ANBIETER[emb["anbieter"]]["name"],
                      "lokal": einstellungen.is_local(emb), "erreichbar": _reachable(emb)},
        "reranker": {"art": s["reranker"], "modell": s["reranker_modell"], "bereit": rerank_ready},
        "hybrid": s["hybrid"],
        "index": {
            "eingelesen": col is not None and col.count() > 0,
            "aktuell": state["aktuell"],
            "grund": state.get("grund", ""),
            "stand": info.get("stand", ""),
            **(info.get("ergebnis") or {}),
        },
        "offene_fragen": len(load_open_questions()),
        "modus": einstellungen.relevance_mode(settings),
        "schwellen": einstellungen.thresholds(settings),
        "top_k": s["top_k"],
        "info_ansicht": settings["ansicht"]["info"],
    }


# ---------- Einstellungen ----------


@app.get("/api/einstellungen")
def settings_get() -> dict:
    return {
        "werte": einstellungen.public(),
        "anbieter": einstellungen.ANBIETER,
        "reranker": einstellungen.RERANKER,
        "reranker_modelle": [
            {"id": m, "name": name, "bereit": suche.reranker_ready(m)} for m, name in einstellungen.RERANKER_MODELLE.items()
        ],
        "standard": einstellungen.DEFAULTS,
    }


@app.put("/api/einstellungen")
def settings_put(patch: dict) -> dict:
    before = einstellungen.load()
    try:
        after = einstellungen.save(patch)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    changed_embedding = anbieter.embedder(before).id != anbieter.embedder(after).id
    changed_chunks = before["dokumente"] != after["dokumente"]
    return {"werte": einstellungen.public(after), "neu_einlesen": changed_embedding or changed_chunks}


class TestIn(BaseModel):
    bereich: str  # "llm" | "embedding"
    werte: dict = {}  # noch nicht gespeicherte Formularwerte: {"anbieter", "modell", "url"} und ggf. "schluessel"


def _with_form(body: TestIn) -> dict:
    """Gespeicherte Einstellungen, überlagert mit den Formularwerten – ohne zu speichern."""
    settings = einstellungen.load()
    values = dict(body.werte)
    key = values.pop("schluessel", None)
    settings[body.bereich] = {**settings[body.bereich], **values}
    if key:
        settings["schluessel"] = {**settings["schluessel"], settings[body.bereich]["anbieter"]: key}
    return settings


@app.post("/api/einstellungen/test")
def settings_test(body: TestIn) -> dict:
    try:
        return anbieter.test(body.bereich, _with_form(body))
    except Exception as exc:
        return {"ok": False, "meldung": f"{type(exc).__name__}: {exc}"[:400]}


@app.post("/api/modelle")
def models(body: TestIn) -> dict:
    settings = _with_form(body)
    kind = "embedding" if body.bereich == "embedding" else "text"
    try:
        return {"modelle": anbieter.list_models(settings[body.bereich], kind, settings)}
    except Exception as exc:
        raise HTTPException(400, f"Modelle konnten nicht geladen werden: {type(exc).__name__}: {exc}"[:400])


class RerankerIn(BaseModel):
    modell: str


@app.post("/api/reranker/laden")
def reranker_load(body: RerankerIn) -> StreamingResponse:
    def work(emit):
        if not suche.reranker_ready(body.modell):
            emit({"schritt": "log", "text": f"Lade {body.modell} herunter – das passiert nur einmal …"})
        suche._cross_encoder(body.modell)
        emit({"schritt": "log", "text": "Modell ist bereit."})
        return {"bereit": True}

    return stream(work)


# ---------- Chat ----------

sessions: dict[str, Session] = {}


class ChatIn(BaseModel):
    sitzung: str
    text: str


@app.post("/api/chat")
def chat(body: ChatIn) -> StreamingResponse:
    if not body.text.strip():
        raise HTTPException(400, "Leere Nachricht.")
    session = sessions.setdefault(body.sitzung, Session(body.sitzung))
    return stream(lambda emit: session.handle(body.text, on_step=emit))


@app.delete("/api/chat/{sitzung}")
def chat_reset(sitzung: str) -> dict:
    session = sessions.pop(sitzung, None)
    if session:
        session.reset()
    return {"ok": True}


# ---------- Wissensbasis (Fragen & Antworten in docs/boss.md) ----------


class EntryIn(BaseModel):
    frage: str
    antwort: str


@app.get("/api/wissen")
def knowledge() -> dict:
    variants = ingest.load_variants()
    entries = []
    for c in ingest.load_chunks(DOC_PATH):
        key = ingest.entry_key(c)
        entries.append({
            "key": key,
            "frage": c["question"],
            "antwort": c["answer"],
            "varianten": variants.get(key, {}).get("varianten"),  # None = noch nicht eingelesen
        })
    return {"datei": DOC_PATH.name, "eintraege": entries}


def _entry(body: EntryIn) -> tuple[str, str]:
    question, answer = body.frage.strip(), body.antwort.strip()
    if not question or not answer:
        raise HTTPException(400, "Frage und Antwort dürfen nicht leer sein.")
    return question, answer


@app.post("/api/wissen")
def knowledge_add(body: EntryIn) -> StreamingResponse:
    question, answer = _entry(body)
    check_unique(ingest.load_chunks(DOC_PATH), question)
    append_entry(question, answer)
    return stream(run_ingest)


@app.put("/api/wissen/{key}")
def knowledge_edit(key: str, body: EntryIn) -> StreamingResponse:
    question, answer = _entry(body)
    chunks = ingest.load_chunks(DOC_PATH)
    i = find_chunk(chunks, key)
    check_unique(chunks, question, skip=i)
    chunks[i] = {"question": question, "answer": answer}
    ingest.save_chunks(chunks)
    return stream(run_ingest)


@app.delete("/api/wissen/{key}")
def knowledge_delete(key: str) -> StreamingResponse:
    chunks = ingest.load_chunks(DOC_PATH)
    del chunks[find_chunk(chunks, key)]
    ingest.save_chunks(chunks)
    return stream(run_ingest)


@app.post("/api/einlesen")
def reingest() -> StreamingResponse:
    return stream(run_ingest)


# ---------- Quellen: Ordner, Dateien, Uploads ----------


@app.get("/api/quellen")
def sources() -> dict:
    info = suche.index_info()
    stats = info.get("quellen", {})
    out = []
    for s in ingest.load_sources():
        path = Path(s["pfad"])
        out.append({**s, "vorhanden": path.exists(), "ordner": path.is_dir(), "stand": stats.get(s["id"])})
    return {"quellen": out, "endungen": sorted(ENDUNGEN)}


@app.get("/api/quellen/{source_id}/dateien")
def source_files(source_id: str) -> dict:
    source = next((s for s in ingest.load_sources() if s["id"] == source_id), None)
    if source is None:
        raise HTTPException(404, "Unbekannte Quelle.")
    cache = suche.index_info().get("dateien", {})
    files = []
    for path, rel in ingest.source_files(source):
        cached = cache.get(f"{source_id}|{rel}")
        if source["typ"] == "faq":
            files.append({"datei": rel, "abschnitte": None, "fehler": None, "eingelesen": True})
        else:
            files.append({
                "datei": rel,
                "abschnitte": len(cached["abschnitte"]) if cached else None,
                "fehler": cached["fehler"] if cached else None,
                "eingelesen": bool(cached) and cached["stempel"] == ingest._file_stamp(path),
            })
    return {"dateien": files}


class SourceIn(BaseModel):
    typ: str  # "ordner" | "faq"
    pfad: str
    name: str = ""


@app.post("/api/quellen")
def source_add(body: SourceIn) -> StreamingResponse:
    if body.typ not in {"ordner", "faq"}:
        raise HTTPException(400, "Unbekannter Typ.")
    try:
        ingest.add_source(body.typ, body.pfad, body.name)
    except ValueError as exc:
        raise bad_request(exc)
    return stream(run_ingest)


@app.delete("/api/quellen/{source_id}")
def source_remove(source_id: str) -> StreamingResponse:
    try:
        ingest.remove_source(source_id)
    except ValueError as exc:
        raise bad_request(exc)
    return stream(run_ingest)


class UploadIn(BaseModel):
    name: str


@app.post("/api/quellen/upload")
def upload_start(body: UploadIn) -> dict:
    return ingest.new_upload_folder(body.name)


@app.put("/api/quellen/{source_id}/datei")
async def upload_file(source_id: str, pfad: str, request: Request) -> dict:
    try:
        ingest.save_upload(source_id, pfad, await request.body())
    except ValueError as exc:
        raise bad_request(exc)
    return {"ok": True}


@app.get("/api/ordner")
def browse(pfad: str = "") -> dict:
    """Ordner auf diesem Rechner durchblättern, um einen als Quelle zu wählen (nur Ordner und lesbare Dateien)."""
    folder = Path(pfad).expanduser() if pfad else Path.home()
    try:
        folder = folder.resolve()
        entries = sorted(folder.iterdir(), key=lambda p: p.name.lower())
    except (OSError, PermissionError) as exc:
        raise HTTPException(400, f"Ordner kann nicht geöffnet werden: {exc}")
    dirs, files = [], 0
    for e in entries:
        if e.name.startswith("."):
            continue
        try:
            if e.is_dir():
                dirs.append(e.name)
            elif e.suffix.lower() in ENDUNGEN:
                files += 1
        except OSError:
            continue
    return {
        "pfad": str(folder),
        "eltern": str(folder.parent) if folder.parent != folder else None,
        "ordner": dirs,
        "dateien": files,
        "favoriten": [{"name": n, "pfad": str(Path.home() / n)} for n in ("Desktop", "Documents", "Downloads") if (Path.home() / n).is_dir()],
    }


# ---------- Vektorkarte ----------

MAP_MAX = 1500  # mehr Punkte machen die Karte unübersichtlich und t-SNE langsam
PERPLEXITY = 5  # etwa so viele Nachbarn zählen pro Punkt – ein FAQ-Eintrag hat 6 Vektoren
_layout_cache: dict = {}


def affinities(distances: np.ndarray, perplexity: float) -> np.ndarray:
    """Gewichte der Nachbarn eines Punktes: nahe Vektoren zählen viel, ferne fast nichts (wie bei t-SNE)."""
    d = 2 * (distances - distances.min())  # 2 × Kosinus-Abstand = quadrierter Abstand normierter Vektoren
    target, lo, hi, beta = np.log(perplexity), 0.0, np.inf, 1.0
    for _ in range(100):
        p = np.exp(-d * beta)
        total = p.sum()
        entropy = np.log(total) + beta * (d * p).sum() / total
        if abs(entropy - target) < 1e-5:
            break
        if entropy > target:
            lo, beta = beta, beta * 2 if hi == np.inf else (beta + hi) / 2
        else:
            hi, beta = beta, (beta + lo) / 2
    return p / total


def tsne(distances: np.ndarray, start: np.ndarray, iterations: int = 750) -> np.ndarray:
    """2D-Karte, auf der Vektoren mit ähnlicher Bedeutung nebeneinander liegen (t-SNE).

    Nachbarschaften stimmen, Abstände zwischen weit entfernten Gruppen sind dagegen nicht maßstabsgetreu.
    """
    n = len(distances)
    perplexity = min(PERPLEXITY, (n - 1) / 3)
    p = np.zeros((n, n))
    for i in range(n):
        others = np.arange(n) != i
        p[i, others] = affinities(distances[i, others], perplexity)
    p = np.maximum((p + p.T) / (2 * n), 1e-12)

    y = start / (start[:, 0].std() or 1) * 1e-4
    velocity, gains = np.zeros_like(y), np.ones_like(y)
    rate = max(n / 12, 50)
    for it in range(iterations):
        exaggeration, momentum = (12, 0.5) if it < 250 else (1, 0.8)  # erst grob Gruppen bilden, dann verfeinern
        diff = y[:, None] - y[None]
        kernel = 1 / (1 + (diff**2).sum(axis=-1))
        np.fill_diagonal(kernel, 0)
        q = np.maximum(kernel / kernel.sum(), 1e-12)
        grad = 4 * (((exaggeration * p - q) * kernel)[:, :, None] * diff).sum(axis=1)
        gains = np.where(np.sign(grad) != np.sign(velocity), gains + 0.2, gains * 0.8).clip(0.01)
        velocity = momentum * velocity - rate * gains * grad
        y = y + velocity
        y -= y.mean(axis=0)
    return y


def place(distances: np.ndarray, layout: np.ndarray) -> np.ndarray:
    """Eine neue Frage in die fertige Karte setzen: dorthin, wo ihre nächsten Vektoren liegen."""
    weights = affinities(distances, min(PERPLEXITY, (len(distances) - 1) / 3))
    return weights @ layout


def map_layout() -> dict:
    col = suche.check_ready(einstellungen.load())
    data = col.get(include=["embeddings", "metadatas"])
    order = np.argsort([m["unit"] for m in data["metadatas"]])  # stabile Reihenfolge, unabhängig von der DB
    if len(order) > MAP_MAX:
        # Alle FAQ-Vektoren behalten, Dokument-Abschnitte gleichmäßig ausdünnen.
        faq = [i for i in order if data["metadatas"][i]["art"] == "faq"]
        docs = [i for i in order if data["metadatas"][i]["art"] != "faq"]
        keep = max(MAP_MAX - len(faq), 0)
        order = np.array(faq + docs[:: max(1, len(docs) // keep)][:keep] if keep else faq[:MAP_MAX])
    metas = [data["metadatas"][i] for i in order]
    fingerprint = hashlib.sha1(json.dumps([data["ids"][i] for i in order]).encode()).hexdigest()
    if _layout_cache.get("fingerprint") != fingerprint:
        vectors = np.array([data["embeddings"][i] for i in order], dtype=float)
        vectors /= np.linalg.norm(vectors, axis=1, keepdims=True)
        distances = np.clip(1 - vectors @ vectors.T, 0, None)
        np.fill_diagonal(distances, 0)
        # Start mit PCA (damit die Karte bei jedem Aufruf gleich aussieht), dann Nachbarschaften herausarbeiten.
        centered = vectors - vectors.mean(axis=0)
        start = centered @ np.linalg.svd(centered, full_matrices=False)[2][:2].T
        layout = tsne(distances, start)
        points = [
            {"id": data["ids"][i], "unit": m["unit"], "titel": m["titel"], "art": m["art"], "vektor": m["vektor"],
             "text": m.get("via", "")[:300]}
            for i, m in zip(order, metas)
        ]
        _layout_cache.update(fingerprint=fingerprint, vectors=vectors, layout=layout, points=points,
                             gesamt=len(data["ids"]))
    return _layout_cache


class MapIn(BaseModel):
    fragen: list[str] = []


@app.post("/api/karte")
def vector_map(body: MapIn) -> dict:
    try:
        cache = map_layout()
    except RuntimeError as exc:
        raise HTTPException(409, str(exc))
    settings = einstellungen.load()
    vectors, layout, points = cache["vectors"], cache["layout"], cache["points"]
    queries = []
    texts = [q.strip() for q in body.fragen if q.strip()]
    if texts:
        embedded = np.array(anbieter.embedder(settings).embed(texts), dtype=float)
        embedded /= np.linalg.norm(embedded, axis=1, keepdims=True)
        for text, vector in zip(texts, embedded):
            d = np.clip(1 - vectors @ vector, 0, None)
            best: dict[str, dict] = {}  # wie bei der Suche: pro Einheit zählt der nächste Vektor
            for idx, dist in enumerate(d):
                u = points[idx]["unit"]
                if u not in best or dist < best[u]["abstand"]:
                    best[u] = {"titel": points[idx]["titel"], "art": points[idx]["art"], "abstand": float(dist),
                               "punkt": points[idx]["id"]}
            ranked = sorted(best.values(), key=lambda h: h["abstand"])[: settings["suche"]["top_k"]]
            for h in ranked:
                h["aehnlichkeit"] = round(1 - h.pop("abstand"), 3)
            x, y = place(d, layout)
            queries.append({"text": text, "x": float(x), "y": float(y), "treffer": ranked})
    return {
        "punkte": [{**p, "x": float(x), "y": float(y)} for p, (x, y) in zip(points, layout)],
        "fragen": queries,
        "gesamt": cache["gesamt"],
    }


# ---------- Offene Fragen (für den Chef) ----------


class IdsIn(BaseModel):
    ids: list[str]


class ResolveIn(BaseModel):
    ids: list[str]
    frage: str
    antwort: str


@app.get("/api/offen")
def open_questions() -> dict:
    entries = load_open_questions()
    if not entries:
        return {"gruppen": [], "anzahl": 0}
    groups = []
    for members in group(entries):
        try:
            near = nearest([e["frage"] for e in members])
        except RuntimeError:
            near = None
        groups.append({"ids": [e["id"] for e in members], "fragen": members, "naechster": near,
                       "abgedeckt": bool(near and near["abgedeckt"])})
    groups.sort(key=lambda g: -len(g["fragen"]))
    return {"gruppen": groups, "anzahl": len(entries)}


@app.post("/api/offen/vorschlag")
def open_suggest(body: IdsIn) -> dict:
    questions = [e["frage"] for e in load_open_questions() if e["id"] in set(body.ids)]
    if not questions:
        raise HTTPException(404, "Diese Fragen sind nicht mehr offen.")
    return {"frage": suggest_question(questions)}


@app.post("/api/offen/antworten")
def open_answer(body: ResolveIn) -> StreamingResponse:
    question, answer = body.frage.strip(), body.antwort.strip()
    if not question or not answer:
        raise HTTPException(400, "Frage und Antwort dürfen nicht leer sein.")
    members = [e for e in load_open_questions() if e["id"] in set(body.ids)]
    if not members:
        raise HTTPException(404, "Diese Fragen sind nicht mehr offen.")
    check_unique(ingest.load_chunks(DOC_PATH), question)
    append_entry(question, answer)
    resolve(members)
    return stream(run_ingest)


@app.post("/api/offen/erledigen")
def open_done(body: IdsIn) -> dict:
    resolve([{"id": i} for i in body.ids])
    return {"ok": True}


if __name__ == "__main__":
    import uvicorn

    print("Frag den Boss läuft auf http://localhost:8000", flush=True)
    uvicorn.run(app, host="127.0.0.1", port=8000, log_level="warning")
