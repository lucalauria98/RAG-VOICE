# Stand (2026-12-07)
- Funktioniert: Start per Doppelklick über `Frag den Boss.command`. Weboberfläche, LangGraph-Pipeline, hybride Suche, Reranking lokal/LLM, alle Anbieter, inkrementelles Einlesen. Ollama mit `bge-m3` und `gemma3:12b` läuft beim Nutzer.
- Behoben (Screenshot-Fehlerbild): Folgefragen wie „Und am samstag ?“ werden umgeschrieben. Sonntag-Regel wird nicht mehr auf Samstag übertragen. Quellen werden fortlaufend ab [1] nummeriert.
- Voice Agent: Phase 0 (Gerüst) und Phase 1 (RagBruecke) fertig und committet. `voice/rag_bruecke.py`: Textbereinigung (`[n]`, Markdown), Satztrennung, Puffern bis `fertig`, Fehler/Timeout 20 s → „Da ist gerade etwas schiefgelaufen …“, Pipecat-`RagBruecke` (Füllsatz nach 700 ms, Barge-in bricht Anfrage ab, `DELETE` beim Aufräumen). `.venv/bin/python -m voice.test_bruecke` besteht gegen den echten Server (5 Fragen, ~1–3 s warm). Pipecat 1.18.0 in `.venv` installiert, in `voice/requirements.txt` eingetragen. Plan: `docs/voice_plan.md`
- Voice Phase 2 begonnen, blockiert: Mistral antwortet auf TTS mit 402 `billing_no_api_budget_configured` (Konto ohne API-Budget). Fertig: `voice/stimmproben.py` (listet Stimmen, nur deutsche, bricht bei 402/429 ab), Pipecat-Extras `mistral,silero,webrtc` installiert (fertige `MistralSTTService`/`MistralTTSService` vorhanden). Gefunden: von 66 Stimmen ist nur „Heidi“ (`01a0f318-4ae8-7446-a3e4-45aa092940b2`) als `de` markiert.
- In Arbeit: nichts. RAG-Thema „Freitag“ wartet auf Entscheidung des Nutzers (s. u.)

# Woran gerade gearbeitet wird
Nutzer fragt „wann kann ich freitags nachhause gehen ?“ → „nichts hinterlegt“. Ursachen:
1. Daten: Kernarbeitszeit 8–20 Uhr steht in `docs/boss.md` nur unter „Gilt die Regelung auch am Sonntag?“ und „Wann darf ich am Samstag nach Hause gehen?“ – gilt für das System nur für diese Tage.
2. Semantik: „Kernarbeitszeit 8–20“ beantwortet für das Modell nicht „wann darf ich gehen“ (auch ohne `CHECK`).
3. Prompt-Grenze: `CHECK` in `boss_core.py` enthält das Beispiel „Quelle Montag, Frage Freitag → zählt nicht“. gemma3:12b wendet es wörtlich an und lehnt Freitag auch bei „Montag bis Samstag“ ab. Sechs Varianten getestet (C1–C6, Skripte nur im Scratchpad): Jede ohne dieses Beispiel überträgt dafür Regeln auf falsche Tage (z. B. Dienstag-Regel für Samstag). Zurückgesetzt auf diese Fassung, weil „nichts hinterlegt“ sicherer ist als eine falsche Antwort.
Prüfstand `tests/pruefstand_antworten.py`: Fälle 3a, 5, 5b als „(bekannt)“ markiert.

# Exakter nächster Schritt
Voice Phase 2: Nutzer richtet in der Mistral-Konsole Abrechnung/API-Budget ein. Dann `.venv/bin/python -m voice.stimmproben` (WAVs in `voice/stimmproben/`), Nutzer wählt, `MISTRAL_VOICE_ID` in `voice/.env`. Danach Pipeline in `voice/voice_agent.py` bauen: SmallWebRTC → Silero-VAD → `MistralSTTService` → `RagBruecke` → `MistralTTSService` (24 kHz PCM), Barge-in, Begrüßung mit KI-Hinweis, Aufwärmen mit Dummy-Frage an `/api/chat`, Log pro Antwort (STT-Ende → fertig → erster Ton, ms), bei 402/429 gespeicherten Satz abspielen und beenden, `STIMME_KLONEN=false` in `.env.example` (Klonen später über `ref_audio`). In `RagBruecke` Sätze mit `LLMFullResponseStartFrame`/`EndFrame` einrahmen, sonst hält die TTS-Aggregation den letzten Satz evtl. zurück.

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

# Letzte Änderung
2026-12-07 – voice/stimmproben.py, .gitignore (`.venv/` doppelt entfernt, `voice/stimmproben/`), STATUS.md – Phase 2 Teil 1, wegen 402 angehalten
