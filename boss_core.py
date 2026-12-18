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
- Übertrage nichts auf andere Fälle: Fragt der Mitarbeiter nach einem bestimmten Tag, einer Gruppe oder \
Situation und eine Quelle regelt nur einen anderen Fall (z. B. Frage zu Freitag, Quelle zu Montag; Frage zu \
allen, Quelle nur zu Azubis), dann beantwortet diese Quelle die Frage nicht. Nenne dann nichts aus ihr.
- Eine Antwort aus der Wissensbasis gilt nur für die Frage, die darüber steht. Enthält diese Frage oder die \
Quelle eine Einschränkung (z. B. Wochentag, Uhrzeit, Personengruppe, Voraussetzung), nenne sie in deiner \
Antwort immer mit.
- Gib hinter jeder Aussage die Nummer der Quelle in eckigen Klammern an, z. B. [1].
- Wenn keine der Quellen die Frage beantwortet, antworte nur mit genau diesem Satz: "{NOT_FOUND}\""""

# Steht direkt hinter der Frage: Kleine Modelle (gemma3:12b) halten sich an das Ende des Prompts am stärksten.
# Ohne diesen Satz machen sie aus einer Sonntag-Quelle eine Samstag-Antwort oder aus einer Dienstag-Regel eine
# Regel für jeden Tag. Beide Richtungen müssen in einem Satz stehen, getrennte Regeln hält das Modell nicht zugleich ein.
# Bekannte Grenze: Das Beispiel „Quelle Montag, Frage Freitag“ wendet gemma3:12b wörtlich an und lehnt Freitag-Fragen
# auch bei „Montag bis Samstag“ ab. Ohne Wochentag-Beispiel überträgt es dafür Regeln auf falsche Tage (getestet
# 2026-12-06, sechs Varianten). „Nichts hinterlegt“ ist die sicherere Fehlerart, deshalb bleibt diese Fassung.
CHECK = f"""Wichtig: Jede Quelle gilt nur für ihren Fall (Tag, Personengruppe, Situation – steht oft in ihrer \
Frage). Übertrage sie weder auf einen anderen Fall (Quelle Montag, Frage Freitag → zählt nicht) noch auf alle Fälle \
(Quelle Montag, Frage allgemein → antworte „Montags …“). Passt keine Quelle, antworte: "{NOT_FOUND}\""""


def llm_list(prompt: str, key: str) -> list[str]:
    """LLM-Aufruf, der per JSON-Schema garantiert eine Liste von Texten liefert."""
    schema = {"type": "object", "properties": {key: {"type": "array", "items": {"type": "string"}}}, "required": [key]}
    return [s.strip() for s in anbieter.llm(rolle="hilfe").json(prompt, schema)[key] if isinstance(s, str) and s.strip()]


def llm_text(prompt: str, key: str) -> str:
    """LLM-Aufruf, der per JSON-Schema garantiert genau einen Text liefert."""
    schema = {"type": "object", "properties": {key: {"type": "string"}}, "required": [key]}
    return str(anbieter.llm(rolle="hilfe").json(prompt, schema)[key]).strip()


# Nachrichten, die so anfangen, sind sicher Folgefragen ("Und am Freitag?", "Was ist mit Azubis?"). Kleine Modelle
# halten sie sonst oft für eigenständig und lassen sie unverändert.
FOLLOW_UP = re.compile(r"^\W*(und|aber|oder|auch|dann|sowie|was ist mit|wie ist es mit|wie sieht es mit)\b", re.I)


def condense(message: str, history: list[list[str]]) -> str:
    """Folgefrage wie "Und wie läuft das ab?" mit Hilfe des Verlaufs zu einer eigenständigen Frage machen."""
    if FOLLOW_UP.match(message):
        # Sichere Folgefrage: nur mit der letzten Frage zusammenfügen. Der ganze Verlauf lenkt kleine Modelle ab.
        last = history[-1][0]
        question = llm_text(
            f"Frage: {last}\nErgänzung: {message}\n\n"
            "Die Ergänzung bezieht sich auf die Frage. Fasse beides zu einer einzigen, kurzen, eigenständigen Frage "
            "zusammen. Beispiele: \"Wann ist das Team-Meeting?\" + \"Und am Freitag?\" → \"Wann ist am Freitag das "
            "Team-Meeting?\"; \"Wie beantrage ich Urlaub?\" + \"Und als Azubi?\" → \"Wie beantrage ich als Azubi "
            "Urlaub?\". Beantworte die Frage nicht. Antworte als JSON: {\"frage\": \"...\"}",
            "frage",
        )
        return question if question and not FOLLOW_UP.match(question) else f"{last.strip()} {message.strip()}"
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


def _source(i: int, h: dict) -> str:
    """FAQ-Einträge als Frage + Antwort, damit Einschränkungen aus der Frage ("dienstags") sichtbar bleiben."""
    if h.get("art") == "faq":
        question, _, reply = h["text"].partition("\n")
        if question.strip() == h["titel"].strip() and reply.strip():
            return f"[{i}] Frage: {h['titel']}\nAntwort des Chefs: {reply.strip()}"
    return f"[{i}] {h['titel']}\n{h['text']}"


def sources_block(hits: list[dict]) -> str:
    return "\n\n".join(_source(i, h) for i, h in enumerate(hits, 1))


def answer_stream(question: str, hits: list[dict]) -> Iterator[str]:
    """Antwort Stück für Stück, nur aus den Quellen, mit [n]-Verweisen."""
    settings = einstellungen.load()
    messages = [
        {"role": "system", "content": f"{settings['persona'].strip()}\n\n{RULES}"},
        {"role": "user", "content": f"Quellen:\n\n{sources_block(hits)}\n\nFrage: {question}\n\n{CHECK}"},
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


def renumber(reply: str, sources: list[dict]) -> tuple[str, list[dict]]:
    """Zitierte Quellen fortlaufend ab 1 nummerieren – sonst steht unter der Antwort z. B. nur eine Quelle „2“."""
    mapping = {s["nr"]: i for i, s in enumerate(sources, 1)}
    text = re.sub(r"\[(\d+)\]", lambda m: f"[{mapping[int(m[1])]}]" if int(m[1]) in mapping else m[0], reply)
    return text, [{**s, "nr": mapping[s["nr"]]} for s in sources]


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
