"""Schnittstellen für austauschbare Modelle: lokale Modelle laden, Reranker testen, Suche bewerten.

Angebaut an server.py (eigener Router), damit die Server-Struktur bleibt, wie sie ist.
"""

import json
import queue
import threading
import time
from collections.abc import Callable, Iterator

from fastapi import APIRouter, HTTPException
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

import bewertung
import einstellungen
import modelle_lokal
import reranker

router = APIRouter(prefix="/api/modelle")
_bewertung_laeuft = threading.Lock()


def _stream(work: Callable[[Callable[[dict], None]], dict]) -> StreamingResponse:
    """Wie server.stream: work(emit) im Hintergrund, jede Meldung als JSON-Zeile, am Ende "fertig" oder "fehler"."""
    events: queue.Queue = queue.Queue()
    start = time.perf_counter()

    def emit(step: dict) -> None:
        events.put({"typ": "schritt", "t": round(time.perf_counter() - start, 2), **step})

    def run() -> None:
        try:
            events.put({"typ": "fertig", "t": round(time.perf_counter() - start, 2), **work(emit)})
        except Exception as exc:
            events.put({"typ": "fehler", "meldung": f"{type(exc).__name__}: {exc}"[:500]})
        events.put(None)

    threading.Thread(target=run, daemon=True).start()

    def lines() -> Iterator[str]:
        while (event := events.get()) is not None:
            yield json.dumps(event, ensure_ascii=False) + "\n"

    return StreamingResponse(lines(), media_type="application/x-ndjson")


def reranker_modelle() -> list[dict]:
    """Alle lokalen Cross-Encoder: empfohlene (mit deutscher Beschreibung) zuerst, dann mehrsprachige, dann der Rest."""
    out = []
    for m in modelle_lokal.liste("reranker"):
        name = einstellungen.RERANKER_MODELLE.get(m["id"])
        groesse = f"{m['groesse_gb']:.2f}".replace(".", ",") + " GB" if m["groesse_gb"] else "Größe unbekannt"
        out.append({**m, "empfohlen": bool(name),
                    "name": name or f"{m['id']} ({'mehrsprachig' if m['mehrsprachig'] else 'nur Englisch'}, {groesse})"})
    reihenfolge = list(einstellungen.RERANKER_MODELLE)
    return sorted(out, key=lambda m: (not m["empfohlen"], reihenfolge.index(m["id"]) if m["empfohlen"] else 0,
                                      not m["mehrsprachig"], m["id"].lower()))


@router.get("/lokal")
def lokal(art: str = "embedding") -> dict:
    if art not in ("embedding", "reranker"):
        raise HTTPException(400, "art: embedding oder reranker")
    return {"modelle": reranker_modelle() if art == "reranker" else modelle_lokal.liste("embedding")}


class LadenIn(BaseModel):
    art: str  # "embedding" | "reranker"
    modell: str
    datei: str = modelle_lokal.STANDARD_ONNX  # nur für eigene Cross-Encoder


@router.post("/laden")
def laden(body: LadenIn) -> StreamingResponse:
    if body.art not in ("embedding", "reranker"):
        raise HTTPException(400, "art: embedding oder reranker")

    def work(emit):
        if not modelle_lokal.bereit(body.art, body.modell, body.datei):
            emit({"schritt": "log", "text": f"Lade {body.modell} herunter – das passiert nur einmal …"})
        model = modelle_lokal.laden(body.art, body.modell, body.datei)
        if body.art == "reranker":  # eigene Modelle: einmal rechnen, damit Fehler (falsche Datei) gleich auffallen
            model.rerank("Test", ["Test"])
        emit({"schritt": "log", "text": "Modell ist bereit."})
        return {"bereit": True}

    return _stream(work)


class RerankTestIn(BaseModel):
    werte: dict = {}  # noch nicht gespeicherte Formularwerte des Abschnitts "suche" (reranker, reranker_modell, …)
    schluessel: str | None = None  # neu eingegebener API-Key für den Rerank-Anbieter


@router.post("/reranker/test")
def reranker_test(body: RerankTestIn) -> dict:
    settings = einstellungen.load()
    keep = ("reranker", "reranker_modell", "reranker_onnx", "reranker_api")
    settings["suche"] = {**settings["suche"], **{k: v for k, v in body.werte.items() if k in keep}}
    s = settings["suche"]
    if s["reranker"] == "api" and body.schluessel:
        settings["schluessel"] = {**settings["schluessel"], s["reranker_api"]["anbieter"]: body.schluessel}
    if s["reranker"] not in ("lokal", "api"):
        return {"ok": False, "meldung": "Testen gibt es für lokale Cross-Encoder und Rerank-APIs."}
    if s["reranker"] == "lokal" and not modelle_lokal.bereit("reranker", s["reranker_modell"], s.get("reranker_onnx")):
        return {"ok": False, "meldung": "Das Modell ist noch nicht heruntergeladen – erst „Jetzt herunterladen“."}
    try:
        return reranker.test(settings)
    except Exception as exc:
        return {"ok": False, "meldung": f"{type(exc).__name__}: {exc}"[:400]}


class BewertenIn(BaseModel):
    anzahl: int = 30


@router.post("/bewerten")
def bewerten(body: BewertenIn) -> StreamingResponse:
    """Bewertet die gespeicherten Einstellungen (nicht das ungespeicherte Formular)."""
    if not _bewertung_laeuft.acquire(blocking=False):
        raise HTTPException(409, "Es läuft schon eine Bewertung.")

    def work(emit):
        try:
            return bewertung.bewerten(anzahl=body.anzahl, log=lambda text: emit({"schritt": "log", "text": text}))
        finally:
            _bewertung_laeuft.release()

    return _stream(work)
