"""Die Pipeline von "Frag den Boss" als LangGraph-Graph.

    START → eingang ─┬→ kontext → suchen → ranken → bewerten ─┬→ antworten ──→ END
                     │              ↑                          ├→ umformulieren ┘ (zurück zu suchen, einmal)
                     │              └──────────────────────────┤
                     ├→ antworten   (Rückfrage mit „ja“ bestätigt)├→ rueckfrage → END
                     ├→ rueckfrage  (nächster Vorschlag)        └→ notieren → END
                     └→ notieren    (alle Vorschläge verneint)

Jeder Gesprächsverlauf ist ein LangGraph-Thread: Der Checkpointer merkt sich Verlauf und offene Rückfragen –
nur im Arbeitsspeicher, wie bisher wird nichts davon auf die Festplatte geschrieben.

Jeder Knoten meldet, was er getan hat, über den Stream-Writer (stream_mode="custom"). Daraus baut die
Oberfläche den Ablauf; Text-Stückchen der Antwort kommen als {"schritt": "token"}.
"""

import re
import uuid
from collections.abc import Callable
from typing import Annotated, Literal, TypedDict

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.config import get_stream_writer
from langgraph.graph import END, START, StateGraph
from langgraph.types import Command

import anbieter
import einstellungen
import reranker
import suche
from boss_core import (
    NO, NOT_FOUND, NOTED, YES, answer_stream, cited, clean_answer, condense, note_open_question, renumber, rewrite,
)

HISTORY_TURNS = 3  # so viele letzte Frage/Antwort-Paare helfen, Folgefragen zu verstehen
MAX_SUGGESTIONS = 2  # so viele Rückfragen nacheinander, bevor die Frage notiert wird


def _last_turns(old: list, new: list) -> list:
    return (old + new)[-HISTORY_TURNS:]


class Zustand(TypedDict, total=False):
    # bleibt über Nachrichten hinweg (pro Thread)
    verlauf: Annotated[list, _last_turns]  # [[frage, antwort], …]
    offen: list[dict]  # Vorschläge der offenen Rückfrage
    offene_frage: str
    # pro Nachricht
    nachricht: str
    frage: str
    umformulierungen: list[str]
    kandidaten: list[dict]  # aus der Suche
    rangliste: list[dict]  # nach dem Ranking
    treffer: list[dict]  # was weitergegeben wird: Kontext fürs LLM bzw. Vorschläge für die Rückfrage
    pruefen: bool  # Antwortversuch mit Treffern aus dem Graubereich – das LLM entscheidet
    bestaetigt: bool  # Rückfrage wurde mit „ja“ bestätigt
    antwort: str
    ergebnis: str  # antwort | rueckfrage | notiert
    quellen: list[dict]


def schritt(name: str, /, **daten) -> None:
    get_stream_writer()({"schritt": name, **daten})


def status(phase: str, text: str) -> None:
    get_stream_writer()({"schritt": "status", "phase": phase, "text": text})


def _slim(hit: dict) -> dict:
    """Kandidat für die Oberfläche: ohne Vektoren, Text gekürzt."""
    keep = ("unit", "art", "titel", "pfad", "seite", "abstand", "aehnlichkeit", "relevanz", "rerank", "via", "vektor",
            "suchtext", "vektor_rang", "bm25_rang", "rrf", "vorher", "logit", "rerank_frage")
    out = {k: hit[k] for k in keep if k in hit}
    out["text"] = hit["text"][:400]
    for k in ("abstand", "aehnlichkeit", "relevanz", "rerank"):
        if k in out:
            out[k] = round(out[k], 3)
    return out


RESET = {
    "frage": "", "umformulierungen": [], "kandidaten": [], "rangliste": [], "treffer": [], "antwort": "",
    "ergebnis": "", "quellen": [], "pruefen": False, "bestaetigt": False,
}


# ---------- Knoten ----------


def eingang(state: Zustand) -> Command[Literal["kontext", "antworten", "rueckfrage", "notieren"]]:
    """Wartet eine Rückfrage auf ja/nein? Dann die Antwort darauf auswerten, sonst neue Frage."""
    text = state["nachricht"].strip()
    offen = state.get("offen") or []
    if not offen:
        return Command(update={**RESET}, goto="kontext")

    reply = text.lower().strip(" .!?")
    old = {"frage": state.get("offene_frage", ""), "offen": [], "offene_frage": ""}
    if reply in YES:
        schritt("rueckfrage_antwort", antwort="ja", eintrag=offen[0]["titel"])
        return Command(update={**RESET, **old, "treffer": [offen[0]], "bestaetigt": True}, goto="antworten")
    if reply in NO:
        schritt("rueckfrage_antwort", antwort="nein", eintrag=offen[0]["titel"])
        if len(offen) > 1:
            return Command(update={**RESET, **old, "treffer": offen[1:]}, goto="rueckfrage")
        return Command(update={**RESET, **old, "treffer": offen}, goto="notieren")
    first, _, rest = re.sub(r"^\W+", "", text).partition(" ")
    if first.lower().strip(",.!") in NO and rest.strip():
        # "Nein, ich meinte …": Korrektur derselben Frage – nichts notieren, Rest neu suchen.
        schritt("rueckfrage_antwort", antwort="korrektur", text=rest.strip())
        return Command(update={**RESET, "offen": [], "offene_frage": "", "nachricht": rest.strip()}, goto="kontext")
    # Weder ja noch nein: Die Rückfrage passte offenbar nicht – notieren und als neue Frage behandeln.
    schritt("rueckfrage_antwort", antwort="neue_frage")
    note_open_question(state.get("offene_frage", ""), offen)
    schritt("notiert", frage=state.get("offene_frage", ""))
    return Command(update={**RESET, "offen": [], "offene_frage": ""}, goto="kontext")


def kontext(state: Zustand) -> dict:
    """Folgefrage wie „Und wie läuft das ab?“ mit dem Verlauf zu einer eigenständigen Frage machen."""
    message = state["nachricht"].strip()
    history = state.get("verlauf") or []
    if not history:
        return {"frage": message}
    status("kontext", "Folgefrage? Verlauf wird ausgewertet …")
    question = condense(message, history)
    schritt("folgefrage", nachricht=message, frage=question, verlauf=len(history))
    return {"frage": question}


def suchen(state: Zustand) -> dict:
    settings = einstellungen.load()
    queries = [state["frage"], *(state.get("umformulierungen") or [])]
    status("suchen", "Vektor- und Stichwortsuche …" if settings["suche"]["hybrid"] else "Vektorsuche …")
    hits = suche.search(queries, settings)
    schritt(
        "suche",
        suchtexte=queries,
        hybrid=settings["suche"]["hybrid"],
        embedding=anbieter.embedder(settings).label,
        kandidaten=[_slim(h) for h in hits],
    )
    return {"kandidaten": hits}


def ranken(state: Zustand) -> dict:
    settings = einstellungen.load()
    mode = settings["suche"]["reranker"]
    hits = state["kandidaten"]
    if mode != "aus":
        info = reranker.beschreibung(settings)
        label = {"lokal": "Cross-Encoder", "api": f"Rerank-API ({info['anbieter']})"}.get(mode) or anbieter.llm(settings, rolle="hilfe").label
        status("ranken", f"Reranking mit {label} …")
    ranked = suche.rerank([state["frage"], *(state.get("umformulierungen") or [])], hits, settings)
    if mode != "aus":
        schritt(
            "ranking",
            art=mode,
            modell=anbieter.llm(settings, rolle="hilfe").label if mode == "llm" else info["modell"],
            anbieter=info["anbieter"],
            lokal=info["lokal"],
            kandidaten=[_slim(h) for h in ranked],
        )
    return {"rangliste": ranked}


def faq_suggestions(hits: list[dict], settings: dict) -> list[dict]:
    """FAQ-Einträge, die für eine Rückfrage „Meinst du …?“ nah genug sind – die besten zuerst."""
    near = [h for h in hits if h["art"] == "faq" and suche.zone(h["relevanz"], settings) != "nichts"]
    return sorted(near, key=lambda h: h["relevanz"], reverse=True)[:MAX_SUGGESTIONS]


def bewerten(state: Zustand) -> Command[Literal["antworten", "umformulieren", "rueckfrage", "notieren"]]:
    """Antworten, umformulieren, nachfragen oder notieren – je nach Relevanz des besten Treffers."""
    settings = einstellungen.load()
    s = settings["suche"]
    ranked = state["rangliste"]
    top = ranked[: s["top_k"]]
    best = max(top, key=lambda h: h["relevanz"]) if top else None
    relevance = best["relevanz"] if best else 0.0
    zone = suche.zone(relevance, settings)
    rewritten = bool(state.get("umformulierungen"))

    if zone == "antwort":
        goto, update = "antworten", {"treffer": top}
    elif s["umformulieren"] and not rewritten:
        goto, update = "umformulieren", {}
    elif zone == "rueckfrage" and any(h["art"] == "dok" for h in top):
        # Dokument-Abschnitte im Graubereich: erst prüft das Sprachmodell, ob sie die Frage beantworten.
        goto, update = "antworten", {"treffer": top, "pruefen": True}
    elif zone == "rueckfrage" and (suggestions := faq_suggestions(ranked, settings)):
        # Nahe dran an einem FAQ-Eintrag: lieber nachfragen als raten.
        goto, update = "rueckfrage", {"treffer": suggestions}
    else:
        goto, update = "notieren", {}
    schritt(
        "entscheidung",
        relevanz=round(relevance, 3),
        zone=zone,
        eintrag=best["titel"] if best else "",
        art=best["art"] if best else "",
        modus=einstellungen.relevance_mode(settings),
        schwellen=einstellungen.thresholds(settings),
        weiter=goto,
    )
    return Command(update=update, goto=goto)


def umformulieren(state: Zustand) -> dict:
    status("umformulieren", "Treffer unsicher – Frage wird umformuliert …")
    variants = rewrite(state["frage"])
    best = max((h["relevanz"] for h in state.get("rangliste") or []), default=0)
    schritt("umformulierung", relevanz=round(best, 3), varianten=variants)
    return {"umformulierungen": variants}


def antworten(state: Zustand) -> Command[Literal["umformulieren", "rueckfrage", "notieren", "__end__"]]:
    settings = einstellungen.load()
    llm = anbieter.llm(settings)
    status("antworten", f"{llm.label} formuliert die Antwort …")
    hits = state["treffer"]
    writer = get_stream_writer()
    parts = []
    for piece in answer_stream(state["frage"], hits):
        parts.append(piece)
        writer({"schritt": "token", "text": piece})
    reply = clean_answer("".join(parts))
    found = NOT_FOUND not in reply
    if not found:
        # Wie bei Corrective RAG: Stehen die Antworten nicht in den Quellen, erst mit umformulierter Frage
        # nochmal suchen, dann zu einem nahen FAQ-Eintrag nachfragen, erst dann notieren.
        if state.get("bestaetigt"):
            goto = "notieren"
        elif settings["suche"]["umformulieren"] and not state.get("umformulierungen"):
            goto = "umformulieren"
        elif state.get("pruefen") and (suggestions := faq_suggestions(state.get("rangliste") or [], settings)):
            goto = "rueckfrage"
        else:
            goto = "notieren"
        schritt("llm_antwort", modell=llm.label, kontext=[_slim(h) for h in hits], antwort=reply, verwertbar=False, weiter=goto)
        writer({"schritt": "token_reset"})
        if goto == "rueckfrage":
            return Command(update={"treffer": suggestions}, goto=goto)
        return Command(goto=goto)
    schritt("llm_antwort", modell=llm.label, kontext=[_slim(h) for h in hits], antwort=reply, verwertbar=True)
    reply, sources = renumber(reply, cited(reply, hits))
    return Command(
        update={"antwort": reply, "ergebnis": "antwort", "quellen": sources, "verlauf": [[state["frage"], reply]]},
        goto=END,
    )


def rueckfrage(state: Zustand) -> dict:
    suggestion = state["treffer"][0]
    schritt("rueckfrage", vorschlag=suggestion["titel"])
    return {
        "antwort": f"Meinst du: {suggestion['titel']} (ja/nein)",
        "ergebnis": "rueckfrage",
        "offen": state["treffer"],
        "offene_frage": state["frage"],
    }


def notieren(state: Zustand) -> dict:
    note_open_question(state["frage"], state.get("treffer") or state.get("rangliste") or [])
    schritt("notiert", frage=state["frage"])
    return {"antwort": NOTED, "ergebnis": "notiert", "quellen": [], "verlauf": [[state["frage"], NOTED]]}


def build():
    g = StateGraph(Zustand)
    for node in (eingang, kontext, suchen, ranken, bewerten, umformulieren, antworten, rueckfrage, notieren):
        g.add_node(node.__name__, node)
    g.add_edge(START, "eingang")
    g.add_edge("kontext", "suchen")
    g.add_edge("suchen", "ranken")
    g.add_edge("ranken", "bewerten")
    g.add_edge("umformulieren", "suchen")
    g.add_edge("rueckfrage", END)
    g.add_edge("notieren", END)
    return g.compile(checkpointer=InMemorySaver())


GRAPH = build()


class Session:
    """Ein Gespräch = ein LangGraph-Thread. Für Terminal (chat.py) und Weboberfläche gleich."""

    def __init__(self, thread_id: str | None = None) -> None:
        self.thread_id = thread_id or uuid.uuid4().hex
        self.config = {"configurable": {"thread_id": self.thread_id}}

    def handle(self, text: str, on_step: Callable[[dict], None] | None = None) -> dict:
        """Eine Nachricht beantworten. on_step bekommt jeden Schritt, sobald er passiert."""
        for event in GRAPH.stream({"nachricht": text}, self.config, stream_mode="custom"):
            if on_step:
                on_step(event)
        values = GRAPH.get_state(self.config).values
        return {
            "antwort": values.get("antwort", ""),
            "frage": values.get("frage", ""),
            "ergebnis": values.get("ergebnis", ""),
            "quellen": values.get("quellen", []),
            "wartet_auf_ja_nein": bool(values.get("offen")),
        }

    def reset(self) -> None:
        GRAPH.checkpointer.delete_thread(self.thread_id)


def mermaid() -> str:
    """Der Graph als Mermaid-Diagramm (z. B. für die README)."""
    return GRAPH.get_graph().draw_mermaid()
