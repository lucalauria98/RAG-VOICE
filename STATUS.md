# Stand (2026-12-07)
- Funktioniert: Start per Doppelklick über `Frag den Boss.command`. Weboberfläche, LangGraph-Pipeline, hybride Suche, Reranking lokal/LLM, alle Anbieter, inkrementelles Einlesen. Ollama mit `bge-m3` und `gemma3:12b` läuft beim Nutzer.
- Behoben (Screenshot-Fehlerbild): Folgefragen wie „Und am samstag ?“ werden umgeschrieben. Sonntag-Regel wird nicht mehr auf Samstag übertragen. Quellen werden fortlaufend ab [1] nummeriert.
- Voice Agent: Phase 0 (Gerüst) und Phase 1 (RagBruecke) fertig und committet. `voice/rag_bruecke.py`: Textbereinigung (`[n]`, Markdown), Satztrennung, Puffern bis `fertig`, Fehler/Timeout 20 s → „Da ist gerade etwas schiefgelaufen …“, Pipecat-`RagBruecke` (Füllsatz nach 700 ms, Barge-in bricht Anfrage ab, `DELETE` beim Aufräumen). `.venv/bin/python -m voice.test_bruecke` besteht gegen den echten Server (5 Fragen, ~1–3 s warm). Pipecat 1.18.0 in `.venv` installiert, in `voice/requirements.txt` eingetragen. Plan: `docs/voice_plan.md`
- Voice Phase 2 umgesetzt, aber noch nicht im Browser gehört: `voice/voice_agent.py` (Pipecat-Runner, SmallWebRTC, Silero-VAD via `VADProcessor`, `MistralSTTService`, `RagBruecke`, `MistralTTSService`; Begrüßung mit KI-Hinweis, Aufwärmen, Barge-in in `RagBruecke`, Zeitlog, `FehlerWaechter` für 402/429 → `notfall_*.pcm` + `EndFrame`, `STIMME_KLONEN` reserviert). `voice/test_pipeline.py` besteht mit echten Diensten (Frage gesprochen → Transkript korrekt → 9 s Antwort-Audio). Ungeprüft: echter Browser-Lauf, Barge-in, Zeitlog-Zeile (braucht Ausgabe-Transport), 402/429-Pfad (Erkennung per Textsuche im `ErrorFrame`). Stimmproben (66 WAVs, Modell `voxtral-mini-tts-3`; `-2603` kennt „Heidi“ nicht) liegen in `voice/stimmproben/`.
- Voice Phase 2b (eine App, Plan in `docs/voice_plan.md`, schlanke Variante 2b.0–2b.5 + 2b.7, 2b.6 später): **2b.0 und 2b.1 erledigt** (2b.1: Abschnitt `"stimme"` in `einstellungen.DEFAULTS`, neu `voice/sprachdienste.py` mit `konfig()/pruefen()/stt()/tts()`; `voice_agent.py`, `rag_bruecke.py`, `test_pipeline.py` lesen Sätze, Zeiten, Modell, Stimme, Key daraus bei jeder Verbindung; Key über `einstellungen.api_key("mistral")`, `voice/.env` bleibt Fallback; Notfall-PCM heißt jetzt `notfall_<stimme>_<satzhash>.pcm`; geprüft: `test_bruecke` ok, `test_pipeline` ok, geänderter Füllsatz greift ohne Neustart, Key nicht in `einstellungen.public()`) – Key aus der Historie entfernt (nie gepusht); Key nicht rotiert, Ausgabelimit gesetzt; per `git filter-repo` entfernt (`git log --all -S"mstrl_"` leer, `gitleaks git --redact`: keine Funde), globaler Hook lehnt Fake-Key ab, `.github/workflows/gitleaks.yml` angelegt. Historie neu geschrieben → alle Commit-Hashes neu; `origin` wieder gesetzt, nichts gepusht (9 Commits vor `origin/main`). Sicherung der alten Historie (enthält den Key): Scratchpad `vorher.bundle`, kann gelöscht werden.
- In Arbeit: nichts. RAG-Thema „Freitag“ wartet auf Entscheidung des Nutzers (s. u.)

# Woran gerade gearbeitet wird
Nutzer fragt „wann kann ich freitags nachhause gehen ?“ → „nichts hinterlegt“. Ursachen:
1. Daten: Kernarbeitszeit 8–20 Uhr steht in `docs/boss.md` nur unter „Gilt die Regelung auch am Sonntag?“ und „Wann darf ich am Samstag nach Hause gehen?“ – gilt für das System nur für diese Tage.
2. Semantik: „Kernarbeitszeit 8–20“ beantwortet für das Modell nicht „wann darf ich gehen“ (auch ohne `CHECK`).
3. Prompt-Grenze: `CHECK` in `boss_core.py` enthält das Beispiel „Quelle Montag, Frage Freitag → zählt nicht“. gemma3:12b wendet es wörtlich an und lehnt Freitag auch bei „Montag bis Samstag“ ab. Sechs Varianten getestet (C1–C6, Skripte nur im Scratchpad): Jede ohne dieses Beispiel überträgt dafür Regeln auf falsche Tage (z. B. Dienstag-Regel für Samstag). Zurückgesetzt auf diese Fassung, weil „nichts hinterlegt“ sicherer ist als eine falsche Antwort.
Prüfstand `tests/pruefstand_antworten.py`: Fälle 3a, 5, 5b als „(bekannt)“ markiert.

# Exakter nächster Schritt
Voice Phase 2b, Schritt **2b.2** (eigener Dienst `voice/dienst.py` statt Pipecat-Runner, siehe `docs/voice_plan.md`). Entscheidungen: Tab „Sprache“, Key aus den Einstellungen, Origin-Prüfung und Token bleiben. Offen: Der Nutzer hat im Browser noch nicht bestätigt, dass die Stimme hörbar ist (Phase-2-Test).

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
- Voice: Kaltstart des RAG (Modell/Reranker laden) dauert länger als das 20-s-Timeout → erster Anruf kann den Fehlersatz bekommen. Vor Demos Server mit einer Frage aufwärmen; `ja/nein`-Rückfrage per Sprache in Phase 4 noch nicht mit echtem Fall getestet (kein Fall in `boss.md` gefunden)
- Streaming zeigt kurz die ursprüngliche Quellennummer, die fertige Antwort dann [1]
- `docs/boss.md`, `docs/boss_varianten.json`: Nutzer-Einträge (Sonntag, Samstag) – nicht angefasst, nicht committet. Offene Frage des Nutzers „wann kann ich freitags nachhause gehen ?“ liegt in `data/offene_fragen.jsonl`

# Wissensbasis (2026-12-07)
- `docs/boss.md`: 106 Beispiel-Einträge angehängt (Arbeitszeit, Urlaub/Krank, Homeoffice/Büro, Kunden, Angebote/Rechnungen/Spesen, IT/Datenschutz, Meetings, Personal, Sicherheit). Deine 20 Einträge unverändert. Alle Zahlen und Regeln darin sind ERFUNDENE Beispielwerte (z. B. 30 Urlaubstage, Weihnachtsgeld, Freigabe ab 5.000 €) – Nutzer muss sie prüfen und anpassen. Rückgängig: Commit „Wissensbasis: 106 Beispiel-Einträge“ revertieren.
- Eingelesen (126 Einträge, 756 Vektoren). Freitag-Frage wird jetzt über den allgemeinen Eintrag „Wann kann ich Feierabend machen?“ beantwortet. Beim Test landeten „Mars“ und „Mitarbeiter“ in `data/offene_fragen.jsonl`.
- Bekannt: „Wie rechne ich Reisekosten ab?“ trifft den Reisekosten-Eintrag statt „Wie reiche ich Spesen ein?“.

# Voice: Beobachtungen aus dem ersten Browser-Test (2026-12-07)
- Ursache „nichts zu hören“: `MISTRAL_VOICE_ID` war der Dateiname der Hörprobe → behoben (Auflösung Name/ID/Dateiname).
- Frage „Wann kann ich am Freitag Feierabend machen?“ → „nichts hinterlegt“: bekannte Datenlücke (nur Sonntag/Samstag/Dienstag in `boss.md`), Nutzer ergänzt allgemeinen Eintrag.
- Zerteilte Transkripte erzeugten zwei Antworten → `RagBruecke` fügt zusammen, solange noch nicht geantwortet wird.
- „Letztes Wort fehlt manchmal“: nicht in der TTS (Streaming vollständig, per Rücktranskription geprüft) und nicht in der Pipeline bis zum Ausgabe-Transport (`test_pipeline.py` vergleicht Gesprochen/Soll). Verdacht: Barge-in durch Echo oder Transport/Browser. Die Log-Zeile „Barge-in: …“ zeigt, ob es das ist. Mit Kopfhörern testen.

# Letzte Änderung
2026-12-07 – einstellungen.py, voice/sprachdienste.py, voice/voice_agent.py, voice/rag_bruecke.py, voice/test_pipeline.py, STATUS.md – Schritt 2b.1: Voice liest Einstellungen „stimme“
