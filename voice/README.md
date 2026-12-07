# Voice Agent für „Frag den Boss“

Status: Phase 1 (RagBruecke) fertig. Plan: [../docs/voice_plan.md](../docs/voice_plan.md)

Eigener Prozess, spricht über `POST /api/chat` mit dem RAG-Server. Die Pipeline
(`graph.py`, `suche.py`, `boss_core.py`, `server.py`) bleibt unverändert.

## Dateien
- `voice_agent.py` – Einstieg (Pipeline ab Phase 2)
- `rag_bruecke.py` – Anbindung an `/api/chat`: Textbereinigung, Puffern bis `fertig`, Füllsatz nach 700 ms, Fehler-/Timeout-Satz (20 s), Pipecat-`RagBruecke`
- `test_bruecke.py` – Konsolentest gegen den laufenden Server
- `requirements.txt` – nur Voice-Abhängigkeiten
- `.env.example` – Vorlage für `voice/.env` (nie committen)

## Test (RAG-Server muss laufen)
```
.venv/bin/python -m voice.test_bruecke
```
Mit `--ohne-server` nur die Textfunktionen.

## Start
```
.venv/bin/python -m voice.voice_agent --help
```

Latenztabelle, Kosten, Datenschutz und Architekturdiagramm folgen in Phase 4.
