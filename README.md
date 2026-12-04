# Frag den Boss – lokales RAG für Firmenwissen

Mitarbeiter stellen Fragen wie „Darf ich Kunden duzen?“ – die KI antwortet aus der Wissensbasis des Chefs.
**Komplett lokal:** Ollama für LLM und Embeddings, ChromaDB als Vektordatenbank. Keine Cloud, kein Byte verlässt den Rechner.

> Problem: Der Chef beantwortet jeden Tag dieselben Fragen. Lösung: Er schreibt sie einmal auf, das System beantwortet sie – und meldet, was noch fehlt.

## Was es besser macht als „Dokument rein, Antwort raus“

| Baustein | Was passiert | Datei |
|---|---|---|
| **Frage-Varianten beim Einlesen** | Pro Eintrag erzeugt das LLM 5 umgangssprachliche Varianten. Jede wird als eigener Vektor gespeichert, zeigt aber auf denselben Originaltext → findet auch „Muss ich dich anrufen?“ statt „Wann soll ich dich direkt anrufen?“ | `ingest.py` |
| **Folgefragen verstehen** | „Und wie läuft das ab?“ wird mit den letzten 3 Gesprächsrunden zu einer eigenständigen Frage umgeschrieben | `boss_core.condense` |
| **Query-Rewriting bei Unsicherheit** | Ist der beste Treffer zu weit weg, wird die Frage 3× umformuliert und erneut gesucht | `boss_core.rewrite` |
| **Kalibrierte Schwellen statt Raten** | Kosinus-Abstand ≤ 0,42 → Antwort · ≤ 0,55 → Rückfrage „Meinst du …? (ja/nein)“ · darüber → „Dazu habe ich nichts hinterlegt“ | `boss_core.Session` |
| **Keine Halluzinationen** | Das LLM darf nur aus den mitgegebenen Einträgen antworten; strukturierte Ausgaben per JSON-Schema | `boss_core` |
| **Lernschleife für den Chef** | Unbeantwortete Fragen werden (ohne Namen) notiert, per Embedding gruppiert, vom Chef beantwortet und automatisch in die Wissensbasis übernommen | `antworten.py` |

## Ablauf

```mermaid
flowchart LR
    F[Frage] --> C{Folgefrage?}
    C -- ja --> K[Umschreiben mit Verlauf]
    C -- nein --> S
    K --> S[Vektorsuche ChromaDB]
    S --> D{Abstand}
    D -- "≤ 0,42" --> A[Antwort aus Wissensbasis]
    D -- "unsicher" --> R[3 Umformulierungen, neu suchen]
    R --> D2{Abstand}
    D2 -- "≤ 0,42" --> A
    D2 -- "≤ 0,55" --> M["Meinst du …?"]
    D2 -- "> 0,55" --> N[Offene Frage notieren]
    N --> B[Chef beantwortet → Wissensbasis wächst]
```

## Beispiel

```
Du:   darf ich die kunden eigentlich duzen?
Boss: Nur wenn der Kunde zuerst duzt. Im Zweifel siezen.
```

## Starten

Voraussetzung: [Ollama](https://ollama.com) läuft lokal.

```bash
ollama pull bge-m3        # Embeddings
ollama pull gemma3:12b    # LLM (in config.py änderbar)
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python ingest.py      # Wissensbasis einlesen
python chat.py        # Mitarbeiter-Chat im Terminal
python antworten.py   # Chef: offene Fragen beantworten
```

Die Wissensbasis ist eine einfache Markdown-Datei: jede `## Frage` mit der Antwort darunter (`docs/boss.md`, enthält Beispieldaten).

## Stack

Python · Ollama (gemma3, bge-m3) · ChromaDB · Kosinus-Ähnlichkeit · JSON-Schema-Ausgaben

## Status & nächste Schritte

- ✅ Terminal-Chat, Lernschleife, Varianten-Cache
- ⏳ Web- bzw. Messenger-Oberfläche (eine `Session` pro Chat ist schon vorbereitet)
- ⏳ Quellenangabe in jeder Antwort
- ⏳ Evaluations-Set mit Testfragen zur Schwellen-Kalibrierung
