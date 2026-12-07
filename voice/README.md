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
(Twilio-Werte gehören in die Einstellungen). Stimme wählen: `.venv/bin/python -m voice.stimmproben` (WAVs in `stimmproben/`) oder per
Schnittstelle `GET /api/voice/stimmen` und `POST /api/voice/hoerprobe`.

## Telefon (Twilio)
Die App ruft deine Handynummer an; du sprichst mit dem Boss am Telefon, das Gespräch erscheint live im Tab „Sprache“.
```
Knopf „Mich anrufen“ → POST /api/voice/anruf (Port 8000) → Twilio REST: Calls.create(To = deine Nummer)
Twilio → https://<ngrok>/twiml (Signatur geprüft) → <Connect><Stream> mit Einmal-Token
Twilio ⇄ wss://<ngrok>/ws (µ-law 8 kHz) → dieselbe Pipeline wie im Browser (Transport austauschbar)
```
**Einrichten (einmalig):**
1. Twilio-Konto (Trial reicht). Account-SID und Auth-Token notieren, deine Handynummer als *Verified Caller ID* bestätigen, unter *Voice → Geo Permissions* Deutschland freischalten, im Konto ein Ausgabelimit setzen.
2. `brew install ngrok`, einmal `ngrok config add-authtoken …`, dann `ngrok http 7861` (besser mit fester Gratis-Domain: `ngrok http --url=name.ngrok-free.app 7861`).
3. Einstellungen → „Telefon“: aktivieren, SID und Token, deine Nummer, Absendernummer, Tunnel-Adresse eintragen, speichern.
4. Sprachdienst neu starten (Port 7861 öffnet nur bei aktiviertem Telefon). Im Tab „Sprache“ erscheint „Mich anrufen“; fehlt etwas, steht im Tooltip und Hinweis, was.

**Sicherheit:** Durch den Tunnel geht nur der eigene Telefon-Port 7861 mit `/twiml`, `/ws` und `/status`; `/offer` und der RAG-Server (8000) sind nie öffentlich.
`/twiml` und der Status-Rückruf prüfen die Twilio-Signatur (gegen die eingestellte Tunnel-Adresse, nicht gegen den Host-Header), `/ws` verlangt ein Einmal-Token (60 s gültig), es läuft nur ein Anruf gleichzeitig, zwischen zwei Anrufen liegen 10 s.
Angerufen wird ausschließlich die Nummer aus den Einstellungen, nie eine aus der Anfrage. Dazu `TimeLimit` (max. Minuten, Standard 5) bei Twilio und ein Zeitnetz lokal.
Twilio-SID und -Token liegen wie der Mistral-Key unter `schluessel` (`twilio_sid`, `twilio_token`) und gehen nie an die Oberfläche.
**Datenschutz:** Gesprächsaudio läuft über Twilio (USA) und Mistral (EU); nur für Demos mit der eigenen Nummer. Für den Produktivbetrieb ein EU-SIP-Anbieter (Pipecat unterstützt auch Telnyx und Plivo).

## Dateien
- `telefon.py` – Telefon-Port (7861): `/twiml`, `/ws`, `/status`; läuft im Prozess von `dienst.py`
- `telefon_kern.py` – Signaturprüfung, TwiML, Anrufzustand (`data/telefon_anruf.json`), Twilio-REST per `httpx`
- `dienst.py` – FastAPI-Dienst: `GET /status`, `POST`/`PATCH /offer` (WebRTC), je Verbindung eine Pipeline
- `voice_agent.py` – Pipeline (SmallWebRTC → Silero-VAD → STT → RagBruecke → TTS), Begrüßung, Aufwärmen, Notfallsatz bei 402/429; auch als CLI (`python -m voice.voice_agent`)
- `sprachdienste.py` – Einstellungen, Key und Anbieter (`konfig`, `stt`, `tts`)
- `rag_bruecke.py` – Anbindung an den RAG: Textbereinigung, Puffern bis `fertig`, Füllsatz, Fehler-/Timeout-Satz, Barge-in, Ereignisse
- `stimmproben.py`, `test_bruecke.py`, `test_pipeline.py` – Werkzeuge und Tests
- `../voice_telefon.py` – Router `/api/voice/anruf`, `/auflegen`, `/telefon` (Anruf auslösen und beenden, Zustand)
- `../voice_steuerung.py` – Router `/api/voice/*` im RAG-Server (Start/Stopp, Status, Stimmen, Hörprobe, Proxy, Ereignis-Bus)
- `../ui/sprache.js` – Tab „Sprache“

## Tests
```
.venv/bin/python -m voice.test_bruecke --ohne-server   # nur Textfunktionen (läuft auch in CI)
.venv/bin/python -m voice.test_bruecke                 # mit laufendem RAG-Server (Ollama nötig)
.venv/bin/python -m voice.test_pipeline                # Frage gesprochen → Antwort-Audio, mit echten Mistral-Diensten
```
```
.venv/bin/python -m voice.test_telefon_kern            # Signatur, Token, Zustand, Validierung (ohne Twilio, läuft auch in CI)
.venv/bin/python -m voice.test_telefon_steuerung       # /anruf und /auflegen gegen ein gefälschtes Twilio-REST
.venv/bin/python -m voice.test_telefon                 # gefälschter Twilio-WebSocket mit gesprochener Frage, echte Mistral-Dienste
```
Im Log (`data/voice.log`) steht pro Antwort eine Zeile „Zeiten (ms)“ und bei Unterbrechungen „Barge-in: …“.

## Sicherheit
- Beide Server binden nur an 127.0.0.1; WebRTC nutzt nur Host-Kandidaten (keine STUN-Server).
- Schreibende `/api/voice/*`-Endpunkte lehnen fremden `Origin` und fremden `Host` ab.
- Dienst → Server (`/frage`, `/ereignis`, `/sitzung`) braucht den Header `X-Voice-Token` (`data/voice_token`, Rechte 600, bei jedem Start neu).
- Der Key steht nie in einer Antwort der Oberfläche. Gitleaks läuft lokal als Pre-Commit-Hook und in GitHub Actions.

Latenztabelle, Kosten und der Abschnitt „Warum dieser Stack?“ folgen in Phase 4.
