"""Modelle, die in der App selbst laufen (fastembed/ONNX, ohne Ollama und ohne PyTorch): Embeddings und Cross-Encoder.

Jedes Modell wird einmalig nach data/modelle/ heruntergeladen. Zur Auswahl stehen alle Modelle, die fastembed kennt,
bei Cross-Encodern zusätzlich eigene Hugging-Face-Modelle mit ONNX-Datei (z. B. "cross-encoder/ms-marco-MiniLM-L2-v2").
"""

import re
import threading

from config import MODELS_PATH

STANDARD_ONNX = "onnx/model.onnx"
MEHRSPRACHIG = re.compile(r"multi-?lingual|german|deutsch|~\d+ languages|bge-reranker-v2-m3|bge-m3", re.I)

_geladen: dict[tuple[str, str], object] = {}
_sperre = threading.Lock()


def _klasse(art: str):
    if art == "reranker":
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        return TextCrossEncoder
    from fastembed import TextEmbedding

    return TextEmbedding


def _spezifikationen(art: str) -> list[dict]:
    return _klasse(art).list_supported_models()


def _bereit(hf_repo: str | None, datei: str) -> bool:
    if not hf_repo:
        return False
    ordner = MODELS_PATH / f"models--{hf_repo.replace('/', '--')}"
    return any(ordner.glob(f"snapshots/*/{datei}"))


def bekannt(art: str, modell: str) -> bool:
    return any(m["model"].lower() == modell.lower() for m in _spezifikationen(art))


def name(modell: str, datei: str = STANDARD_ONNX) -> str:
    """Interner Name eines eigenen Modells – mit Dateiname, damit zwei ONNX-Dateien eines Repos nebeneinander gehen."""
    return modell if not datei or datei == STANDARD_ONNX else f"{modell} ({datei})"


def liste(art: str) -> list[dict]:
    """Alle bekannten Modelle: id, Größe, Beschreibung, mehrsprachig, Dimensionen, schon heruntergeladen?"""
    out = []
    for m in _spezifikationen(art):
        beschreibung = m.get("description") or ""
        out.append({
            "id": m["model"],
            "groesse_gb": m.get("size_in_GB"),
            "beschreibung": beschreibung,
            "mehrsprachig": bool(MEHRSPRACHIG.search(f"{m['model']} {beschreibung}")),
            "dim": m.get("dim"),
            "bereit": _bereit((m.get("sources") or {}).get("hf"), m.get("model_file") or STANDARD_ONNX),
        })
    return out


def bereit(art: str, modell: str, datei: str = STANDARD_ONNX) -> bool:
    """Liegt das Modell schon auf der Platte? (ohne es zu laden)"""
    for m in _spezifikationen(art):
        if m["model"].lower() in (modell.lower(), name(modell, datei).lower()):
            return _bereit((m.get("sources") or {}).get("hf"), m.get("model_file") or STANDARD_ONNX)
    return art == "reranker" and _bereit(modell, datei or STANDARD_ONNX)  # eigenes, noch nicht registriertes Modell


def _registrieren(modell: str, datei: str) -> str:
    """Eigenes Hugging-Face-Modell als Cross-Encoder anmelden (nur einmal pro Prozess). Gibt den Namen zurück."""
    if bekannt("reranker", modell):
        return modell
    eigener = name(modell, datei)
    if not bekannt("reranker", eigener):
        from fastembed.common.model_description import ModelSource
        from fastembed.rerank.cross_encoder import TextCrossEncoder

        TextCrossEncoder.add_custom_model(model=eigener, sources=ModelSource(hf=modell), model_file=datei or STANDARD_ONNX,
                                          description="Eigenes Modell (Hugging Face)")
    return eigener


def laden(art: str, modell: str, datei: str = STANDARD_ONNX):
    """Modell laden (beim ersten Mal herunterladen). art = "embedding" oder "reranker"."""
    if not modell:
        raise ValueError("Kein Modell angegeben.")
    key = (art, name(modell, datei))
    with _sperre:
        if key not in _geladen:
            if art == "reranker":
                modell = _registrieren(modell, datei)
            elif not bekannt("embedding", modell):
                raise ValueError(f"„{modell}“ kennt fastembed nicht. „Modelle laden“ zeigt alle verfügbaren.")
            MODELS_PATH.mkdir(parents=True, exist_ok=True)
            _geladen[key] = _klasse(art)(model_name=modell, cache_dir=str(MODELS_PATH))
    return _geladen[key]
