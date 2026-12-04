"""Bausteine von "Frag den Boss": Prompts für Folgefragen, Umformulierungen und Antworten mit Quellenangaben
sowie die Liste der offenen Fragen. In welcher Reihenfolge sie laufen, steht in graph.py (LangGraph).
"""

import json
import re
import uuid
from collections.abc import Iterator
from datetime import datetime

import anbieter
import einstellungen
from config import OPEN_QUESTIONS_PATH

YES = {"ja", "j", "jo", "jap", "jep", "genau", "richtig", "yes", "y"}
NO = {"nein", "n", "nee", "ne", "no"}

NOT_FOUND = "Dazu habe ich nichts hinterlegt."
NOTED = f"{NOT_FOUND} Ich habe deine Frage notiert und ergänze die Antwort. Wenn es eilt, frag mich persönlich."

RULES = f"""Regeln:
- Nutze ausschließlich die nummerierten Quellen, die dir mitgegeben werden. Erfinde nichts dazu.
- Gib hinter jeder Aussage die Nummer der Quelle in eckigen Klammern an, z. B. [1].
- Wenn keine der Quellen die Frage beantwortet, antworte genau: "{NOT_FOUND}\""""


def llm_list(prompt: str, key: str) -> list[str]:
    """LLM-Aufruf, der per JSON-Schema garantiert eine Liste von Texten liefert."""
    schema = {"type": "object", "properties": {key: {"type": "array", "items": {"type": "string"}}}, "required": [key]}
    return [s.strip() for s in anbieter.llm().json(prompt, schema)[key] if isinstance(s, str) and s.strip()]


def llm_text(prompt: str, key: str) -> str:
    """LLM-Aufruf, der per JSON-Schema garantiert genau einen Text liefert."""
    schema = {"type": "object", "properties": {key: {"type": "string"}}, "required": [key]}
    return str(anbieter.llm().json(prompt, schema)[key]).strip()


def condense(message: str, history: list[list[str]]) -> str:
    """Folgefrage wie "Und wie läuft das ab?" mit Hilfe des Verlaufs zu einer eigenständigen Frage machen."""
    transcript = "\n".join(f"Mitarbeiter: {q}\nBoss: {a}" for q, a in history)
    return llm_text(
        f"Bisheriges Gespräch:\n{transcript}\n\nNeue Nachricht des Mitarbeiters: {message}\n\n"
        "Wenn sich die neue Nachricht auf das Gespräch bezieht (z. B. mit \"das\", \"und wenn …\", \"dafür\"), "
        "formuliere sie als kurze, eigenständige Frage, die ohne das Gespräch verständlich ist. Übernimm dabei "
        "nur das Thema, keine Details aus den bisherigen Antworten. Wenn sie schon eigenständig ist oder ein neues "
        "Thema anspricht, gib sie unverändert zurück. Beantworte die Frage nicht. "
        "Antworte als JSON: {\"frage\": \"...\"}",
        "frage",
    )


def rewrite(question: str) -> list[str]:
    return llm_list(
        "Formuliere die Frage eines Mitarbeiters an seinen Chef auf 3 verschiedene Arten um: jeweils ein kurzer "
        "Satz, Du-Form, umgangssprachlich, mit anderen Wörtern. Erfinde nichts dazu.\n\n"
        f"Frage: {question}\n\nAntworte als JSON: {{\"varianten\": [\"...\", \"...\", \"...\"]}}",
        "varianten",
    )[:3]


def sources_block(hits: list[dict]) -> str:
    return "\n\n".join(f"[{i}] {h['titel']}\n{h['text']}" for i, h in enumerate(hits, 1))


def answer_stream(question: str, hits: list[dict]) -> Iterator[str]:
    """Antwort Stück für Stück, nur aus den Quellen, mit [n]-Verweisen."""
    settings = einstellungen.load()
    messages = [
        {"role": "system", "content": f"{settings['persona'].strip()}\n\n{RULES}"},
        {"role": "user", "content": f"Quellen:\n\n{sources_block(hits)}\n\nFrage: {question}"},
    ]
    yield from anbieter.llm(settings).stream(messages)


def clean_answer(reply: str) -> str:
    return anbieter.THINK.sub("", reply).strip()


def cited(reply: str, hits: list[dict]) -> list[dict]:
    """Die Quellen, auf die sich die Antwort beruft ([1], [2] …). Ohne Verweise: alle mitgegebenen."""
    numbers = sorted({int(n) for n in re.findall(r"\[(\d+)\]", reply) if 1 <= int(n) <= len(hits)})
    chosen = [(n, hits[n - 1]) for n in numbers] or list(enumerate(hits, 1))
    return [
        {"nr": n, "titel": h["titel"], "art": h["art"], "text": h["text"], "pfad": h.get("pfad", ""), "seite": h.get("seite", 0)}
        for n, h in chosen
    ]


# ---------- Offene Fragen ----------


def note_open_question(question: str, hits: list[dict]) -> None:
    """Unbeantwortete Frage für den Chef merken – ohne Angaben dazu, wer gefragt hat."""
    entry = {
        "id": uuid.uuid4().hex[:8],
        "zeit": datetime.now().isoformat(timespec="seconds"),
        "frage": question,
        "naechster_eintrag": hits[0]["titel"] if hits else "",
        "relevanz": round(hits[0]["relevanz"], 3) if hits else 0,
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
