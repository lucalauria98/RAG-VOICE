"""Wissen einlesen: die Wissensbasis (docs/boss.md) plus beliebige Ordner, Dateien und Uploads → ChromaDB.

Zwei Arten von Quellen:
- "faq": Fragen & Antworten (Markdown mit "## Frage" + Antwort, oder CSV Frage;Antwort). Pro Eintrag erzeugt
  das LLM Frage-Varianten; jede wird ein eigener Vektor, der auf denselben Eintrag zeigt.
- "ordner": Dokumente (PDF, DOCX, MD, TXT, HTML, CSV), in Abschnitte zerlegt.

Inkrementell: Jede Einheit (FAQ-Eintrag oder Abschnitt) hat eine ID aus ihrem Inhalt. Was sich nicht geändert
hat, behält seine Vektoren; nur Neues wird eingebettet, Verschwundenes gelöscht. Unveränderte Dateien
(gleiche Größe und Änderungszeit) werden gar nicht erst neu gelesen.
"""

import hashlib
import json
import re
import shutil
import uuid
from collections.abc import Callable
from datetime import datetime
from pathlib import Path

import anbieter
import einstellungen
from boss_core import llm_list
from config import COLLECTION, DOC_PATH, INDEX_PATH, SOURCES_PATH, UPLOADS_PATH, VARIANTS_PATH
from dokumente import ENDUNGEN, chunk, load_faq
from suche import client, index_info

MAIN_SOURCE = {"id": "boss", "typ": "faq", "pfad": str(DOC_PATH), "name": "Wissensbasis (boss.md)", "fest": True}
ADD_BATCH = 1000

Log = Callable[[str], None]


# ---------- Haupt-Wissensbasis (im UI bearbeitbar) ----------


def load_chunks(path: Path = DOC_PATH) -> list[dict]:
    """Ein Eintrag = eine '## Frage' mit der Antwort darunter."""
    return load_faq(path)


def save_chunks(chunks: list[dict], path: Path = DOC_PATH) -> None:
    """Einträge zurückschreiben; der Kopf der Datei (Titel, Kommentar) bleibt erhalten."""
    header = re.split(r"^## ", path.read_text(encoding="utf-8"), flags=re.MULTILINE)[0].rstrip("\n")
    body = "\n\n".join(f"## {c['question']}\n{c['answer']}" for c in chunks)
    path.write_text(f"{header}\n\n{body}\n", encoding="utf-8")


def entry_key(chunk: dict) -> str:
    """Ändert sich, sobald Frage oder Antwort geändert werden – dann werden die Varianten neu erzeugt."""
    return hashlib.sha1(f"{chunk['question']}\n{chunk['answer']}".encode()).hexdigest()[:12]


def generate_variants(chunk: dict, n: int) -> list[str]:
    return llm_list(
        "Ein Mitarbeiter sucht den folgenden Eintrag aus der Wissensbasis seines Chefs. "
        f"Schreibe {n} kurze, unterschiedliche Fragen, wie Mitarbeiter sie umgangssprachlich stellen "
        "würden, mit anderen Wörtern als im Original, in der Du-Form an den Chef.\n\n"
        f"Frage: {chunk['question']}\nAntwort: {chunk['answer']}\n\n"
        'Antworte als JSON: {"fragen": ["...", "..."]}',
        "fragen",
    )[:n]


def load_variants() -> dict:
    if not VARIANTS_PATH.exists():
        return {}
    return json.loads(VARIANTS_PATH.read_text(encoding="utf-8"))


# ---------- Quellen ----------


def load_sources() -> list[dict]:
    extra = json.loads(SOURCES_PATH.read_text(encoding="utf-8")) if SOURCES_PATH.exists() else []
    return [MAIN_SOURCE, *extra]


def _save_extra(sources: list[dict]) -> None:
    SOURCES_PATH.parent.mkdir(exist_ok=True)
    extra = [s for s in sources if not s.get("fest")]
    SOURCES_PATH.write_text(json.dumps(extra, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def add_source(kind: str, path: str, name: str = "") -> dict:
    target = Path(path).expanduser().resolve()
    if not target.exists():
        raise ValueError(f"„{path}“ gibt es nicht.")
    if kind == "faq" and (target.is_dir() or target.suffix.lower() not in {".md", ".markdown", ".csv"}):
        raise ValueError("Für Fragen & Antworten bitte eine .md-Datei (## Frage + Antwort) oder .csv (Frage;Antwort) wählen.")
    if kind == "ordner" and target.is_file() and target.suffix.lower() not in ENDUNGEN:
        raise ValueError(f"Dateityp {target.suffix} wird nicht unterstützt ({', '.join(sorted(ENDUNGEN))}).")
    sources = load_sources()
    if any(Path(s["pfad"]) == target and s["typ"] == kind for s in sources):
        raise ValueError(f"„{target}“ ist schon als Quelle eingetragen.")
    source = {
        "id": uuid.uuid4().hex[:8],
        "typ": kind,
        "pfad": str(target),
        "name": name.strip() or target.name,
        "hinzugefuegt": datetime.now().isoformat(timespec="seconds"),
    }
    _save_extra([*sources, source])
    return source


def new_upload_folder(name: str) -> dict:
    """Leerer Ordner unter data/uploads/, als Quelle eingetragen – die Dateien kommen danach einzeln."""
    folder_id = uuid.uuid4().hex[:8]
    folder = UPLOADS_PATH / folder_id
    folder.mkdir(parents=True)
    source = {"id": folder_id, "typ": "ordner", "pfad": str(folder.resolve()), "name": name.strip() or "Upload",
              "hinzugefuegt": datetime.now().isoformat(timespec="seconds"), "upload": True}
    _save_extra([*load_sources(), source])
    return source


def save_upload(source_id: str, relative: str, data: bytes) -> None:
    source = next((s for s in load_sources() if s["id"] == source_id and s.get("upload")), None)
    if source is None:
        raise ValueError("Unbekannter Upload-Ordner.")
    root = Path(source["pfad"])
    target = (root / relative).resolve()
    if root not in target.parents:  # kein "../" aus dem Upload-Ordner heraus
        raise ValueError("Ungültiger Dateipfad.")
    if target.suffix.lower() not in ENDUNGEN:
        return  # z. B. Bilder oder .DS_Store aus einem hochgeladenen Ordner: still überspringen
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(data)


def remove_source(source_id: str) -> None:
    sources = load_sources()
    source = next((s for s in sources if s["id"] == source_id), None)
    if source is None or source.get("fest"):
        raise ValueError("Diese Quelle kann nicht entfernt werden.")
    if source.get("upload"):
        shutil.rmtree(source["pfad"], ignore_errors=True)  # nur von uns angelegte Kopien löschen
    _save_extra([s for s in sources if s["id"] != source_id])


def source_files(source: dict) -> list[tuple[Path, str]]:
    """(Datei, Anzeigename) aller lesbaren Dateien einer Quelle; versteckte Dateien und Ordner bleiben außen vor."""
    root = Path(source["pfad"])
    if root.is_file():
        return [(root, root.name)]
    if not root.is_dir():
        return []
    files = []
    for f in sorted(root.rglob("*")):
        rel = f.relative_to(root)
        if f.is_file() and f.suffix.lower() in ENDUNGEN and not any(p.startswith((".", "~$")) for p in rel.parts):
            files.append((f, str(rel)))
    return files


# ---------- Einheiten sammeln ----------


def _file_stamp(path: Path) -> list:
    stat = path.stat()
    return [stat.st_size, int(stat.st_mtime)]


def collect(settings: dict, log: Log, cache: dict) -> tuple[dict, dict, dict, int]:
    """Alle Einheiten aller Quellen. Gibt (Einheiten, neuer Datei-Cache, Statistik je Quelle, neue Varianten)."""
    doc = settings["dokumente"]
    chunking = [doc["chunk_groesse"], doc["ueberlappung"]]
    n_variants = settings["suche"]["varianten"]
    variants_cache, variants_used, generated = load_variants(), {}, 0
    units: dict[str, dict] = {}
    new_cache: dict[str, dict] = {}
    stats: dict[str, dict] = {}

    for source in load_sources():
        stat = stats[source["id"]] = {"dateien": 0, "einheiten": 0, "fehler": []}
        if not Path(source["pfad"]).exists():
            stat["fehler"].append({"datei": source["pfad"], "meldung": "Pfad nicht gefunden"})
            continue
        for path, rel in source_files(source):
            stat["dateien"] += 1
            if source["typ"] == "faq":
                for entry in load_faq(path):
                    key = entry_key(entry)
                    if key not in variants_cache:
                        log(f"Erzeuge Varianten: {entry['question']}")
                        variants_cache[key] = {"frage": entry["question"], "varianten": generate_variants(entry, n_variants)}
                        generated += 1
                    variants_used[key] = variants_cache[key]
                    text = f"{entry['question']}\n{entry['answer']}"
                    uid = f"faq:{source['id']}:{key}"
                    units[uid] = {
                        "unit": uid, "art": "faq", "titel": entry["question"], "text": text,
                        "quelle": source["id"], "pfad": rel, "seite": 0,
                        "vektoren": [("original", text)] + [("variante", v) for v in variants_cache[key]["varianten"]],
                    }
                    stat["einheiten"] += 1
                continue

            cache_key = f"{source['id']}|{rel}"
            stamp = _file_stamp(path)
            cached = cache.get(cache_key)
            if cached and cached["stempel"] == stamp and cached["chunking"] == chunking:
                entry = cached
            else:
                log(f"Lese {source['name']}/{rel}")
                try:
                    pieces = chunk(path, rel, *chunking)
                    entry = {"stempel": stamp, "chunking": chunking, "abschnitte": pieces, "fehler": None}
                    if not pieces:
                        entry["fehler"] = "Kein Text gefunden (z. B. ein eingescanntes PDF ohne Texterkennung)"
                except Exception as exc:  # eine kaputte Datei soll nicht das ganze Einlesen abbrechen
                    entry = {"stempel": stamp, "chunking": chunking, "abschnitte": [], "fehler": f"{type(exc).__name__}: {exc}"}
            new_cache[cache_key] = entry
            if entry["fehler"]:
                stat["fehler"].append({"datei": rel, "meldung": entry["fehler"]})
            for piece in entry["abschnitte"]:
                uid = "dok:" + hashlib.sha1(f"{source['id']}|{rel}|{piece['text']}".encode()).hexdigest()[:20]
                embed_text = f"{piece['titel']}\n{piece['text']}"
                units[uid] = {
                    "unit": uid, "art": "dok", "titel": piece["titel"], "text": piece["text"],
                    "quelle": source["id"], "pfad": rel, "seite": piece["seite"],
                    "vektoren": [("abschnitt", embed_text)],
                }
                stat["einheiten"] += 1

    # Nur aktuelle Einträge behalten – Varianten gelöschter oder geänderter Einträge fliegen raus.
    VARIANTS_PATH.write_text(json.dumps(variants_used, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return units, new_cache, stats, generated


# ---------- Einlesen ----------


def main(log: Log = print) -> dict:
    settings = einstellungen.load()
    embedder = anbieter.embedder(settings)
    info = index_info()
    rebuild = info.get("embedding") != embedder.id

    units, cache, stats, generated = collect(settings, log, {} if rebuild else info.get("dateien", {}))

    names = [c.name for c in client.list_collections()]
    if "boss" in names:  # Collection der Version vor dem Umbau
        client.delete_collection("boss")
    if rebuild and COLLECTION in names:
        log(f"Embedding-Modell ist jetzt {embedder.label} – alles wird neu eingebettet.")
        client.delete_collection(COLLECTION)
    collection = client.get_or_create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})

    existing = {m["unit"] for m in collection.get(include=["metadatas"])["metadatas"]}
    removed = existing - set(units)
    added = [u for uid, u in units.items() if uid not in existing]
    removed_list = list(removed)
    for start in range(0, len(removed_list), 500):
        collection.delete(where={"unit": {"$in": removed_list[start : start + 500]}})

    rows = [(u, j, kind, text) for u in added for j, (kind, text) in enumerate(u["vektoren"])]
    if rows:
        log(f"Berechne {len(rows)} Embeddings mit {embedder.label} …")
    # Varianten sind Fragen und werden wie Suchanfragen eingebettet (Frage-Präfix), alles andere als Dokument.
    # Ohne Präfixe und Parameter ist das dasselbe wie früher.
    vectors: list[list[float] | None] = [None] * len(rows)
    step, done = 64, 0
    for art in ("dokument", "frage"):
        idx = [i for i, r in enumerate(rows) if ("frage" if r[2] == "variante" else "dokument") == art]
        for start in range(0, len(idx), step):
            part = idx[start : start + step]
            for i, vector in zip(part, embedder.embed([rows[i][3] for i in part], art=art)):
                vectors[i] = vector
            done += len(part)
            if len(rows) > step:
                log(f"  {done}/{len(rows)}")
    for start in range(0, len(rows), ADD_BATCH):
        batch = rows[start : start + ADD_BATCH]
        collection.add(
            ids=[f"{u['unit']}#{j}" for u, j, _, _ in batch],
            embeddings=vectors[start : start + ADD_BATCH],
            documents=[u["text"] for u, _, _, _ in batch],
            metadatas=[
                {"unit": u["unit"], "art": u["art"], "titel": u["titel"], "quelle": u["quelle"], "pfad": u["pfad"],
                 "seite": u["seite"], "vektor": kind, "via": text}
                for u, _, kind, text in batch
            ],
        )

    faq = sum(1 for u in units.values() if u["art"] == "faq")
    result = {
        "eintraege": faq,
        "abschnitte": len(units) - faq,
        "vektoren": collection.count(),
        "neu": len(added),
        "entfernt": len(removed),
        "neue_varianten": generated,
    }
    INDEX_PATH.write_text(json.dumps({
        "embedding": embedder.id,
        "stand": datetime.now().isoformat(timespec="seconds"),
        "chunking": [settings["dokumente"]["chunk_groesse"], settings["dokumente"]["ueberlappung"]],
        "faq": sorted(uid for uid, u in units.items() if u["art"] == "faq"),
        "quellen": stats,
        "ergebnis": result,
        "dateien": cache,
    }, ensure_ascii=False) + "\n", encoding="utf-8")
    log(
        f"{faq} Einträge und {result['abschnitte']} Abschnitte ({result['vektoren']} Vektoren) gespeichert – "
        f"{len(added)} neu, {len(removed)} entfernt."
    )
    return result


def pending() -> dict:
    """Was seit dem letzten Einlesen geändert wurde (ohne etwas einzulesen)."""
    settings = einstellungen.load()
    info = index_info()
    if not info:
        return {"aktuell": False, "grund": "Noch nie eingelesen"}
    if info.get("embedding") != anbieter.embedder(settings).id:
        return {"aktuell": False, "grund": "Embedding-Modell geändert"}
    chunking = [settings["dokumente"]["chunk_groesse"], settings["dokumente"]["ueberlappung"]]
    if info.get("chunking") and info["chunking"] != chunking:
        return {"aktuell": False, "grund": "Abschnittsgröße geändert"}
    faq, files = set(), set()
    for source in load_sources():
        for path, rel in source_files(source):
            if source["typ"] == "faq":
                faq |= {f"faq:{source['id']}:{entry_key(e)}" for e in load_faq(path)}
            else:
                key = f"{source['id']}|{rel}"
                cached = info.get("dateien", {}).get(key)
                if not cached or cached["stempel"] != _file_stamp(path):
                    return {"aktuell": False, "grund": f"Geändert: {rel}"}
                files.add(key)
    if faq != set(info.get("faq", [])):
        return {"aktuell": False, "grund": "Fragen & Antworten geändert"}
    if files != set(info.get("dateien", {})):
        return {"aktuell": False, "grund": "Dateien entfernt"}
    return {"aktuell": True}


if __name__ == "__main__":
    main()
