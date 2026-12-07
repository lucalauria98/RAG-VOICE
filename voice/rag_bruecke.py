"""RagBruecke: verbindet das Transkript mit dem RAG-Server (POST /api/chat).

Aufbau:
- Reine Funktionen (`sprechbar`, `saetze`) – ohne Netz testbar.
- `antwort_holen` – streamt NDJSON von /api/chat und liefert erst die fertige Antwort.
- `RagBruecke` – Pipecat-FrameProcessor: Transkript rein, ein TextFrame pro Satz raus.
"""
from __future__ import annotations

import asyncio
import json
import re
from dataclasses import dataclass, field

import httpx

FUELLSATZ = "Moment, ich schaue kurz nach."
FEHLERSATZ = "Da ist gerade etwas schiefgelaufen, versuch es bitte nochmal."
FUELLSATZ_NACH_S = 0.7
TIMEOUT_S = 20.0

# Abkürzungen, nach denen kein Satz endet
_ABKUERZUNGEN = ("z. B.", "d. h.", "u. a.", "z. T.", "ca.", "bzw.", "usw.", "ggf.", "evtl.", "Nr.", "inkl.", "max.", "min.")


# ---------- Reine Textfunktionen ----------

def sprechbar(text: str) -> str:
    """Entfernt Quellenverweise [n] und Markdown. Zahlen und Uhrzeiten bleiben."""
    t = text.replace("\r", "")
    t = re.sub(r"\[\s*\d+(?:\s*[,;–-]\s*\d+)*\s*\]", "", t)       # [1], [1, 2], [1-3]
    t = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", t)                 # [Text](url) -> Text
    t = re.sub(r"```.*?```", " ", t, flags=re.S)                   # Codeblöcke
    t = re.sub(r"^\s{0,3}#{1,6}\s*", "", t, flags=re.M)            # Überschriften
    t = re.sub(r"^\s*>\s?", "", t, flags=re.M)                     # Zitate
    t = re.sub(r"^\s*[-*•+]\s+", "", t, flags=re.M)                # Aufzählungszeichen
    t = re.sub(r"^\s*\d+[.)]\s+", "", t, flags=re.M)               # nummerierte Listen
    t = re.sub(r"^\s*[-=_*]{3,}\s*$", "", t, flags=re.M)           # Trennlinien
    t = t.replace("|", " ")                                        # Tabellen
    t = re.sub(r"(\*\*|__|\*|_|`|~~)", "", t)                      # Hervorhebungen
    t = re.sub(r"[ \t]+", " ", t)
    t = re.sub(r"\s+([.,;:!?])", r"\1", t)                         # Leerraum vor Satzzeichen
    t = re.sub(r"[ \t]*\n[ \t]*", "\n", t)
    t = re.sub(r"\n{2,}", "\n", t)
    return t.strip()


def saetze(text: str) -> list[str]:
    """Teilt sprechbaren Text in Sätze. Zeilenumbrüche trennen ebenfalls."""
    geschuetzt = text
    for abk in _ABKUERZUNGEN:
        geschuetzt = geschuetzt.replace(abk + " ", abk.replace(" ", "\x01") + "\x02")
    teile: list[str] = []
    for zeile in geschuetzt.split("\n"):
        teile += re.split(r"(?<=[.!?])\s+(?=[A-ZÄÖÜ„\"(0-9])", zeile)
    return [t.replace("\x01", " ").replace("\x02", " ").strip() for t in teile if t.strip()]


def sprechsaetze(text: str) -> list[str]:
    return saetze(sprechbar(text))


# ---------- Verbindung zum RAG ----------

class BrueckenFehler(Exception):
    """Der RAG-Server hat einen Fehler gemeldet, war nicht erreichbar oder zu langsam."""


@dataclass
class RagAntwort:
    text: str
    quellen: list = field(default_factory=list)
    wartet_auf_ja_nein: bool = False


async def antwort_holen(client: httpx.AsyncClient, rag_url: str, sitzung: str, text: str,
                        timeout: float = TIMEOUT_S) -> RagAntwort:
    """Fragt den RAG und gibt erst die fertige Antwort zurück.

    Tokens werden nur gepuffert, `token_reset` leert den Puffer. Gesprochen wird
    ausschließlich der Text aus dem `fertig`-Ereignis, denn Gesprochenes lässt sich nicht zurücknehmen.
    """
    async def lauf() -> RagAntwort:
        async with client.stream("POST", f"{rag_url}/api/chat", json={"sitzung": sitzung, "text": text},
                                 timeout=httpx.Timeout(timeout, connect=5.0)) as r:
            if r.status_code != 200:
                raise BrueckenFehler(f"HTTP {r.status_code}")
            puffer: list[str] = []
            async for zeile in r.aiter_lines():
                if not zeile.strip():
                    continue
                try:
                    e = json.loads(zeile)
                except json.JSONDecodeError:
                    continue
                if e.get("typ") == "fehler":
                    raise BrueckenFehler(e.get("meldung", "unbekannt"))
                if e.get("typ") == "schritt":
                    if e.get("schritt") == "token":
                        puffer.append(e.get("text", ""))
                    elif e.get("schritt") == "token_reset":
                        puffer.clear()
                elif e.get("typ") == "fertig":
                    antwort = e.get("antwort") or "".join(puffer)
                    return RagAntwort(antwort, e.get("quellen") or [], bool(e.get("wartet_auf_ja_nein")))
            raise BrueckenFehler("Stream endete ohne Ergebnis")

    try:
        return await asyncio.wait_for(lauf(), timeout)
    except asyncio.TimeoutError as exc:
        raise BrueckenFehler("Zeitüberschreitung") from exc
    except httpx.HTTPError as exc:
        raise BrueckenFehler(f"{type(exc).__name__}") from exc


async def sprechtexte(client: httpx.AsyncClient, rag_url: str, sitzung: str, text: str,
                      timeout: float = TIMEOUT_S) -> list[str]:
    """Frage → Liste sprechbarer Sätze. Bei Fehler/Timeout der Fehlersatz.

    Bei `wartet_auf_ja_nein` ist die Rückfrage Teil der Antwort und wird mitgelesen.
    Die Ja/Nein-Antwort des Anrufers geht als normaler Text in dieselbe Sitzung.
    """
    try:
        a = await antwort_holen(client, rag_url, sitzung, text, timeout)
    except BrueckenFehler:
        return [FEHLERSATZ]
    return sprechsaetze(a.text) or [FEHLERSATZ]


async def sitzung_beenden(client: httpx.AsyncClient, rag_url: str, sitzung: str) -> None:
    try:
        await client.delete(f"{rag_url}/api/chat/{sitzung}", timeout=5.0)
    except httpx.HTTPError:
        pass


# ---------- Pipecat-Baustein ----------

try:
    from pipecat.frames.frames import Frame, InterruptionFrame, TextFrame, TranscriptionFrame, TTSSpeakFrame
    from pipecat.processors.frame_processor import FrameDirection, FrameProcessor
except ImportError:  # Tests der reinen Funktionen laufen auch ohne Pipecat
    FrameProcessor = None


if FrameProcessor is not None:
    class RagBruecke(FrameProcessor):
        """Finales Transkript → /api/chat → ein TextFrame pro Satz (Füllsatz nach 700 ms)."""

        def __init__(self, rag_url: str, sitzung: str, timeout: float = TIMEOUT_S, **kwargs):
            super().__init__(**kwargs)
            self._rag_url = rag_url
            self._sitzung = sitzung
            self._timeout = timeout
            self._client = httpx.AsyncClient()
            self._aufgabe: asyncio.Task | None = None

        async def process_frame(self, frame: Frame, direction: FrameDirection):
            await super().process_frame(frame, direction)
            if isinstance(frame, InterruptionFrame):  # Barge-in: laufende Anfrage verwerfen
                await self._abbrechen()
                await self.push_frame(frame, direction)
            elif isinstance(frame, TranscriptionFrame) and frame.finalized and frame.text.strip():
                await self._abbrechen()
                self._aufgabe = self.create_task(self._beantworten(frame.text.strip()))
            else:
                await self.push_frame(frame, direction)

        async def _beantworten(self, text: str):
            anfrage = asyncio.ensure_future(sprechtexte(self._client, self._rag_url, self._sitzung, text, self._timeout))
            fertig, _ = await asyncio.wait({anfrage}, timeout=FUELLSATZ_NACH_S)
            if not fertig:
                await self.push_frame(TTSSpeakFrame(FUELLSATZ))
            try:
                for satz in await anfrage:
                    await self.push_frame(TextFrame(satz))
            except asyncio.CancelledError:
                anfrage.cancel()
                raise

        async def _abbrechen(self):
            if self._aufgabe and not self._aufgabe.done():
                await self.cancel_task(self._aufgabe)
            self._aufgabe = None

        async def cleanup(self):
            await super().cleanup()
            await self._abbrechen()
            await sitzung_beenden(self._client, self._rag_url, self._sitzung)
            await self._client.aclose()
