# Bauplan: Voice Agent für „Frag den Boss“

> Planung: Opus · Umsetzung: Sonnet (Claude Code) · Stand: 2026-12-07
> Ziel: Arbeitsprobe für eine Bewerbung bei einem KI-Automatisierungsunternehmen. Ein Telefon- bzw. Browser-Agent beantwortet Fragen per Sprache aus dem bestehenden RAG, mit der Stimme des Nutzers.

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

### Phase 3 – Telefon (Twilio Dial-out)
- Nach dem offiziellen Pipecat-Beispiel `twilio-chatbot/outbound` (pipecat-examples)
- Endpunkt `POST /anrufen` → Twilio ruft die Nummer aus `.env` (`ZIEL_NUMMER`) an → Media-Stream-WebSocket → dieselbe Pipeline wie in Phase 2 (Transport austauschbar halten)
- Lokal per ngrok- oder cloudflared-Tunnel
- Beim Auflegen `DELETE /api/chat/<anruf_id>`
- **Fertig, wenn:** Das Handy klingelt, eine Frage wird korrekt aus dem RAG beantwortet und Auflegen räumt auf.

### Phase 4 – Qualität und Wirkung (Freigabe nötig, wo markiert)
- Latenz messen pro Stufe (STT-Ende → erster Token → erster Ton) mit Pipecat-Metriken. Ausgabe als Tabelle ins Log und in `voice/README.md`.
- *(Freigabe)* Voice-Persona: optionales Feld `kanal: "telefon"` in `/api/chat`, damit `boss_core` kurze, sprechbare Sätze erzeugt. Danach Prüfstand `tests/pruefstand_antworten.py` laufen lassen.
- Ja/Nein-Rückfragen (`wartet_auf_ja_nein`) per Sprache beantwortbar machen
- `voice/README.md`: Architekturdiagramm, Latenztabelle, Kosten pro Minute, Datenschutz (EU-Stack, keine Aufzeichnung, KI-Hinweis; Twilio = USA, für den Produktivbetrieb ein deutscher SIP-Anbieter)

### Phase 5 – Bewerbungspaket (Nutzer)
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
