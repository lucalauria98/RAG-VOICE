# Stand (2026-12-04)
- Funktioniert: Weboberfläche (Chat mit Quellen und optionaler Info-Ansicht, Wissen mit FAQ und Ordnern/Dokumenten/Upload, Vektorkarte, Offene Fragen, Einstellungen), LangGraph-Pipeline, hybride Suche, Reranking lokal/LLM, Anbieter Ollama/LM Studio/Venice/OpenAI/OpenRouter/Mistral/Groq/eigener Server, inkrementelles Einlesen. Per Playwright getestet (hell/dunkel). Abhängigkeiten in `.venv` vollständig installiert, `import server` läuft fehlerfrei.
- In Arbeit: nichts

# Woran gerade gearbeitet wird
Runde 2 abgeschlossen und mit diesem Handoff committet. Letzte Session: Nutzer konnte den Server nicht starten, weil `pip`/`python` ohne aktivierte `.venv` aufgerufen wurden (macOS hat nur Homebrew-`python3`, das `pip install` systemweit blockiert). Kein Code-Fehler. Startbefehl steht jetzt in AGENTS.md.

# Exakter nächster Schritt
Nutzer startet den Server: `cd ~/Daten/Github/RAG && source .venv/bin/activate && python server.py` (oder `.venv/bin/python server.py`) → http://localhost:8000. Dann Venice mit echtem API-Key testen: Einstellungen → Sprachmodell „Venice“ → Key → „Modelle laden“ → „Testen“. Prüfen, ob `json()` in `anbieter.py` beim Umformulieren/Reranking direkt mit `json_schema` durchläuft (sonst greift der Fallback json_object/Text).

# Danach (priorisiert)
1. Evaluations-Set mit Testfragen zur Schwellen-Kalibrierung (je Ranking-Modus)
2. Messenger-Anbindung (eine `Session` pro Chat)
3. OCR für eingescannte PDFs

# Vorgeschlagene Skills
- `run` – Server starten und eine Änderung in der echten Oberfläche prüfen
- `diagnosing-bugs` – falls beim Venice-Test oder beim Start Fehler auftreten
- `tdd` – für das Evaluations-Set (Testfragen mit erwarteten Quellen/Schwellen)

# Offene Fragen / bekannte Bugs
- Venice mit echtem Key ungetestet (Endpunkt antwortet, 401 mit falschem Key)
- Folgefrage-Umschreiben ändert manchmal auch eigenständige Fragen leicht („bekomme“ → „erhalte“), harmlos
- `docs/boss.md` enthält einen vom Nutzer ergänzten Eintrag „Gibt es Firmenwagen?“ (bewusst nicht angefasst)
- Ob Ollama mit `bge-m3` und `gemma3:12b` auf dem Rechner des Nutzers läuft: offen

# Letzte Änderung
2026-12-04 – STATUS.md, AGENTS.md – Handoff; Startbefehl über `.venv` dokumentiert
