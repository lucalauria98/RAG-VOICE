# Bauplan: Voice Agent für „Frag den Boss“

> Planung: Opus · Umsetzung: Sonnet (Claude Code) · Stand: 2026-12-07
> Ziel: Demo eines Voice Agents. Ein Telefon- bzw. Browser-Agent beantwortet Fragen per Sprache aus dem bestehenden RAG, mit der Stimme des Nutzers.

## Regeln für Sonnet (Tokens sparen)
1. Zu Beginn nur `AGENTS.md`, `STATUS.md` und diese Datei lesen. Andere Dateien nur gezielt (grep/Ausschnitte), keine Komplettscans.
2. Immer nur **eine Phase** pro Sitzung. Nach jeder Phase `STATUS.md` überschreiben und anhalten.
3. **Pipeline-Code nicht anfassen** (`graph.py`, `suche.py`, `boss_core.py`, `server.py`). Ausnahme: Phase 4, und nur mit Freigabe des Nutzers.
4. Neue Abhängigkeiten nur in `voice/requirements.txt`, nicht in die Haupt-`requirements.txt`.
5. Bei Unklarheit über die Pipecat-API zuerst die offizielle Doku bzw. `pipecat-examples` lesen, nicht raten.
6. Bezeichner und Texte auf Deutsch (wie im Projekt), API-Keys nur aus `.env`, nie loggen.

## Architektur-Entscheidung
Der Voice Agent kommt **in dasselbe Repo, in einen eigenen Ordner `voice/`, als eigener Prozess**. Mit dem RAG spricht er über die vorhandene HTTP-Schnittstelle `POST /api/chat` (NDJSON-Stream).
Warum: Der RAG-Server bleibt alleiniger Besitzer von ChromaDB, Reranker und offenen Fragen. Nichts wird doppelt geladen, und die Weboberfläche läuft unverändert weiter.

```
Telefon/Browser → Pipecat-Transport → VAD → STT → [RagBruecke] → TTS → Telefon/Browser
                                                       │ HTTP NDJSON
                                                       ▼
                                          server.py /api/chat  (sitzung = anruf_id)
```

## Stack
| Rolle | Dienst |
|---|---|
| Orchestrierung | Pipecat (Python) |
| STT | Mistral Voxtral Realtime |
| LLM | wie im RAG eingestellt (für Voice: schnelles API-Modell, z. B. Mistral Small über `anbieter.py`) |
| TTS | Mistral Voxtral TTS mit geklonter Stimme (Ausgabe PCM, nicht MP3 – sonst ~3 s Latenz) |
| Telefon | Twilio-Testkonto, Dial-out an die verifizierte Handynummer des Nutzers |
| Browser-Test | Pipecat SmallWebRTC-Transport |

Wenn Pipecat keinen fertigen Mistral-STT/TTS-Service hat: eigene Service-Klassen in `voice/mistral_dienste.py` nach dem Muster der vorhandenen Pipecat-Services schreiben.

## Vertrag mit `/api/chat` (bestehend, nicht ändern)
- Request: `{"sitzung": "<anruf_id>", "text": "<Transkript>"}`
- Antwort: NDJSON-Zeilen.
  - `{"typ":"schritt","schritt":"token","text":…}` – Textstück der Antwort
  - `{"typ":"schritt","schritt":"token_reset"}` – **bisherige Tokens verwerfen**, die Pipeline sucht neu
  - `{"typ":"fertig","antwort":…,"quellen":[…],"wartet_auf_ja_nein":bool}` – Endergebnis
  - `{"typ":"fehler","meldung":…}`
- Gesprächsende: `DELETE /api/chat/<anruf_id>`

## Phasen

### Phase 0 – Gerüst (ohne Kosten)
- `voice/` anlegen: `voice_agent.py`, `rag_bruecke.py`, `requirements.txt`, `.env.example`, `README.md`
- `.env` in `.gitignore` sicherstellen
- **Fertig, wenn:** `.venv/bin/python -m voice.voice_agent --help` läuft.

### Phase 1 – RagBruecke (ohne Sprache testbar)
`rag_bruecke.py`: ein Pipecat-`FrameProcessor`, der
1. bei einem finalen Transkript sofort einen Füllsatz an die TTS gibt („Moment, ich schaue kurz nach.“), aber nur, wenn nach 700 ms noch keine Antwort da ist,
2. `/api/chat` mit `httpx` asynchron streamt,
3. Tokens **puffert**, bei `token_reset` den Puffer leert und erst bei `fertig` die Antwort ausgibt. Gesprochenes kann man nicht zurücknehmen.
4. die Antwort sprechbar macht: `[1]`-Verweise und Markdown entfernen, Zahlen/Uhrzeiten so lassen,
5. ein `TextFrame` pro Satz an die TTS weitergibt.
- Dazu ein Konsolen-Test `voice/test_bruecke.py`: Text rein, sprechbarer Text raus.
- **Fertig, wenn:** Der Test liefert für 5 Fragen aus `docs/boss.md` sprechbare Antworten ohne `[n]`.

### Phase 2 – Browser-Sprachtest
- Pipeline: SmallWebRTC-Transport → Silero-VAD → Voxtral STT → RagBruecke → Voxtral TTS → Ausgabe
- Barge-in aktiv (Nutzer kann den Agenten unterbrechen)
- Begrüßung mit KI-Hinweis: „Hallo, hier ist der digitale Assistent. Ich bin eine KI. Was möchtest du wissen?“
- Stimme: Referenz-Audio `voice/stimme.wav` (vom Nutzer, nicht im Git) über die Voxtral-Voices-API einmalig anlegen, die Voice-ID kommt in `.env`
- **Fertig, wenn:** Der Nutzer spricht im Browser eine Frage und hört die Antwort mit seiner Stimme.

### Phase 2b – eine App (Plan: Opus, 2026-12-07)

**Ziel:** Ein Doppelklick, eine Oberfläche, ein Einstellungsbereich. Der Voice-Dienst bleibt ein eigener Prozess (Port 7860, nur 127.0.0.1). Die UI spricht **nur mit Port 8000**. Der RAG-Server leitet die WebRTC-Verbindung an den Dienst weiter (Proxy). Dadurch gibt es kein CORS, und der Voice-Dienst bleibt von außen unsichtbar.

**Nicht anfassen (gilt für alle Schritte):** `graph.py`, `suche.py`, `boss_core.py`, `anbieter.py`, `ingest.py`, die Struktur von `server.py`. Erlaubt sind genau: **eine** `include_router`-Zeile samt Import in `server.py` und der neue Abschnitt `"stimme"` in `einstellungen.DEFAULTS`. Bestehende Abschnitte bleiben unverändert.

#### Architektur
```
Browser (localhost:8000, ui/sprache.js)
  ├─ POST/PATCH /api/voice/offer ──► voice_steuerung.py (Proxy) ──► voice/dienst.py :7860 /offer
  ├─ WebRTC-Audio (ICE, nur Host-Kandidaten 127.0.0.1) ◄────────────► voice/dienst.py (Pipecat-Pipeline)
  └─ GET /api/voice/ereignisse?sitzung=… (SSE) ◄── Ereignis-Bus in voice_steuerung.py
                                                         ▲
voice/dienst.py ── RagBruecke ── POST /api/voice/frage ──┘ (ruft graph.Session wie /api/chat,
                                                            veröffentlicht jedes Ereignis zusätzlich im Bus)
```
Text und Quellen kommen über **den Ereignis-Bus im RAG-Server** in den Chat, **nicht** über einen WebRTC-Datenkanal. Gründe: eine einzige Quelle der Wahrheit, die Info-Ansicht funktioniert mit, und in Phase 3 erscheinen Telefonanrufe live in der UI, ohne zusätzliche Arbeit.

#### Einstellungen: Abschnitt `"stimme"` (Defaults in `einstellungen.DEFAULTS`)
```json
"stimme": {
  "anbieter": "mistral",
  "stt_modell": "",            // "" = Standard des Pipecat-MistralSTTService; Wert aus voice_agent.py übernehmen
  "tts_modell": "voxtral-mini-tts-3",
  "stimme": "",                // Voice-ID (keine Namen, keine Dateinamen)
  "stimme_name": "",           // nur zur Anzeige
  "sprache": "de",
  "saetze": {
    "begruessung": "Hallo, hier ist der digitale Assistent. Ich bin eine KI. Was möchtest du wissen?",
    "fuellsatz": "Moment, ich schaue kurz nach.",
    "fehler": "Da ist gerade etwas schiefgelaufen, versuch es bitte nochmal.",
    "notfall": "Der Sprachdienst ist gerade nicht erreichbar. Bitte versuch es später nochmal."
  },
  "fuellsatz_nach_s": 0.7,
  "zeitlimit_s": 20,
  "barge_in": true,
  "barge_in_min_s": 0.4,       // erst unterbrechen, wenn der Nutzer so lange spricht (gegen Echo)
  "klonen": false,             // vorbereitet, ohne Funktion
  "dienst": {"port": 7860, "autostart": true}
}
```
- **API-Key:** Kein eigener Key. Es gilt `einstellungen.api_key("mistral")`, also `schluessel.mistral` oder die Umgebungsvariable `MISTRAL_API_KEY`. `voice/.env` gibt es danach nur noch als Fallback für Twilio-Werte.
- **Wann Änderungen greifen:** Der Dienst lädt `einstellungen.load()` **bei jeder neuen Verbindung**. Änderungen gelten ab dem nächsten Gespräch, ohne Neustart. Nur `dienst.port` und `anbieter` brauchen einen Neustart des Dienstes (die UI zeigt den Hinweis).
- **Schmale Anbieter-Schnittstelle:** `voice/sprachdienste.py` mit `stt(settings)` und `tts(settings)`, die Pipecat-Services zurückgeben, nach dem Muster von `anbieter.py`. Vorerst nur `mistral`.

#### Endpunkte `/api/voice/…` (alle in `voice_steuerung.py`)
| Methode und Pfad | Request | Antwort |
|---|---|---|
| `GET /status` | – | `{"dienst":"laeuft\|gestoppt\|startet\|fehler","port":7860,"pid":int\|null,"anbieter":"mistral","extern":true,"stimme_name":str,"meldung":str}` |
| `POST /start`, `POST /stopp` | – | wie `/status` |
| `GET /stimmen` | – | `{"stimmen":[{"id","name","sprache"?,"geschlecht"?}]}` (Mistral-API, 10 min Cache, Key nie in der Antwort) |
| `POST /hoerprobe` | `{"stimme":id,"text"?:str,"modell"?:str}` | `audio/wav` (Cache `data/voice_proben/<hash>.wav`) |
| `POST /offer`, `PATCH /offer` | SDP bzw. ICE wie bei Pipecat SmallWebRTC | 1:1 vom Dienst durchgereicht |
| `POST /frage` | `{"sitzung","text","kanal":"browser\|telefon"}` | NDJSON wie `/api/chat` (gleicher Vertrag) |
| `GET /ereignisse?sitzung=…` | – | SSE: `frage`, `schritt` (wie im NDJSON), `fertig`, `gesprochen`, `barge_in`, `verbunden`, `getrennt` |
| `POST /ereignis` | `{"sitzung","typ",…}` (vom Dienst: `gesprochen`, `barge_in`, `verbunden`, `getrennt`) | `{"ok":true}` |
| `DELETE /sitzung/{id}` | – | `{"ok":true}` |

**Sicherheit:**
- Beide Server binden nur an 127.0.0.1.
- Schreibende `/api/voice/*`-Endpunkte lehnen Anfragen mit fremdem `Origin`-Header ab. Erlaubt sind nur `http://localhost:8000`, `http://127.0.0.1:8000` und Anfragen ohne Origin. So kann keine fremde Webseite deinen Rechner anrufen lassen.
- Dienst-zu-Server-Aufrufe (`/frage`, `/ereignis`) tragen einen Header `X-Voice-Token`. Das Token wird beim Start erzeugt und liegt in `data/voice_token` (Rechte 600).

#### Schritte (je ein Commit, je eine Sitzung)

**2b.0 – Sicherheit: API-Key aus dem Repo** *(Nutzer und Sonnet, zuerst!)*
- Nutzer: den alten Mistral-Key in der Konsole **widerrufen** und einen neuen anlegen.
- Sonnet:
  - in `voice/.env.example` den Wert leeren
  - den Key aus der unveröffentlichten Historie entfernen (`main` ist 9 Commits vor `origin`, nichts davon ist gepusht): `git filter-repo --replace-text` oder `git rebase` über `c606153`
  - Kein eigener Hook im Repo: Der Nutzer hat einen **globalen gitleaks-Pre-Commit-Hook** (`~/.git-hooks`, Regel für `mstrl_` in `~/.config/gitleaks.toml`). Sonnet prüft nur, dass er greift.
  - Absicherung auf GitHub: `.github/workflows/gitleaks.yml` (gitleaks-Action bei Push und Pull Request).
- Nicht anfassen: alles andere.
- **Fertig, wenn:** `git log --all -S"mstrl_"` ist leer, `gitleaks git --redact` über die ganze Historie meldet nichts, und ein Test-Commit mit einem Fake-Key wird vom globalen Hook abgelehnt.

**2b.1 – Einstellungen „stimme“ (Ergänzung)**
- Ergänzen: `einstellungen.py` (nur der Abschnitt in `DEFAULTS`)
- Neu: `voice/sprachdienste.py`
- Ändern (nur voice/): `voice_agent.py` und `rag_bruecke.py` lesen Sätze, Zeiten, Modell, Stimme und Key aus `einstellungen.load()`. Die Konstanten bleiben als Fallback.
- **Fertig, wenn:**
  - `test_bruecke` besteht.
  - Ein in `data/einstellungen.json` geänderter `fuellsatz` erscheint im nächsten `test_pipeline`-Lauf ohne Neustart.
  - `GET /api/einstellungen` zeigt keinen Key im Klartext.

**2b.2 – Eigener Dienst `voice/dienst.py` statt Pipecat-Runner**
- Neu: `voice/dienst.py`, eine eigene FastAPI-App auf `127.0.0.1:<port>` mit
  - `POST`/`PATCH /offer`: Das Offer-/ICE-Handling übernehmen, das der Runner in **pipecat 1.18** intern nutzt. Vorher in `pipecat/runner/run.py` nachlesen, nicht raten.
  - `GET /status`
  - je Verbindung eine Pipeline aus `voice_agent.pipeline_bauen`
- `voice_agent.py` bleibt als CLI erhalten.
- `PipelineTask`→`PipelineWorker` (deprecated) in diesem Zug mit umstellen, falls trivial.
- **Fertig, wenn:**
  - `curl 127.0.0.1:7860/status` liefert JSON.
  - `test_pipeline.py` besteht.
  - Die alte Pipecat-Testseite wird nicht mehr gebraucht.

**2b.3 – `voice_steuerung.py`: Steuerung, Stimmen, Hörprobe**
- Neu: `voice_steuerung.py` (APIRouter `prefix="/api/voice"`)
  - Start und Stopp per `subprocess.Popen([".venv/bin/python","-m","voice.dienst"])`, Log nach `data/voice.log`, PID in `data/voice.pid`
  - Status = Health-Check auf `/status` des Dienstes
- Ergänzen: `server.py`, nur Import plus `app.include_router(voice_steuerung.router)`.
- **Fertig, wenn:**
  - `curl -X POST localhost:8000/api/voice/start`, dann `/status` = `laeuft`.
  - `/stimmen` liefert mindestens eine Stimme ohne Key.
  - `/hoerprobe` liefert eine abspielbare WAV (`afplay`).
  - `/stopp` beendet den Prozess (PID weg).

**2b.4 – Ereignis-Bus und `/api/voice/frage`**
- Ergänzen: `voice_steuerung.py`
  - `/frage` ruft `graph.Session(sitzung).handle(text, on_step=…)` und streamt NDJSON. Den NDJSON-Helfer (~15 Zeilen) in den Router **kopieren**, nicht aus `server.py` importieren (zirkulär).
  - Jedes Ereignis geht zusätzlich in eine `asyncio.Queue` pro Sitzung, `/ereignisse` liefert sie als SSE.
- Ändern (voice/): `RagBruecke` nutzt `/api/voice/frage` mit Token und meldet `gesprochen` (bereinigter Text), `barge_in`, `verbunden` und `getrennt` über `/ereignis`.
- **Fertig, wenn:** In einem Terminal läuft `curl -N "localhost:8000/api/voice/ereignisse?sitzung=t1"`, im zweiten `test_bruecke` mit `sitzung=t1`. Im ersten erscheinen `frage`, die Schritte, `fertig` mit Quellen und `gesprochen`.

**2b.5 – UI-Tab „Sprache“**
- Neu: `ui/sprache.js`
- Ergänzen: `ui/index.html` (Nav-Eintrag `#sprache`, `<section id="view-sprache">`, `<script>`), `ui/style.css` (Abschnitt „Sprache“). In `app.js` nur minimal, als Brücke: `window.fdb = {renderMessage, …}` exportieren, damit Nachrichten **genauso aussehen wie im Chat**.
- WebRTC ohne Bibliothek:
  - `getUserMedia({audio:{echoCancellation:true,noiseSuppression:true,autoGainControl:true}})`
  - `RTCPeerConnection` (keine STUN-Server; localhost reicht)
  - Offer → `POST /api/voice/offer`, ICE → `PATCH /api/voice/offer`, Ausgabe über `<audio autoplay>`
  - Knopf mit drei Zuständen: Verbinden / Zuhören / Auflegen. Pegelanzeige per `AnalyserNode`.
- Chat-Anzeige: `EventSource('/api/voice/ereignisse?sitzung=…')`
  - `frage` → Nutzerblase
  - `fertig` → Antwortblase mit Quellen
  - `gesprochen` → kleine Zeile „gesprochen: …“, eingeklappt
  - `barge_in` → Markierung
- Ist der Dienst gestoppt, erscheint der Knopf „Sprachdienst starten“ (`/api/voice/start`). Hinweis „extern: Mistral“ wie bei den anderen Anbietern.
- **Fertig, wenn:**
  - Eine gesprochene Frage erscheint mit Antwort und Quellen im Tab, und die Antwort ist zu hören.
  - **Barge-in-Test:** 5 Fragen ohne Kopfhörer, 5 mit. Für beide Läufe festhalten, wie oft „Barge-in“ im Log steht und ob das letzte Wort fehlte. Ergebnis in STATUS.md.

**2b.6 – Einstellungen-UI „Sprache“**
- Ergänzen: `ui/app.js`, ein neuer Block in der Einstellungsansicht, gespeichert über das bestehende `PUT /api/einstellungen`
  - Stimme: Auswahl aus `/api/voice/stimmen` mit ▶-Knopf (`/hoerprobe`)
  - TTS- und STT-Modell, die vier Sätze, Füllsatz-Wartezeit, Zeitlimit, Barge-in mit Mindestdauer
  - Klonen sichtbar, aber deaktiviert („kommt später“)
  - Autostart
- Hinweis „Gilt ab dem nächsten Gespräch“; bei Port oder Anbieter „Neustart des Sprachdienstes nötig“ plus Knopf.
- **Fertig, wenn:** Stimme in der UI wechseln, Hörprobe abspielen, speichern. Das nächste Gespräch klingt mit der neuen Stimme, ohne Neustart.

**2b.7 – Start-Skript und Doku**
- Ergänzen: `Frag den Boss.command`. Wenn `stimme.dienst.autostart` gesetzt ist (Python-Einzeiler über `einstellungen.load()`) und `/status` des Dienstes nicht antwortet: den Dienst im Hintergrund starten. `trap` beim Beenden stoppt ihn mit.
- Ergänzen: `voice/README.md`, `README.md` (Abschnitt Sprache), `AGENTS.md` (Struktur und Entscheidungslog), STATUS.md
- **Fertig, wenn:** Ein Doppelklick startet RAG und Sprachdienst, im Tab „Sprache“ funktioniert ein Gespräch, und nach dem Schließen des Fensters läuft kein Prozess auf 7860.

#### Pre-Mortem
| Risiko | Gegenmittel |
|---|---|
| Offer-/ICE-Format von Pipecat 1.18 anders als erwartet | In 2b.2 aus dem Runner-Quellcode übernehmen; der Proxy reicht 1:1 durch, ohne eigenes Parsen |
| Proxy bricht Trickle-ICE (PATCH) | PATCH mitproxen; alternativ ICE-Gathering abwarten, dann ein einziges Offer senden |
| Echo löst Barge-in aus („letztes Wort fehlt“) | Echo-Cancellation im Browser, `barge_in_min_s`, Messung mit und ohne Kopfhörer (2b.5) |
| Zombie-Prozess auf 7860 | PID-Datei, `trap` im Start-Skript, `/start` prüft den Port vorher |
| SSE verliert Ereignisse bei Tab-Wechsel | Queue pro Sitzung hält die letzten 50 Ereignisse; `EventSource` verbindet automatisch neu |
| Fremde Webseite missbraucht localhost-API | Origin-Prüfung und `X-Voice-Token` |
| Umfang frisst die Zeit für die Demo | Reihenfolge so, dass nach 2b.3 und 2b.5 ein vorzeigbarer Stand existiert; 2b.6 ist optional |

#### Reihenfolge und Aufwand (Sonnet-Sitzungen)
2b.0 (0,5 h) → 2b.1 (1 h) → 2b.2 (2–3 h, das größte Risiko) → 2b.3 (1–2 h) → 2b.4 (2 h) → 2b.5 (3–4 h) → 2b.6 (2 h) → 2b.7 (1 h). **Summe etwa 12–16 h.**

### Phase 3 – Telefon (Twilio Dial-out) – Plan: Claude, 2026-12-07 · umgesetzt 2026-12-07 (3.1–3.6); 3.0 und der echte Anruf (3.4) liegen beim Nutzer

Abweichung vom Plan: Der Telefon-Port 7861 läuft im selben Prozess wie der Sprachdienst (zwei uvicorn-Server, ein Signal beendet beide) statt als eigener Prozess; der Zustand wird über `data/telefon_anruf.json` geteilt. Die Dateien heißen `voice/telefon.py`, `voice/telefon_kern.py`, `voice_telefon.py`.

Ziel: Die App ruft die Handynummer des Nutzers an. Der Anrufer stellt Fragen, der RAG antwortet per Sprache, und das Gespräch erscheint live im Tab „Sprache“ (Ereignis-Bus aus 2b.4, keine neue UI-Logik für die Anzeige).

#### Architektur

```
Knopf „Mich anrufen“ (UI) → POST /api/voice/anruf (Port 8000, nur lokal)
        │ legt Einmal-Token + Anruf-ID an, ruft Twilio REST: Calls.create(to=ZIEL, url=<tunnel>/twiml?t=<token>)
        ▼
Twilio → GET/POST <tunnel>/twiml → antwortet mit <Connect><Stream url="wss://<tunnel>/ws"> + Parameter token, sitzung
Twilio ⇄ WebSocket /ws (µ-law 8 kHz) → FastAPIWebsocketTransport + TwilioFrameSerializer
        → VAD → STT → RagBruecke → TTS → Transport      (dieselbe Pipeline wie im Browser)
```

Entscheidungen:
1. **Eigener Telefon-Port 7861 (`voice/telefon.py`), getrennt vom Dienst auf 7860.** Nur dieser Port geht durch den Tunnel, und er kennt nur `/twiml` und `/ws`. Sonst wären `/offer` und `/status` aus dem Internet erreichbar. Port 8000 (RAG-Server) und 7860 bleiben strikt lokal.
2. **Nur Dial-out an genau eine Nummer.** Die Zielnummer steht in den Einstellungen (nie aus UI-Eingabe pro Anruf, nie aus Anfrage-Parametern). So kann niemand über die App fremde Nummern anrufen oder Kosten erzeugen. Eingehende Anrufe sind nicht Teil dieser Phase.
3. **Absicherung der öffentlichen Endpunkte:** `/twiml` prüft die Twilio-Signatur (`X-Twilio-Signature`, HMAC-SHA1 mit Auth-Token über URL + Parameter), `/ws` verlangt den Einmal-Token aus den Stream-Parametern (aus `start`-Nachricht, einmal einlösbar, 60 s gültig) und lässt nur einen Anruf gleichzeitig zu.
4. **Pipeline nicht umbauen, nur Transport austauschbar machen.** In `voice_agent.pipeline_bauen` wird der Transport über einen Parameter geliefert (bisher `create_transport` für WebRTC). Das ist ein Eingriff in unser Voice-Modul, nicht in den RAG-Kern.
5. **Kein Twilio-SDK.** Anruf starten und beenden per `httpx` gegen die REST-API (eine Abhängigkeit weniger, `voice/requirements.txt` bleibt klein). Signaturprüfung selbst (`hmac`).
6. **Audio:** Twilio liefert 8 kHz µ-law. Der Serializer wandelt, die Silero-VAD läuft mit 16 kHz auf dem umgerechneten Strom. Die Spracherkennung wird bei Telefonqualität schlechter (Namen, Zahlen) → in 3.4 messen.

#### Einstellungen: neuer Abschnitt `"telefon"` (Defaults in `einstellungen.DEFAULTS`)
```
"telefon": {
  "aktiv": False,                  # ohne Haken kein Anruf-Knopf
  "ziel_nummer": "",               # E.164, z. B. +49151…; nur eine
  "absender_nummer": "",           # Twilio-Nummer bzw. verifizierte Caller-ID
  "tunnel_url": "",                # https://… (öffentliche Adresse für Port 7861)
  "max_minuten": 5,                # harte Obergrenze pro Anruf (Twilio `timeLimit`)
  "ki_hinweis": True,              # Begrüßung nennt „Ich bin eine KI“ (steht schon in der Begrüßung)
  "port": 7861,
}
```
Secrets (Account-SID, Auth-Token) liegen wie der Mistral-Key unter `schluessel` und gehen nie an die UI (nur „gesetzt“ + letzte 4 Zeichen). **Offene Entscheidung:** `public()` und die Anbieterliste laufen über `ANBIETER`; ein Eintrag „twilio“ dort würde im Dropdown für Sprachmodelle auftauchen. Vorschlag: `public()` um eine kleine Liste zusätzlicher Schlüssel (`telefon_sid`, `telefon_token`) erweitern und diese nicht in `ANBIETER` führen. Das ist eine Änderung in `einstellungen.py` → vor der Umsetzung kurz freigeben lassen.

#### Endpunkte
| Ort | Endpunkt | Zweck |
|---|---|---|
| 8000 `voice_steuerung.py` | `POST /api/voice/anruf` | Anruf auslösen (Origin/Host-Prüfung wie `start`); 409 wenn schon einer läuft, 400 bei fehlender Konfiguration |
| 8000 | `POST /api/voice/auflegen` | laufenden Anruf beenden (Twilio `Status=completed`) |
| 8000 | `GET /api/voice/status` | um `telefon: {aktiv, bereit, laeuft}` erweitert |
| 7861 `voice/telefon.py` | `POST /twiml` | TwiML mit `<Connect><Stream>`, Signatur geprüft |
| 7861 | `WS /ws` | Media Stream, Token geprüft, startet die Pipeline |
| 7861 | `POST /status` | Twilio-Status-Callback (`completed`, `busy`, `no-answer`, `failed`) → Ereignis `getrennt` mit Grund |

#### Schritte (je ein Commit, je eine Sitzung)

**3.0 – Voraussetzungen (Nutzer, vor jedem Code)**
- Twilio-Konto (Trial reicht), Account-SID und Auth-Token notieren, eigene Handynummer als „Verified Caller ID“ bestätigen.
- Twilio-Nummer besorgen oder die Trial-Absendernummer nutzen; in der Konsole unter *Voice → Geo Permissions* Deutschland als Ziel freischalten (sonst schlägt der Anruf an +49 fehl).
- Tunnel-Werkzeug wählen: `cloudflared` (kostenlos, Quick-Tunnel mit wechselnder Adresse) oder `ngrok` (feste Gratis-Domain, bequemer, da die Adresse nicht bei jedem Start neu eingetragen werden muss). Installation per Homebrew durch den Nutzer.
- Twilio-Ausgabelimit im Konto setzen.
- **Fertig, wenn:** SID, Token, Nummern und Tunnel-Programm vorhanden sind. Erst dann geht 3.1 los.

**3.1 – Einstellungen und Schlüssel**
- Abschnitt `telefon` in `DEFAULTS`, Begrenzung/Validierung in `save` (E.164-Muster, `max_minuten` 1–15, Port ≠ 8000/7860), Twilio-Schlüssel getrennt von `ANBIETER` (siehe oben).
- **Fertig, wenn:** `public()` zeigt die Schlüssel nur als gesetzt/Endung, eine ungültige Nummer wird beim Speichern abgelehnt, Test mit Fake-Werten.

**3.2 – Transport austauschbar**
- `voice_agent.pipeline_bauen(transport_fabrik, …)`: WebRTC-Pfad unverändert als Standard, Telefon liefert einen `FastAPIWebsocketTransport` mit `TwilioFrameSerializer` (`stream_sid`, `call_sid` aus der `start`-Nachricht, Auto-Hangup mit Auth-Token).
- Ereignisse `verbunden`/`getrennt` und Begrüßung wie bisher; Sitzungs-ID `tel-<hex8>`.
- **Fertig, wenn:** Browser-Gespräch läuft unverändert (`test_pipeline` ok), und ein Test mit gefälschtem Twilio-WebSocket (µ-law-Rahmen aus einer WAV) bringt Transkript und Antwort-Audio zurück. Ohne Twilio und ohne Kosten prüfbar.

**3.3 – `voice/telefon.py` (Port 7861)**
- `/twiml` mit Signaturprüfung, `/ws` mit Einmal-Token und Ein-Anruf-Sperre, `/status`-Callback; Start/Stopp zusammen mit dem Sprachdienst (`voice_steuerung.py` startet beide, PID-Dateien getrennt).
- **Fertig, wenn:** Test mit lokal berechneter Signatur: gültig → 200 + TwiML, falsch/fehlend → 403; `/ws` ohne oder mit abgelaufenem Token → geschlossen; zweiter paralleler Anruf → abgewiesen.

**3.4 – Anruf auslösen und Tunnel**
- `POST /api/voice/anruf` und `/auflegen` in `voice_steuerung.py`: erzeugt Token, ruft `Calls.create` mit `Url=<tunnel>/twiml`, `StatusCallback`, `timeLimit=max_minuten*60`; speichert die Call-SID für „Auflegen“.
- Beim Ende `DELETE /api/voice/sitzung/<id>` (räumt Session und Bus auf).
- **Fertig, wenn (erster echter Test mit Nutzer):** Handy klingelt, Begrüßung kommt, drei Fragen aus `docs/boss.md` werden richtig beantwortet, Auflegen am Handy und per Knopf räumt auf (Port frei, keine offene Session, Twilio-Anruf `completed`). Trial-Ansage vor dem Gespräch ist zu erwarten; ob dafür eine Taste nötig ist, in der Praxis prüfen.

**3.5 – UI**
- Tab „Sprache“: Knopf „Mich anrufen“ (nur sichtbar, wenn `telefon.bereit`), Zustände Wählen / Verbunden / Aufgelegt, „Auflegen“; der Anruf erscheint über den bestehenden Bus im Verlauf, `kanal: telefon` als Kennzeichnung.
- Einstellungen: Abschnitt „Telefon“ im selben Muster wie „Sprache“ (Nummern, Tunnel-Adresse, Limit, Twilio-Schlüssel; als **extern** gekennzeichnet, mit Hinweis „Twilio (USA)“ und Kostenwarnung).
- **Fertig, wenn:** Anruf per Knopf, Verlauf live sichtbar, kein Schlüssel im Klartext in der UI.

**3.6 – Doku und Messung**
- `voice/README.md` (Abschnitt Telefon: Einrichtung, Tunnel, Sicherheit), `README.md`, `AGENTS.md` (Entscheidungslog), `.env.example` unverändert (Schlüssel kommen aus den Einstellungen).
- Messung für Phase 4 vorbereiten: Kosten und Dauer pro Testanruf notieren.

Aufwand: 3.1 (1 h) → 3.2 (2 h) → 3.3 (2 h) → 3.4 (2 h + Nutzertest) → 3.5 (2 h) → 3.6 (1 h). **Summe etwa 10 h.**

#### Pre-Mortem Telefon
| Risiko | Gegenmittel |
|---|---|
| Tunnel macht Port 7860/8000 öffentlich | Eigener Port 7861 nur mit `/twiml` und `/ws`; Tunnel nur dorthin; Test, dass `/offer` über 7861 nicht existiert |
| Fremder ruft den Webhook auf oder öffnet `/ws` | Signaturprüfung, Einmal-Token mit 60 s Gültigkeit, ein Anruf gleichzeitig |
| Kostenexplosion durch Schleife oder Fehlbedienung | Feste Zielnummer, `timeLimit`, Twilio-Ausgabelimit, Mistral-Limit, 10-s-Sperre zwischen Anrufen |
| Anruf nach Deutschland scheitert | Geo-Permission für DE in 3.0, Fehlergrund aus dem Status-Callback in der UI anzeigen |
| Trial-Ansage / Tastendruck stört | Im Video-Plan berücksichtigen: Browser-Aufnahme oder Konto upgraden |
| Tunnel-Adresse wechselt (cloudflared Quick-Tunnel) | `tunnel_url` ist Einstellung; ngrok mit fester Domain bevorzugen |
| Telefon-STT erkennt Namen/Zahlen schlecht | In 3.4 Testfragen mit Zahlen; ggf. Rückfrage-Satz, Wortliste in Phase 4 |
| Echo/Barge-in anders als im Browser | Telefon hat Echo-Unterdrückung im Netz; `barge_in_min_s` aus den Einstellungen bleibt wirksam |
| Hängender Anruf nach Absturz | Auto-Hangup über Serializer, `timeLimit` als Netz, Aufräumen beim Dienststopp |
| Datenschutz: Twilio = USA, Gesprächsaudio verlässt die EU | Hinweis in UI und README; nur eigene Nummer, nur Demo; für Produktivbetrieb deutscher SIP-Anbieter (Pipecat unterstützt auch Telnyx/Plivo, das Muster bleibt gleich) |

#### Entscheidungen, die der Nutzer treffen muss
1. Twilio bleibt (Plan) oder anderer Anbieter?
2. Tunnel: ngrok (feste Gratis-Domain) oder cloudflared?
3. Freigabe für die Änderung an `einstellungen.public()` (Schlüsselliste erweitern) – berührt keinen Pipeline-Kern.
4. Eingehende Anrufe (Nummer kaufen, Monatskosten) bewusst **nicht** in Phase 3 – einverstanden?

### Phase 4 – Qualität und Wirkung (Freigabe nötig, wo markiert)
- Latenz messen pro Stufe (STT-Ende → erster Token → erster Ton) mit Pipecat-Metriken. Ausgabe als Tabelle ins Log und in `voice/README.md`.
- *(Freigabe)* Voice-Persona: optionales Feld `kanal: "telefon"` in `/api/chat`, damit `boss_core` kurze, sprechbare Sätze erzeugt. Danach Prüfstand `tests/pruefstand_antworten.py` laufen lassen.
- Ja/Nein-Rückfragen (`wartet_auf_ja_nein`) per Sprache beantwortbar machen
- `voice/README.md`: Architekturdiagramm, Latenztabelle, Kosten pro Minute, Datenschutz (EU-Stack, keine Aufzeichnung, KI-Hinweis; Twilio = USA, für den Produktivbetrieb ein deutscher SIP-Anbieter)
- README-Abschnitt **„Warum dieser Stack?“** (Begründung der Technikwahl, vom Nutzer gewünscht):
  - EU-Stack mit einem Anbieter (Mistral: STT, LLM, TTS), DSGVO-tauglich, TTS etwa ein Sechstel des Preises von ElevenLabs. Genau das Argument für deutsche Mittelständler.
  - TTS ist austauschbar: „ElevenLabs als Premium-Option per Konfiguration“. Dafür die TTS hinter eine schmale Schnittstelle legen und den Anbieter per `.env` (`TTS_ANBIETER=mistral|elevenlabs`) wählen.
  - Ehrlich bleiben: In unabhängigen Ranglisten liegt ElevenLabs bei der Klangqualität vorn, Mistral bei Preis und Datenschutz.

### Phase 5 – Demo-Paket (Nutzer)
- 15 gute Einträge in `docs/boss.md` (Inhalt nur vom Nutzer)
- 2-Minuten-Video: Anruf und Browser-Ansicht, Info-Ansicht des RAG daneben
- GitHub-README oben mit Video-Link

## Risiken (Pre-Mortem)
| Risiko | Gegenmittel |
|---|---|
| Gesamtlatenz > 2 s | Füllsatz, schnelles API-LLM, TTS als PCM, Umformulieren-Schleife für Voice ggf. abschalten |
| `token_reset` führt zu falsch Gesagtem | Puffern bis `fertig` (Phase 1) |
| Twilio-Testhinweis stört das Video | Video im Browser aufnehmen oder Konto upgraden |
| Kein Mistral-Service in Pipecat | eigener Adapter (Phase 2) |
| Budget (10 €) | Kosten pro Anruf loggen; Schätzung: < 0,20 $ pro 10 Minuten |
