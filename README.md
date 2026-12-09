# RAGVOICE – Firmenwissen zum Fragen und Anrufen (In Bearbeitung)

**RAGVOICE** beantwortet Fragen von Mitarbeitern aus dem Wissen der Firma, per **Text oder Sprache**. Jede Antwort nennt ihre Quelle. Was das System nicht weiß, erfindet es nicht, sondern notiert es für den Chef.

> **Problem:** Der Chef beantwortet jeden Tag dieselben Fragen („Wie beantrage ich Urlaub?“, „Wann kann ich Feierabend machen?“).
> **Lösung:** Er schreibt sie einmal auf oder legt seine Dokumente dazu. RAGVOICE beantwortet sie im Chat oder am Mikrofon und meldet, was noch fehlt.

Die Demo-Firma heißt „Frag den Boss“. Alle Beispielregeln in `docs/boss.md` sind erfunden.

## So funktioniert es

```mermaid
flowchart LR
    T["⌨️ Frage tippen"] --> F
    M["🎙️ Frage sprechen"] --> STT["Sprache → Text<br>(Mistral Voxtral)"] --> F
    F["Frage"] --> S["Suchen im Firmenwissen<br>Bedeutung + Stichwörter"]
    S --> R["Treffer bewerten<br>(Reranker)"]
    R --> E{"Passt ein Treffer?"}
    E -- "ja" --> A["Antwort mit Quelle [1]"]
    E -- "unsicher" --> U["Frage umformulieren,<br>nochmal suchen"] --> S
    E -- "nein" --> N["„Dazu habe ich nichts hinterlegt“<br>+ offene Frage notieren"]
    A --> TXT["💬 Antwort im Chat"]
    A --> TTS["Text → Sprache<br>(Mistral Voxtral)"] --> L["🔊 Antwort hören"]
    N --> C["👔 Chef ergänzt das Wissen"] --> S
```

**In drei Sätzen:**
1. Die Frage wird im Firmenwissen gesucht, nach Bedeutung (Vektoren) und nach Stichwörtern (BM25).
2. Ein Sprachmodell formuliert die Antwort **nur aus den gefundenen Quellen** und zitiert sie.
3. Bei Sprache wandelt der Voice Agent die Frage vorher in Text um und liest die Antwort danach mit einer KI-Stimme vor.

## Was es kann

| Funktion | Kurz erklärt |
|---|---|
| Chat mit Quellen | Antworten mit [1], [2] und einem Klick zum Originalabschnitt |
| Voice Agent | Fragen per Mikrofon stellen, Antwort hören, unterbrechen jederzeit möglich |
| Dokumente | PDF, Word, Markdown, Text, HTML, CSV, einzeln oder als ganzer Ordner |
| Keine Halluzinationen | ohne passende Quelle keine Antwort, sondern eine Notiz für den Chef |
| Lernschleife | offene Fragen sammeln, beantworten, ins Wissen übernehmen |
| Lokal oder Cloud | Standard komplett lokal (Ollama); Mistral, Venice, OpenAI u. a. umschaltbar |

## Technik in einer Zeile pro Baustein

| Baustein | Werkzeug |
|---|---|
| Oberfläche | FastAPI + Vanilla-JS (keine externen Ressourcen) |
| Ablauf | LangGraph (suchen → bewerten → antworten / umformulieren / notieren) |
| Suche | ChromaDB + BM25, zusammengeführt per Reciprocal Rank Fusion |
| Reranking | Cross-Encoder bge-reranker-v2-m3, lokal |
| Voice | Pipecat + Mistral Voxtral (STT und TTS), EU-Anbieter |
| Sicherheit | Keys nie im Git: gitleaks als Pre-Commit-Hook und in der CI |

Details zur Architektur und zu den Entscheidungen stehen in [docs/technik.md](docs/technik.md).

## Starten

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
ollama pull bge-m3 && ollama pull gemma3:12b   # nur für den lokalen Betrieb
python server.py                               # → http://localhost:8000
```
Auf dem Mac reicht danach ein Doppelklick auf `Frag den Boss.command`.

### Sprache
Im Tab „Sprache“ sprichst du mit dem Boss. Der Sprachdienst startet mit der App (Einstellung `stimme.dienst.autostart`)
oder per Knopf im Tab. Dafür braucht es einen Mistral-API-Key (Einstellungen oder `MISTRAL_API_KEY`) und eine gewählte Stimme.
Telefon: Die App kann dich auf dem Handy anrufen (Einstellungen → Telefon; braucht ein Twilio-Konto und einen ngrok-Tunnel).
Details, Einrichtung, Architektur und Sicherheit: [voice/README.md](voice/README.md).

## Datenschutz

- Standardmäßig verlässt nichts den Rechner.
- Externe Anbieter sind in der Oberfläche als „extern“ markiert.
- Der Voice Agent nutzt Mistral (EU); am Telefon läuft das Audio zusätzlich über Twilio (USA), nimmt nichts auf und sagt zu Beginn, dass eine KI spricht.

## Stand

✅ Chat-RAG · ✅ Voice im Browser · ✅ alles in einer App (Tab „Sprache“) · ✅ Telefon (Twilio, Handy anrufen lassen)
