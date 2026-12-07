# Frag den Boss – RAG für Firmenwissen

Mitarbeiter stellen Fragen wie „Darf ich Kunden duzen?“. Die KI antwortet aus der Wissensbasis des Chefs und aus Firmendokumenten (Handbücher, Richtlinien, PDFs), jeweils mit Quellenangabe.
**Standardmäßig komplett lokal:** Ollama für LLM und Embeddings, ChromaDB als Vektordatenbank, Reranking per lokalem Cross-Encoder. Wer will, schaltet in den Einstellungen auf Venice, OpenAI, OpenRouter, Mistral, Groq, LM Studio oder einen eigenen OpenAI-kompatiblen Server um.

> Problem: Der Chef beantwortet jeden Tag dieselben Fragen. Lösung: Er schreibt sie einmal auf oder legt seine Dokumente dazu, das System beantwortet sie und meldet, was noch fehlt.

## Was es besser macht als „Dokument rein, Antwort raus“

| Baustein | Was passiert | Datei |
|---|---|---|
| **Pipeline als LangGraph** | Folgefrage → Suche → Ranking → Entscheidung → Antwort, Rückfrage oder Notiz. Jeder Knoten meldet sich live an die Oberfläche; der Gesprächsverlauf liegt pro Chat im Checkpointer. | `graph.py` |
| **Hybride Suche** | Vektorsuche (Bedeutung) plus BM25-Stichwortsuche (Namen, Nummern, Fachbegriffe; mit deutschen Wortstämmen und Komposita wie „Kilometergeld“), zusammengeführt per Reciprocal Rank Fusion | `suche.py` |
| **Reranking** | Ein Cross-Encoder (bge-reranker-v2-m3, lokal über ONNX) oder das Sprachmodell bewertet die Kandidaten neu. Nach dem Umformulieren zählt die beste Fassung der Frage. | `suche.rerank` |
| **Frage-Varianten beim Einlesen** | Pro FAQ-Eintrag erzeugt das LLM 5 umgangssprachliche Varianten, jede ein eigener Vektor, der auf denselben Eintrag zeigt | `ingest.py` |
| **Dokumente und Ordner** | PDF, Word, Markdown, Text, HTML, CSV; zerlegt in Abschnitte entlang der Überschriften, jeder Abschnitt mit Kontext-Titel („Reisekosten.pdf · S. 1“). Eingelesen wird inkrementell: nur neue und geänderte Dateien. | `dokumente.py`, `ingest.py` |
| **Folgefragen verstehen** | „Und wie läuft das ab?“ wird mit den letzten 3 Gesprächsrunden zu einer eigenständigen Frage | `boss_core.condense` |
| **Korrigieren statt raten** | Unsicherer Treffer → 3 Umformulierungen, neu suchen. Steht die Antwort nicht in den Quellen → Rückfrage „Meinst du …?“ zu einem nahen FAQ-Eintrag oder als offene Frage notieren | `graph.py` |
| **Keine Halluzinationen** | Das LLM bekommt nur nummerierte Quellen, muss sie mit [1], [2] zitieren und sagt sonst „Dazu habe ich nichts hinterlegt.“ | `boss_core` |
| **Lernschleife für den Chef** | Unbeantwortete Fragen werden ohne Namen notiert, per Embedding gruppiert, vom Chef beantwortet und in die Wissensbasis übernommen | `antworten.py` |

## Ablauf

```mermaid
flowchart LR
    F[Nachricht] --> E{Antwort auf<br>Rückfrage?}
    E -- "ja" --> A
    E -- "nein / neue Frage" --> K
    K[Folgefrage<br>umschreiben] --> S[Hybride Suche<br>Vektor + BM25]
    S --> R[Reranking<br>optional]
    R --> D{Relevanz}
    D -- "hoch" --> A[LLM antwortet<br>mit Quellen]
    D -- "unsicher" --> U[3 Umformulierungen] --> S
    D -- "Graubereich" --> M["Meinst du …?"]
    D -- "niedrig" --> N[Offene Frage notieren]
    A -- "steht nicht in den Quellen" --> U
    N --> B[Chef beantwortet → Wissen wächst]
```

Die Schwellen gelten für eine Relevanz von 0 bis 1 und hängen vom Ranking ab: ohne Reranker Kosinus-Ähnlichkeit (antworten ab 0,58, nachfragen ab 0,45), mit Cross-Encoder oder LLM-Bewertung 0,60 und 0,30. Alle Werte lassen sich in den Einstellungen verschieben.

## Oberfläche

`python server.py` startet die Weboberfläche auf http://localhost:8000. Sie lädt nichts aus dem Internet (kein CDN, keine externen Schriften).

| Bereich | Was du siehst |
|---|---|
| **Chat** | Antworten mit Quellen: [1] im Text und die Quellen darunter, ein Klick zeigt den Auszug. Bei Rückfragen Ja/Nein-Knöpfe. Optional rechts die **Info-Ansicht** mit jedem Schritt der Pipeline (Suche mit Vektor- und BM25-Rang, Ranking mit Auf- und Absteigern, Entscheidung, Kontext ans LLM). Ein- und ausschalten unter Einstellungen → Ansicht; standardmäßig aus. |
| **Wissen → Fragen & Antworten** | Die Einträge aus `docs/boss.md` mit ihren LLM-Varianten: anlegen, bearbeiten, löschen. Danach wird automatisch eingelesen. |
| **Wissen → Ordner & Dokumente** | Ordner oder Dateien von diesem Rechner hinzufügen (Pfad eingeben oder Ordner durchsuchen; sie bleiben, wo sie sind), Dateien oder ganze Ordner hochladen bzw. hineinziehen (Kopie in `data/uploads/`), weitere Fragenkataloge als `.md` (`## Frage` + Antwort) oder `.csv` (`Frage;Antwort`). Pro Quelle: Dateien, Abschnitte, Lesefehler. |
| **Vektorkarte** | Alle Vektoren (FAQ-Einträge, Varianten, Dokument-Abschnitte) als 2D-Karte (t-SNE). Eine Frage einzeichnen und sehen, wo sie landet. |
| **Offene Fragen** | Gruppierte unbeantwortete Fragen mit dem passendsten vorhandenen Treffer; beantworten mit vorgeschlagener Formulierung, erledigen oder verwerfen. |
| **Einstellungen** | Anbieter und Modell für Sprachmodell und Embeddings (mit „Modelle laden“ und „Testen“), Hybrid-Suche, Reranker, Top-K, Schwellen, Abschnittsgröße, Persona. Seitenleiste zeigt jederzeit, was lokal und was extern läuft. |

## Anbieter

| Anbieter | Adresse | API-Key |
|---|---|---|
| Ollama (Standard) | `http://localhost:11434` | – |
| LM Studio | `http://localhost:1234/v1` | – |
| Venice | `https://api.venice.ai/api/v1` | `VENICE_API_KEY` |
| OpenAI | `https://api.openai.com/v1` | `OPENAI_API_KEY` |
| OpenRouter | `https://openrouter.ai/api/v1` | `OPENROUTER_API_KEY` |
| Mistral | `https://api.mistral.ai/v1` | `MISTRAL_API_KEY` |
| Groq (nur Sprachmodell) | `https://api.groq.com/openai/v1` | `GROQ_API_KEY` |
| Eigener Server | frei, OpenAI-kompatibel | `CUSTOM_API_KEY` |

**Venice einrichten:** Einstellungen → Sprachmodell → Anbieter „Venice“ → API-Key eintragen → „Modelle laden“ → Modell wählen → „Testen“ → Speichern. Für Embeddings bietet Venice `text-embedding-bge-m3`, dasselbe Modell wie lokal `bge-m3`. Ein Wechsel des Embedding-Modells heißt trotzdem: alles neu einlesen.

> **Datenschutz:** Mit einem externen Anbieter verlassen Daten den Rechner. Beim Sprachmodell sind das Fragen, Gesprächsverlauf und gefundene Textstellen, bei den Embeddings alle Texte des Wissens (beim Einlesen) und jede Frage. Die Oberfläche markiert jeden Anbieter als „lokal“ oder „extern“.

API-Keys liegen in `data/einstellungen.json` (nicht im Git, nur für den eigenen Benutzer lesbar) oder als Umgebungsvariable. Die Oberfläche bekommt sie nie im Klartext zurück, nur die letzten 4 Zeichen.

## Starten

Voraussetzung für den lokalen Betrieb: [Ollama](https://ollama.com) läuft.

```bash
ollama pull bge-m3        # Embeddings
ollama pull gemma3:12b    # Sprachmodell (in den Einstellungen änderbar)
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

python server.py      # Weboberfläche: http://localhost:8000 (dort „Einlesen“)

# oder im Terminal:
python ingest.py      # alles einlesen
python chat.py        # Mitarbeiter-Chat
python antworten.py   # Chef: offene Fragen beantworten
```

Der lokale Reranker (ca. 0,6 GB) wird beim ersten Einsatz nach `data/modelle/` geladen, oder vorher unter Einstellungen → Reranker „Jetzt herunterladen“.

## Entscheidungen

| Entscheidung | Warum | Preis dafür |
|---|---|---|
| **Lokal als Standard** (Ollama, ChromaDB, ONNX-Reranker) | Firmenwissen und Mitarbeiterfragen bleiben auf dem Rechner; keine laufenden API-Kosten | Braucht einen Rechner mit genug RAM; lokale Modelle sind langsamer und schwächer als große Cloud-Modelle |
| **Externe Anbieter nur als Option**, alle über die OpenAI-kompatible API | Ein Code-Pfad für Venice, OpenAI, Mistral & Co.; Wechsel per Einstellung statt Umbau | Anbieter-Eigenheiten (z. B. JSON-Schema) brauchen Fallbacks |
| **Hybride Suche statt nur Vektoren** (BM25 + RRF) | Vektoren verfehlen Namen, Nummern und deutsche Komposita („Kilometergeld“) | Zwei Indizes pflegen, Ranks zusammenführen |
| **Frage-Varianten beim Einlesen** | Mitarbeiter fragen umgangssprachlich; mehr Vektoren pro FAQ-Eintrag treffen das öfter | Einlesen dauert länger, Index wird größer |
| **LangGraph statt einer linearen Kette** | Die Pipeline verzweigt (umformulieren, nachfragen, notieren) und braucht Gesprächsverlauf pro Chat | Zusätzliche Abhängigkeit und Lernkurve |
| **„Weiß ich nicht“ statt raten** | Eine falsche Firmenregel richtet mehr Schaden an als eine fehlende Antwort; Lücken landen beim Chef | Manche Fragen bleiben zunächst unbeantwortet |
| **Reranker über fastembed/ONNX** | Kein PyTorch nötig, kleinere Installation | Kleinere Modellauswahl |
| **Oberfläche ohne Framework und ohne CDN** | Läuft offline, nichts wird nachgeladen, kein Build-Schritt | Mehr Handarbeit bei der UI |

## Stack

Python · LangGraph · Ollama oder OpenAI-kompatible APIs (Venice u. a.) · ChromaDB · BM25 + Reciprocal Rank Fusion · fastembed-Cross-Encoder · pypdf · LangChain Text Splitters · FastAPI · HTML/CSS/JS ohne Framework

## Status & nächste Schritte

- ✅ Terminal-Chat, Lernschleife, Varianten-Cache
- ✅ Weboberfläche mit Wissensbasis-Editor, Vektorkarte und offenen Fragen
- ✅ LangGraph-Pipeline, hybride Suche, Reranking, Quellenangaben
- ✅ Dokumente und Ordner, Upload, inkrementelles Einlesen
- ✅ Externe Anbieter (Venice, OpenAI, OpenRouter, Mistral, Groq, LM Studio)
- ⏳ Messenger-Anbindung (eine `Session` pro Chat ist vorbereitet)
- ⏳ Evaluations-Set mit Testfragen zur Schwellen-Kalibrierung
- ⏳ Texterkennung (OCR) für eingescannte PDFs
