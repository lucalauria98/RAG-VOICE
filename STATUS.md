# Stand (2026-12-07)
- Funktioniert: Start per Doppelklick über `Frag den Boss.command`. Weboberfläche, LangGraph-Pipeline, hybride Suche, Reranking lokal/LLM, alle Anbieter, inkrementelles Einlesen. Ollama mit `bge-m3` und `gemma3:12b` läuft beim Nutzer.
- Behoben (Screenshot-Fehlerbild): Folgefragen wie „Und am samstag ?“ werden umgeschrieben. Sonntag-Regel wird nicht mehr auf Samstag übertragen. Quellen werden fortlaufend ab [1] nummeriert.
- Voice Agent: Phase 0 (Gerüst) fertig – `voice/` mit `voice_agent.py`, `rag_bruecke.py` (Platzhalter), `requirements.txt`, `.env.example`, `README.md`; `.venv/bin/python -m voice.voice_agent --help` läuft. Plan: `docs/voice_plan.md`
- In Arbeit: nichts. RAG-Thema „Freitag“ wartet auf Entscheidung des Nutzers (s. u.)

# Woran gerade gearbeitet wird
Nutzer fragt „wann kann ich freitags nachhause gehen ?“ → „nichts hinterlegt“. Ursachen:
1. Daten: Kernarbeitszeit 8–20 Uhr steht in `docs/boss.md` nur unter „Gilt die Regelung auch am Sonntag?“ und „Wann darf ich am Samstag nach Hause gehen?“ – gilt für das System nur für diese Tage.
2. Semantik: „Kernarbeitszeit 8–20“ beantwortet für das Modell nicht „wann darf ich gehen“ (auch ohne `CHECK`).
3. Prompt-Grenze: `CHECK` in `boss_core.py` enthält das Beispiel „Quelle Montag, Frage Freitag → zählt nicht“. gemma3:12b wendet es wörtlich an und lehnt Freitag auch bei „Montag bis Samstag“ ab. Sechs Varianten getestet (C1–C6, Skripte nur im Scratchpad): Jede ohne dieses Beispiel überträgt dafür Regeln auf falsche Tage (z. B. Dienstag-Regel für Samstag). Zurückgesetzt auf diese Fassung, weil „nichts hinterlegt“ sicherer ist als eine falsche Antwort.
Prüfstand `tests/pruefstand_antworten.py`: Fälle 3a, 5, 5b als „(bekannt)“ markiert.

# Exakter nächster Schritt
Voice: Phase 1 (RagBruecke) in `voice/rag_bruecke.py` + `voice/test_bruecke.py`, laut `docs/voice_plan.md`. Pipecat-API vorher in der Doku prüfen; RAG-Server muss für den Test laufen. Eine Phase pro Sitzung, Pipeline-Code nicht anfassen.

RAG (unabhängig):
Nutzer entscheiden lassen:
(a) Eigener Prüfschritt vor dem Antworten: pro Quelle ein kurzer JSON-Aufruf „Gilt diese Quelle für den gefragten Tag/Gruppe/Fall? ja/nein“, nur passende Quellen gehen an `answer_stream`, `CHECK` wird dadurch einfacher. Kostet einen LLM-Aufruf mehr (~1–3 s). Pipeline-Änderung → nur mit Freigabe. Vorher als Prototyp im Scratchpad gegen den Prüfstand testen.
(b) Größeres Modell testen (Venice oder lokal z. B. gemma3:27b, falls RAM reicht) und Prüfstand laufen lassen.
Unabhängig davon: Nutzer legt allgemeinen Eintrag „Wann kann ich nach Hause gehen?“ an (Inhalt nur vom Nutzer).

# Danach (priorisiert)
1. Venice mit echtem API-Key testen, dabei `tests/pruefstand_antworten.py` mit Venice laufen lassen
2. Evaluations-Set zur Schwellen-Kalibrierung (je Ranking-Modus) – Prüfstand ist ein Anfang
3. Messenger-Anbindung (eine `Session` pro Chat)
4. OCR für eingescannte PDFs
5. Optional: Start als echte App für Dock/Launchpad (`.app` per `osacompile`)

# Offene Fragen / bekannte Bugs
- Freitag/Mittwoch aus „Montag bis Samstag“ wird nicht erkannt (Prüfstand 5, 5b), „dienstags“ fehlt je nach Kontext (3a)
- Mischantworten „… [1]. Dazu habe ich nichts hinterlegt.“ gelten als „nicht gefunden“ (bewusst vorsichtig) → Umformulieren, dann notiert
- Umgeschriebene Folgefragen ohne „und/aber …“ am Anfang können vage bleiben („Gilt die angegebene Zeit auch für Sonntage?“)
- Prüfstand-Laufzeit schwankt stark (40 s bis >10 min), wenn Ollama parallel von anderen Programmen genutzt wird; zwei Ollama-Server laufen (Homebrew `ollama serve` und Ollama.app)
- Venice mit echtem Key ungetestet
- Streaming zeigt kurz die ursprüngliche Quellennummer, die fertige Antwort dann [1]
- `docs/boss.md`, `docs/boss_varianten.json`: Nutzer-Einträge (Sonntag, Samstag) – nicht angefasst, nicht committet. Offene Frage des Nutzers „wann kann ich freitags nachhause gehen ?“ liegt in `data/offene_fragen.jsonl`

# Letzte Änderung
2026-12-07 – voice/ (neu), .gitignore (`voice/stimme.wav`), STATUS.md – Voice-Plan Phase 0: Gerüst angelegt, `--help` geprüft. Nicht committet (auch `docs/voice_plan.md` ungetrackt).
