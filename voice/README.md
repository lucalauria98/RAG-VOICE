# Voice Agent für „Frag den Boss“

Status: Phase 2 (Browser-Sprachtest) umgesetzt. Plan: [../docs/voice_plan.md](../docs/voice_plan.md)

Eigener Prozess, spricht über `POST /api/chat` mit dem RAG-Server. Die Pipeline
(`graph.py`, `suche.py`, `boss_core.py`, `server.py`) bleibt unverändert.

## Dateien
- `voice_agent.py` – Pipeline: SmallWebRTC → Silero-VAD → Mistral STT → RagBruecke → Mistral TTS; Begrüßung, Aufwärmen, Notfallsatz bei 402/429
- `stimmproben.py` – listet Mistral-Stimmen, erzeugt Hörproben in `stimmproben/` (nicht im Git)
- `test_pipeline.py` – Pipeline-Test ohne Browser mit echten Diensten
- `rag_bruecke.py` – Anbindung an `/api/chat`: Textbereinigung, Puffern bis `fertig`, Füllsatz nach 700 ms, Fehler-/Timeout-Satz (20 s), Pipecat-`RagBruecke`
- `test_bruecke.py` – Konsolentest gegen den laufenden Server
- `requirements.txt` – nur Voice-Abhängigkeiten
- `.env.example` – Vorlage für `voice/.env` (nie committen)

## Test (RAG-Server muss laufen)
```
.venv/bin/python -m voice.test_bruecke
```
Mit `--ohne-server` nur die Textfunktionen.

## Browser-Test
1. RAG-Server läuft (`Frag den Boss.command` oder `.venv/bin/python server.py`, Port 8000).
2. `voice/.env` anlegen (Vorlage `.env.example`): `MISTRAL_API_KEY`, `MISTRAL_VOICE_ID`.
   Stimme wählen: `.venv/bin/python -m voice.stimmproben` → WAVs in `voice/stimmproben/` anhören, ID eintragen.
3. `.venv/bin/python -m voice.voice_agent -t webrtc`
4. http://localhost:7860 öffnen, „Connect“ klicken, Mikrofon erlauben, sprechen. Kopfhörer tragen (sonst hört der Agent sich selbst).

Im Terminal erscheint pro Antwort eine Zeile „Zeiten (ms)“: Sprechende→Transkript, Transkript→fertig,
fertig→erster Ton. Beim Start wird der RAG mit einer Dummy-Frage aufgewärmt.
`STIMME_KLONEN=true` ist reserviert (noch nicht umgesetzt). Bei Mistral 402/429 spielt der Agent einen vorab
gespeicherten Satz (`notfall_*.pcm`) und beendet das Gespräch.

## Hilfe
```
.venv/bin/python -m voice.voice_agent --help
```

Latenztabelle, Kosten, Datenschutz und Architekturdiagramm folgen in Phase 4.
