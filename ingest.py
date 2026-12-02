"""Liest docs/boss.md ein und speichert jeden Eintrag samt Frage-Varianten in ChromaDB."""

import hashlib
import json
import re
from pathlib import Path

import chromadb
import ollama

from boss_core import llm_list
from config import COLLECTION, DB_PATH, DOC_PATH, EMBED_MODEL, VARIANTS_PATH

N_VARIANTS = 5


def load_chunks(path: Path) -> list[dict]:
    """Ein Chunk = eine '## Frage' mit der Antwort darunter."""
    text = path.read_text(encoding="utf-8")
    chunks = []
    for block in re.split(r"^## ", text, flags=re.MULTILINE)[1:]:
        question, _, answer = block.partition("\n")
        question, answer = question.strip(), answer.strip()
        if question and answer:
            chunks.append({"question": question, "answer": answer})
    return chunks


def entry_key(chunk: dict) -> str:
    """Ändert sich, sobald Frage oder Antwort geändert werden – dann werden die Varianten neu erzeugt."""
    return hashlib.sha1(f"{chunk['question']}\n{chunk['answer']}".encode()).hexdigest()[:12]


def generate_variants(chunk: dict) -> list[str]:
    return llm_list(
        "Ein Mitarbeiter sucht den folgenden Eintrag aus der Wissensbasis seines Chefs. "
        f"Schreibe {N_VARIANTS} kurze, unterschiedliche Fragen, wie Mitarbeiter sie umgangssprachlich stellen "
        "würden, mit anderen Wörtern als im Original, in der Du-Form an den Chef.\n\n"
        f"Frage: {chunk['question']}\nAntwort: {chunk['answer']}",
        "fragen",
    )[:N_VARIANTS]


def load_variants() -> dict:
    if not VARIANTS_PATH.exists():
        return {}
    return json.loads(VARIANTS_PATH.read_text(encoding="utf-8"))


def main() -> None:
    chunks = load_chunks(DOC_PATH)

    cache = load_variants()
    variants = {}
    for c in chunks:
        key = entry_key(c)
        if key not in cache:
            print(f"Erzeuge Varianten: {c['question']}")
            cache[key] = {"frage": c["question"], "varianten": generate_variants(c)}
        variants[key] = cache[key]
    # Nur aktuelle Einträge behalten – Varianten gelöschter oder geänderter Einträge fliegen raus.
    VARIANTS_PATH.write_text(json.dumps(variants, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")

    # Pro Eintrag ein Vektor für den Originaltext und einer pro Variante. Alle verweisen auf denselben
    # Eintragstext, damit das LLM immer die echte Antwort bekommt.
    ids, embed_texts, documents, metadatas = [], [], [], []
    for i, c in enumerate(chunks):
        entry = f"{c['question']}\n{c['answer']}"
        for j, text in enumerate([entry, *variants[entry_key(c)]["varianten"]]):
            ids.append(f"q{i:03d}-{j}")
            embed_texts.append(text)
            documents.append(entry)
            metadatas.append({"question": c["question"]})
    embeddings = ollama.embed(model=EMBED_MODEL, input=embed_texts)["embeddings"]

    client = chromadb.PersistentClient(path=str(DB_PATH))
    # Bei jedem Lauf neu aufbauen, damit gelöschte/geänderte Einträge nicht liegen bleiben.
    if COLLECTION in [c.name for c in client.list_collections()]:
        client.delete_collection(COLLECTION)
    collection = client.create_collection(COLLECTION, metadata={"hnsw:space": "cosine"})
    collection.add(ids=ids, documents=documents, embeddings=embeddings, metadatas=metadatas)
    print(f"{len(chunks)} Einträge ({len(ids)} Vektoren inkl. Varianten) aus {DOC_PATH.name} gespeichert.")


if __name__ == "__main__":
    main()
