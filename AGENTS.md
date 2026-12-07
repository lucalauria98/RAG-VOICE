# Projekt
Frag den Boss – RAG für Firmenwissen. Mitarbeiter fragen, das System antwortet aus der Wissensbasis des Chefs (`docs/boss.md`) und aus eingebundenen Dokumenten/Ordnern, mit Quellenangabe. Unbeantwortetes wird ohne Namen notiert und vom Chef nachgepflegt. Standard ist komplett lokal (Ollama), externe Anbieter (Venice u. a.) sind optional.

# Struktur
- `Frag den Boss.command` – Start per Doppelklick (startet ggf. Ollama, dann Server, öffnet Browser; läuft die App schon, nur Browser)
- `server.py` – FastAPI, alle `/api/*`-Endpunkte, NDJSON-Streaming, Vektorkarte (t-SNE)
- `graph.py` – LangGraph-Pipeline: eingang → kontext → suchen → ranken → bewerten → antworten/umformulieren/rueckfrage/notieren; `Session` pro Chat
- `suche.py` – ChromaDB, BM25, Reciprocal Rank Fusion, Reranking (Cross-Encoder/LLM), Zonen
- `ingest.py` – Einlesen (FAQ + Dokumente, inkrementell), Quellenverwaltung, Uploads
- `dokumente.py` – Loader (PDF, DOCX, HTML, CSV, MD, TXT) und Chunking
- `anbieter.py` – LLM/Embedder für Ollama und OpenAI-kompatible APIs
- `einstellungen.py` – Defaults, Anbieterliste, Laden/Speichern von `data/einstellungen.json`
- `boss_core.py` – Prompts, Folgefrage, Umformulieren, Antwort-Stream, offene Fragen
- `antworten.py`, `chat.py` – Terminal-Werkzeuge
- `tests/pruefstand_antworten.py` – Prüfstand mit echtem LLM (braucht Ollama): Folgefragen, Antwort-Treue, Quellennummern
- `ui/` – Oberfläche ohne Framework (`index.html`, `style.css`, `app.js`, `sprache.js` für den Tab „Sprache“)
- `voice_steuerung.py` – APIRouter `/api/voice/*`: Start/Stopp des Sprachdienstes, Stimmen, Hörprobe, WebRTC-Proxy, Ereignis-Bus (SSE)
- `voice_telefon.py` – APIRouter: Anruf auslösen/beenden (`/api/voice/anruf`, `/auflegen`, `/telefon`)
- `voice/` – Sprachdienst als eigener Prozess (`dienst.py`, Pipecat-Pipeline, `rag_bruecke.py`, `sprachdienste.py`), Details in `voice/README.md`, Plan in `docs/voice_plan.md`
- `docs/boss.md` – Wissensbasis, `docs/boss_varianten.json` – Varianten-Cache
- `data/` – Laufzeitdaten, nicht im Git (Chroma, Index, Einstellungen mit API-Keys, Uploads, Reranker-Modelle)

# Konventionen
- Sprache/Frameworks: Python 3.14 (.venv), FastAPI, LangGraph, ChromaDB; UI in Vanilla-JS, keine externen Ressourcen (CDN, Fonts)
- Starten per Doppelklick auf `Frag den Boss.command` oder nur über die `.venv`: `source .venv/bin/activate && python server.py` bzw. `.venv/bin/python …`. Systemweit gibt es kein `python`/`pip`, und Homebrew-`pip3` blockiert Installationen (PEP 668).
- Stil: Bezeichner und Texte auf Deutsch; Relevanz immer 0–1, höher = besser
- Prompt-Änderungen in `boss_core.py` immer mit `.venv/bin/python tests/pruefstand_antworten.py` prüfen (jeder Fall 3×, gemma3:12b schwankt)
- NICHT tun: API-Keys im Klartext an die UI geben; externe Anbieter ohne „extern“-Kennzeichnung anzeigen; FAQ-Einträge des Nutzers in `docs/boss.md` ungefragt ändern

# Entscheidungslog
- 2026-12-04: LangGraph statt eigener Session-Logik – Ablauf sichtbar, Checkpointer für Verlauf
- 2026-12-04: Hybride Suche (Vektor + BM25 + RRF) als Standard – findet Namen/Nummern/Komposita
- 2026-12-04: Cross-Encoder `BAAI/bge-reranker-v2-m3-int8` über fastembed, Kalibrierung sigmoid((logit+5)/2) – lokal, ohne PyTorch
- 2026-12-04: Reranker bewertet nach dem Umformulieren alle Fassungen, die beste zählt – sonst bringen Umformulierungen mit Reranker nichts
- 2026-12-04: Info-Ansicht standardmäßig aus, in Einstellungen schaltbar – Wunsch des Nutzers
- 2026-12-06: Nachrichten, die mit „und/aber/oder/auch/was ist mit …“ beginnen, gelten fest als Folgefrage und werden nur mit der letzten Frage zusammengefügt (ohne Verlauf) – gemma3:12b entscheidet „Folgefrage ja/nein“ sonst zufällig
- 2026-12-06: Prüfregel `CHECK` steht im Antwort-Prompt direkt hinter der Frage und nennt beide Richtungen (nicht auf anderen Fall, nicht auf alle Fälle übertragen) in einem Satz – getrennte Regeln hält gemma3:12b nicht gleichzeitig ein
- 2026-12-06: gemma3:12b wendet Beispiele in Prompts wörtlich an („Quelle Montag, Frage Freitag → zählt nicht“ lässt Freitag-Fragen scheitern). Ohne Wochentag-Beispiel überträgt es dafür Regeln auf falsche Tage. Bei Zielkonflikt gilt: lieber „nichts hinterlegt“ als eine falsche Antwort
- 2026-12-06: Allgemeine Regeln gehören in einen allgemeinen FAQ-Eintrag. Eine Aussage unter einer tagbezogenen Frage (z. B. „Wann darf ich am Samstag …?“) gilt für das System nur für diesen Tag
- 2026-12-06: Zitierte Quellen werden vor der Ausgabe fortlaufend ab [1] nummeriert (`renumber`)
- 2026-12-07: Sprachdienst ist ein eigener Prozess (127.0.0.1:7860), die UI spricht nur mit Port 8000 (Proxy, kein CORS). Text und Quellen laufen über einen Ereignis-Bus im RAG-Server (SSE), nicht über einen WebRTC-Datenkanal. Einstellungen im Abschnitt `stimme`, Mistral-Key über `einstellungen.api_key("mistral")`, `voice/.env` nur Fallback
- 2026-12-07: Schreibende `/api/voice/*`-Endpunkte prüfen Origin und Host; Dienst→Server braucht `X-Voice-Token`. STATUS.md liegt lokal (nicht im Git)

- 2026-12-07: Telefon (Twilio-Dial-out) läuft über einen eigenen Port 7861 im Prozess des Sprachdienstes; nur er geht durch den Tunnel (ngrok), `/offer` und der RAG-Server nie. Angerufen wird nur die Nummer aus den Einstellungen; Webhook mit Twilio-Signatur, Media-Stream mit Einmal-Token, Anrufzustand in `data/telefon_anruf.json`, kein Twilio-SDK (`httpx`). Schlüssel `twilio_sid`/`twilio_token` über `einstellungen.EXTRA_SCHLUESSEL`, nicht in `ANBIETER`

# Arbeitsregeln für Agenten (jedes Tool)
1. Zu Sessionbeginn AGENTS.md und STATUS.md lesen, danach in einem Satz bestätigen, wo du einsetzt.
2. Diese Datei strikt befolgen. Widerspricht ein Auftrag ihr, nachfragen statt raten.
3. Nach jedem abgeschlossenen Teilschritt STATUS.md aktualisieren. Überschreiben, nicht anhängen.
4. Dauerhafte Erkenntnisse kommen hierher, Temporäres in STATUS.md.
5. Wenn der Nutzer „handoff“ schreibt: vollständige Übergabe in STATUS.md schreiben (siehe dort), bei einem Git-Repo committen und dann „Handoff gespeichert“ antworten.
6. Auf Deutsch kommunizieren.
