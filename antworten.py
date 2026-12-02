"""Für den Chef: offene Fragen durchgehen, beantworten und in die Wissensbasis übernehmen."""

import json

import ollama

from boss_core import DIRECT_MAX, load_open_questions, save_open_questions, search
from config import DOC_PATH, EMBED_MODEL, LLM_MODEL
from ingest import main as ingest

# Offene Fragen mit kleinerem Abstand gelten als dieselbe Frage. Bewusst streng: "Gehalt" und
# "Gehaltserhöhung" liegen bei 0.25 – lieber zweimal fragen als zwei Fragen mit einer Antwort abspeisen.
GROUP_MAX = 0.20


def cos_dist(a: list[float], b: list[float]) -> float:
    dot = sum(x * y for x, y in zip(a, b))
    return 1 - dot / (sum(x * x for x in a) ** 0.5 * sum(y * y for y in b) ** 0.5)


def group(entries: list[dict]) -> list[list[dict]]:
    """Ähnliche Fragen zusammenfassen, damit der Chef jede nur einmal beantwortet."""
    vectors = ollama.embed(model=EMBED_MODEL, input=[e["frage"] for e in entries])["embeddings"]
    groups: list[tuple[list[float], list[dict]]] = []  # (Vektor der ersten Frage, alle Einträge)
    for entry, vector in zip(entries, vectors):
        for first, members in groups:
            if cos_dist(first, vector) <= GROUP_MAX:
                members.append(entry)
                break
        else:
            groups.append((vector, [entry]))
    return [members for _, members in groups]


def suggest_question(questions: list[str]) -> str:
    """Allgemeine Formulierung für die Wissensbasis, ohne Namen und Details aus den Originalfragen."""
    listed = "\n".join(f"- {q}" for q in questions)
    response = ollama.chat(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": (
            f"Mitarbeiter haben ihrem Chef diese Frage(n) gestellt:\n{listed}\n\n"
            "Formuliere daraus genau eine kurze, allgemeine Frage für die Wissensbasis, aus Sicht des "
            "Mitarbeiters und in der Ich-/Du-Form, so wie diese Beispiele: \"Darf ich im Homeoffice arbeiten?\", "
            "\"Wann soll ich dich direkt anrufen?\". Niemals siezen. Keine Namen, Kunden oder persönlichen "
            "Details. Antworte als JSON: {\"frage\": \"...\"}"
        )}],
        format={"type": "object", "properties": {"frage": {"type": "string"}}, "required": ["frage"]},
        options={"temperature": 0},
    )
    return json.loads(response["message"]["content"])["frage"].strip()


def append_entry(question: str, answer: str) -> None:
    text = DOC_PATH.read_text(encoding="utf-8").rstrip("\n")
    DOC_PATH.write_text(f"{text}\n\n## {question}\n{answer}\n", encoding="utf-8")


def resolve(members: list[dict]) -> None:
    """Fragen aus der offenen Liste entfernen. Neu laden, damit währenddessen notierte Fragen bleiben."""
    ids = {e["id"] for e in members}
    save_open_questions([e for e in load_open_questions() if e["id"] not in ids])


def main() -> None:
    entries = load_open_questions()
    if not entries:
        print("Keine offenen Fragen.")
        return

    groups = group(entries)
    print(f"{len(entries)} offene Frage(n) zu {len(groups)} Thema/Themen.\n")

    for i, members in enumerate(groups, 1):
        print(f"[{i}/{len(groups)}] {len(members)}× gefragt:")
        for e in members:
            print(f"   – {e['frage']}  ({e['zeit'][:10]})")

        # Aktuell prüfen – eine Antwort von gerade eben deckt diese Frage vielleicht schon ab.
        nearest = search([e["frage"] for e in members])[0]
        covered = nearest["distance"] <= DIRECT_MAX
        if covered:
            print(f"   Wird vermutlich schon beantwortet durch: {nearest['question']} (Abstand {nearest['distance']:.3f})")
            options = "[e]rledigt, [a]ntworten, [v]erwerfen, [s]päter, [q] beenden: "
        else:
            print(f"   Nächster vorhandener Eintrag: {nearest['question']} (Abstand {nearest['distance']:.3f})")
            options = "[a]ntworten, [v]erwerfen, [s]päter, [q] beenden: "

        choice = input(options).strip().lower()
        if choice == "q":
            break
        if choice == "e" and covered:
            resolve(members)
            print("Als erledigt markiert.\n")
            continue
        if choice == "v":
            resolve(members)
            print("Verworfen.\n")
            continue
        if choice != "a":
            print("Für später behalten.\n")
            continue

        answer = input("Deine Antwort: ").strip()
        if not answer:
            print("Keine Antwort – für später behalten.\n")
            continue
        question = suggest_question([e["frage"] for e in members])
        edited = input(f"Frage für die Wissensbasis: {question}\n(Enter = übernehmen, sonst neu formulieren): ").strip()
        append_entry(edited or question, answer)
        resolve(members)
        # Sofort einlesen, damit die nächsten offenen Fragen gegen den neuen Eintrag geprüft werden.
        ingest()
        print("Gespeichert.\n")


if __name__ == "__main__":
    main()
