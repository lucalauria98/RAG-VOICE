"""Kern von "Frag den Boss": Suche, Antworten, Rückfragen und offene Fragen – unabhängig von der Oberfläche."""

import json
import re
import uuid
from datetime import datetime

import chromadb
import ollama

from config import COLLECTION, DB_PATH, EMBED_MODEL, LLM_MODEL, OPEN_QUESTIONS_PATH

TOP_K = 3
CANDIDATES = 30  # so viele Vektoren pro Suchtext holen, bevor nach Eintrag zusammengefasst wird

# Kosinus-Abstand (0 = identisch). Werte aus Testfragen gegen docs/boss.md kalibriert.
DIRECT_MAX = 0.42   # darunter: direkt antworten
SUGGEST_MAX = 0.55  # bis hierhin: Rückfrage "Meinst du ...?", darüber: als offene Frage notieren
MAX_SUGGESTIONS = 2  # so viele Rückfragen nacheinander, bevor die Frage notiert wird
HISTORY_TURNS = 3  # so viele letzte Frage/Antwort-Paare helfen, Folgefragen zu verstehen

YES = {"ja", "j", "jo", "jap", "jep", "genau", "richtig", "yes", "y"}
NO = {"nein", "n", "nee", "ne", "no"}

NOT_FOUND = "Dazu habe ich nichts hinterlegt."
NOTED = f"{NOT_FOUND} Ich habe deine Frage notiert und ergänze die Antwort. Wenn es eilt, frag mich persönlich."

SYSTEM_PROMPT = f"""Du bist "Frag den Boss" und antwortest im Namen des Chefs auf Fragen von Mitarbeitern.
Nutze ausschließlich die Einträge aus der Wissensbasis, die dir mitgegeben werden. Erfinde nichts dazu.
Antworte kurz, auf Deutsch, in der Du-Form.
Wenn keiner der Einträge die Frage beantwortet, antworte genau: "{NOT_FOUND}\""""

client = chromadb.PersistentClient(path=str(DB_PATH))


def llm_list(prompt: str, key: str) -> list[str]:
    """LLM-Aufruf, der per JSON-Schema garantiert eine Liste von Texten liefert."""
    schema = {"type": "object", "properties": {key: {"type": "array", "items": {"type": "string"}}}, "required": [key]}
    response = ollama.chat(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": prompt}],
        format=schema,
        options={"temperature": 0},
    )
    return [s.strip() for s in json.loads(response["message"]["content"])[key] if s.strip()]


def llm_text(prompt: str, key: str) -> str:
    """LLM-Aufruf, der per JSON-Schema garantiert genau einen Text liefert."""
    schema = {"type": "object", "properties": {key: {"type": "string"}}, "required": [key]}
    response = ollama.chat(
        model=LLM_MODEL,
        messages=[{"role": "user", "content": prompt}],
        format=schema,
        options={"temperature": 0},
    )
    return json.loads(response["message"]["content"])[key].strip()


def condense(message: str, history: list[tuple[str, str]]) -> str:
    """Folgefrage wie "Und wie läuft das ab?" mit Hilfe des Verlaufs zu einer eigenständigen Frage machen."""
    transcript = "\n".join(f"Mitarbeiter: {q}\nBoss: {a}" for q, a in history)
    return llm_text(
        f"Bisheriges Gespräch:\n{transcript}\n\nNeue Nachricht des Mitarbeiters: {message}\n\n"
        "Formuliere die neue Nachricht als eigenständige Frage, die ohne das Gespräch verständlich ist "
        "(z. B. \"das\" durch das gemeinte Thema ersetzen). Wenn sie schon eigenständig ist oder ein neues "
        "Thema anspricht, gib sie unverändert zurück. Beantworte die Frage nicht. "
        "Antworte als JSON: {\"frage\": \"...\"}",
        "frage",
    )


def rewrite(question: str) -> list[str]:
    return llm_list(
        "Formuliere die Frage eines Mitarbeiters an seinen Chef auf 3 verschiedene Arten um: jeweils ein kurzer "
        "Satz, Du-Form, umgangssprachlich, mit anderen Wörtern. Erfinde nichts dazu.\n\n"
        f"Frage: {question}",
        "varianten",
    )[:3]


def search(queries: list[str]) -> list[dict]:
    """Die TOP_K ähnlichsten Einträge zu allen Suchtexten, sortiert nach Abstand."""
    # Bei jeder Suche neu holen: antworten.py baut die Collection beim Einspeichern neu auf.
    collection = client.get_collection(COLLECTION)
    embeddings = ollama.embed(model=EMBED_MODEL, input=queries)["embeddings"]
    result = collection.query(query_embeddings=embeddings, n_results=min(CANDIDATES, collection.count()))
    # Ein Eintrag hat mehrere Vektoren (Original + Varianten): zählt der kleinste Abstand.
    best: dict[str, dict] = {}
    for distances, metadatas, documents in zip(result["distances"], result["metadatas"], result["documents"]):
        for d, m, t in zip(distances, metadatas, documents):
            if m["question"] not in best or d < best[m["question"]]["distance"]:
                best[m["question"]] = {"distance": d, "question": m["question"], "text": t}
    return sorted(best.values(), key=lambda h: h["distance"])[:TOP_K]


def answer(question: str, hits: list[dict]) -> str:
    context = "\n\n".join(h["text"] for h in hits)
    response = ollama.chat(
        model=LLM_MODEL,
        messages=[
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": f"Wissensbasis:\n{context}\n\nFrage: {question}"},
        ],
    )
    return response["message"]["content"].strip()


def note_open_question(question: str, hits: list[dict]) -> None:
    """Unbeantwortete Frage für den Chef merken – ohne Angaben dazu, wer gefragt hat."""
    entry = {
        "id": uuid.uuid4().hex[:8],
        "zeit": datetime.now().isoformat(timespec="seconds"),
        "frage": question,
        "naechster_eintrag": hits[0]["question"],
        "abstand": round(hits[0]["distance"], 3),
    }
    OPEN_QUESTIONS_PATH.parent.mkdir(exist_ok=True)
    with OPEN_QUESTIONS_PATH.open("a", encoding="utf-8") as f:
        f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def load_open_questions() -> list[dict]:
    if not OPEN_QUESTIONS_PATH.exists():
        return []
    lines = OPEN_QUESTIONS_PATH.read_text(encoding="utf-8").splitlines()
    return [json.loads(line) for line in lines if line.strip()]


def save_open_questions(entries: list[dict]) -> None:
    OPEN_QUESTIONS_PATH.write_text(
        "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in entries), encoding="utf-8"
    )


class Session:
    """Ein Gespräch mit einem Mitarbeiter. Später im Messenger: eine Session pro Chat."""

    def __init__(self) -> None:
        self.question = ""  # aktuelle Frage, bei Folgefragen schon eigenständig umformuliert
        self.hits: list[dict] = []
        self.suggestions: list[dict] = []  # offene Rückfrage an erster Stelle, danach die nächsten Kandidaten
        self.history: list[tuple[str, str]] = []  # nur im Speicher, wird nirgends abgelegt

    def handle(self, text: str) -> str:
        text = text.strip()

        if self.suggestions:
            reply = text.lower().strip(" .!?")
            if reply in YES:
                hit = self.suggestions[0]
                self.suggestions = []
                return self._answer([hit])
            if reply in NO:
                self.suggestions = self.suggestions[1:]
                if self.suggestions:
                    return f"Oder meinst du: {self.suggestions[0]['question']} (ja/nein)"
                return self._not_found()
            first, _, rest = re.sub(r"^\W+", "", text).partition(" ")
            if first.lower().strip(",.!") in NO and rest.strip():
                # "Nein, ich meinte …": Korrektur derselben Frage – nichts notieren, Rest neu suchen.
                text = rest.strip()
            else:
                # Weder ja noch nein: Rückfrage passte offenbar nicht – notieren und als neue Frage behandeln.
                note_open_question(self.question, self.hits)
            self.suggestions = []

        self.question = condense(text, self.history) if self.history else text
        self.hits = search([self.question])
        if self.hits[0]["distance"] > DIRECT_MAX:
            # Unsicherer Treffer: Frage umformulieren und nochmal suchen (kostet einen LLM-Aufruf).
            self.hits = search([self.question, *rewrite(self.question)])
        best = self.hits[0]["distance"]
        if best <= DIRECT_MAX:
            return self._answer(self.hits)
        if best <= SUGGEST_MAX:
            self.suggestions = [h for h in self.hits if h["distance"] <= SUGGEST_MAX][:MAX_SUGGESTIONS]
            return f"Meinst du: {self.suggestions[0]['question']} (ja/nein)"
        return self._not_found()

    def _answer(self, hits: list[dict]) -> str:
        reply = answer(self.question, hits)
        if NOT_FOUND in reply:
            return self._not_found()
        self._remember(reply)
        return reply

    def _not_found(self) -> str:
        note_open_question(self.question, self.hits)
        self._remember(NOTED)
        return NOTED

    def _remember(self, reply: str) -> None:
        self.history = (self.history + [(self.question, reply)])[-HISTORY_TURNS:]
