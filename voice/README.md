# Voice Agent für „Frag den Boss“

Status: Phase 2b umgesetzt (eine App, Tab „Sprache“). Plan: [../docs/voice_plan.md](../docs/voice_plan.md)

Der Sprachdienst ist ein eigener Prozess (`voice/dienst.py`, nur 127.0.0.1:7860). Die Oberfläche spricht
**nur mit Port 8000**: Der RAG-Server startet und stoppt den Dienst, reicht die WebRTC-Verbindung durch
und zeigt Frage, Antwort und Quellen im Tab „Sprache“ genauso wie im Chat. Die Pipeline
(`graph.py`, `suche.py`, `boss_core.py`) bleibt unverändert.

```
Browser (Tab „Sprache“)
  ├─ POST/PATCH /api/voice/offer ─► voice_steuerung.py (Proxy) ─► voice/dienst.py :7860
  ├─ WebRTC-Audio ◄──────────────────────────────────────────► Pipecat-Pipeline (VAD → STT → RagBruecke → TTS)
  └─ GET /api/voice/ereignisse (SSE) ◄─ Ereignis-Bus ◄─ POST /api/voice/frage, /ereignis (mit X-Voice-Token)
```

## Starten
Doppelklick auf `Frag den Boss.command`. Ist in den Einstellungen `stimme.dienst.autostart` gesetzt (Standard),
startet der Sprachdienst mit und wird beim Schließen des Fensters wieder beendet. Sonst im Tab „Sprache“
auf „Sprachdienst starten“ klicken. Dann „Verbinden“, Mikrofon erlauben, sprechen. Kopfhörer helfen gegen Echo.

## Einstellungen
Abschnitt `"stimme"` in `data/einstellungen.json` (Defaults in `einstellungen.py`): Modelle, Stimme (Voice-ID),
die vier Sätze (Begrüßung, Füllsatz, Fehler, Notfall), Füllsatz-Wartezeit, Zeitlimit, Barge-in (`barge_in`,
`barge_in_min_s` gegen Echo). Änderungen gelten ab dem nächsten Gespräch, ohne Neustart. Nur Port und Anbieter
brauchen einen Neustart des Dienstes. Bearbeiten in der Oberfläche: Einstellungen → Abschnitt „Sprache“ (Key, Stimme mit Hörprobe, Sätze, Zeiten, Barge-in, Autostart, Port); Zahlen werden beim Speichern auf sinnvolle Bereiche begrenzt.

**API-Key:** wie bei den anderen Anbietern in den Einstellungen (`schluessel.mistral`) oder als `MISTRAL_API_KEY`
in der Umgebung. `voice/.env` (Vorlage `.env.example`, nie committen) bleibt als Fallback für Key, `MISTRAL_VOICE_ID`
und die Twilio-Werte. Stimme wählen: `.venv/bin/python -m voice.stimmproben` (WAVs in `stimmproben/`) oder per
Schnittstelle `GET /api/voice/stimmen` und `POST /api/voice/hoerprobe`.

## Dateien
- `dienst.py` – FastAPI-Dienst: `GET /status`, `POST`/`PATCH /offer` (WebRTC), je Verbindung eine Pipeline
- `voice_agent.py` – Pipeline (SmallWebRTC → Silero-VAD → STT → RagBruecke → TTS), Begrüßung, Aufwärmen, Notfallsatz bei 402/429; auch als CLI (`python -m voice.voice_agent`)
- `sprachdienste.py` – Einstellungen, Key und Anbieter (`konfig`, `stt`, `tts`)
- `rag_bruecke.py` – Anbindung an den RAG: Textbereinigung, Puffern bis `fertig`, Füllsatz, Fehler-/Timeout-Satz, Barge-in, Ereignisse
- `stimmproben.py`, `test_bruecke.py`, `test_pipeline.py` – Werkzeuge und Tests
- `../voice_steuerung.py` – Router `/api/voice/*` im RAG-Server (Start/Stopp, Status, Stimmen, Hörprobe, Proxy, Ereignis-Bus)
- `../ui/sprache.js` – Tab „Sprache“

## Tests
```
.venv/bin/python -m voice.test_bruecke --ohne-server   # nur Textfunktionen (läuft auch in CI)
.venv/bin/python -m voice.test_bruecke                 # mit laufendem RAG-Server (Ollama nötig)
.venv/bin/python -m voice.test_pipeline                # Frage gesprochen → Antwort-Audio, mit echten Mistral-Diensten
```
Im Log (`data/voice.log`) steht pro Antwort eine Zeile „Zeiten (ms)“ und bei Unterbrechungen „Barge-in: …“.

## Sicherheit
- Beide Server binden nur an 127.0.0.1; WebRTC nutzt nur Host-Kandidaten (keine STUN-Server).
- Schreibende `/api/voice/*`-Endpunkte lehnen fremden `Origin` und fremden `Host` ab.
- Dienst → Server (`/frage`, `/ereignis`, `/sitzung`) braucht den Header `X-Voice-Token` (`data/voice_token`, Rechte 600, bei jedem Start neu).
- Der Key steht nie in einer Antwort der Oberfläche. Gitleaks läuft lokal als Pre-Commit-Hook und in GitHub Actions.

Latenztabelle, Kosten, Datenschutz und Telefon folgen in Phase 3/4.
