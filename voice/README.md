# Voice Agent für „Frag den Boss“

Status: Phase 0 (Gerüst). Plan: [../docs/voice_plan.md](../docs/voice_plan.md)

Eigener Prozess, spricht über `POST /api/chat` mit dem RAG-Server. Die Pipeline
(`graph.py`, `suche.py`, `boss_core.py`, `server.py`) bleibt unverändert.

## Dateien
- `voice_agent.py` – Einstieg (Pipeline ab Phase 2)
- `rag_bruecke.py` – Anbindung an `/api/chat` (ab Phase 1)
- `requirements.txt` – nur Voice-Abhängigkeiten
- `.env.example` – Vorlage für `voice/.env` (nie committen)

## Start
```
.venv/bin/python -m voice.voice_agent --help
```

Latenztabelle, Kosten, Datenschutz und Architekturdiagramm folgen in Phase 4.
