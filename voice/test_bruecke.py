"""Konsolen-Test der RagBruecke.

Start (RAG-Server muss laufen): .venv/bin/python -m voice.test_bruecke [--ohne-server]
Teil 1: reine Textfunktionen. Teil 2: echter Server, keine Mocks.
"""
import asyncio
import os
import re
import sys
import time
import uuid

import httpx

from voice import rag_bruecke as rb

RAG_URL = os.getenv("RAG_URL", "http://127.0.0.1:8000")
FRAGEN = [
    "Darf ich Kunden duzen?",
    "Wie schnell muss ich auf Kundenmails antworten?",
    "Bis zu welchem Betrag darf ich selbst Rabatt geben?",
    "Wann ist das wöchentliche Team-Meeting?",
    "Darf ich im Homeoffice arbeiten?",
]


def test_textfunktionen() -> None:
    assert rb.sprechbar("Das Meeting ist **Montag um 9.30 Uhr** [1].") == "Das Meeting ist Montag um 9.30 Uhr."
    assert rb.sprechbar("Siehe [1, 2] und [3][4].") == "Siehe und."
    assert rb.sprechbar("## Titel\n- Punkt *eins*\n- Punkt `zwei`\n1. Erstens") == "Titel\nPunkt eins\nPunkt zwei\nErstens"
    assert rb.sprechbar("Mehr in [der Doku](http://x.de/a)") == "Mehr in der Doku"
    assert rb.sprechbar("Rabatt bis 5 % [2].") == "Rabatt bis 5 %."
    assert rb.saetze("Das gilt z. B. montags. Und freitags nicht! Ab 8.30 Uhr?") == \
        ["Das gilt z. B. montags.", "Und freitags nicht!", "Ab 8.30 Uhr?"]
    assert rb.sprechsaetze("- Erstens [1]\n- Zweitens [2]") == ["Erstens", "Zweitens"]
    assert rb.sprechsaetze("") == []
    print("Textfunktionen: ok")


async def test_server() -> None:
    async with httpx.AsyncClient() as c:
        for frage in FRAGEN:
            sitzung = f"test-{uuid.uuid4().hex[:8]}"
            t0 = time.perf_counter()
            a = await rb.antwort_holen(c, RAG_URL, sitzung, frage)
            dt = time.perf_counter() - t0
            teile = rb.sprechsaetze(a.text)
            gesprochen = " ".join(teile)
            print(f"\n[{dt:4.1f}s] {frage}  (ja/nein: {a.wartet_auf_ja_nein})")
            for s in teile:
                print("   •", s)
            assert teile, "keine Antwort"
            assert not re.search(r"\[\d+", gesprochen), "Quellenverweis übrig"
            assert not re.search(r"[*_`#|]", gesprochen), "Markdown übrig"
            await rb.sitzung_beenden(c, RAG_URL, sitzung)

        # Fehlerfälle gegen echte Verbindungen
        s = await rb.sprechtexte(c, RAG_URL, "test-timeout", FRAGEN[0], timeout=0.05)
        assert s == [rb.FEHLERSATZ], s
        s = await rb.sprechtexte(c, "http://127.0.0.1:9", "test-down", FRAGEN[0])
        assert s == [rb.FEHLERSATZ], s
        await rb.sitzung_beenden(c, RAG_URL, "test-timeout")
        print("\nTimeout und Server nicht erreichbar → Fehlersatz: ok")

        # Folgetext (z. B. „ja“) geht als normaler Text in dieselbe Sitzung
        sitzung = f"test-{uuid.uuid4().hex[:8]}"
        await rb.antwort_holen(c, RAG_URL, sitzung, "Darf ich Kunden duzen?")
        a = await rb.antwort_holen(c, RAG_URL, sitzung, "Und am Telefon?")
        assert rb.sprechsaetze(a.text)
        await rb.sitzung_beenden(c, RAG_URL, sitzung)
        print("Folgefrage in derselben Sitzung: ok")


if __name__ == "__main__":
    test_textfunktionen()
    if "--ohne-server" not in sys.argv:
        asyncio.run(test_server())
    print("\nAlle Tests bestanden.")
