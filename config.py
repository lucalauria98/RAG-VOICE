"""Gemeinsame Pfade für alle Skripte. Alles Einstellbare (Anbieter, Modelle, Suche) steht in einstellungen.py."""

from pathlib import Path

ROOT = Path(__file__).parent
DATA = ROOT / "data"  # nicht im Git: Vektordatenbank, Einstellungen mit API-Keys, Uploads, offene Fragen

DOC_PATH = ROOT / "docs" / "boss.md"  # die Haupt-Wissensbasis (Fragen & Antworten), im UI bearbeitbar
VARIANTS_PATH = ROOT / "docs" / "boss_varianten.json"  # automatisch erzeugt, darf von Hand bearbeitet werden
DB_PATH = DATA / "chroma"
OPEN_QUESTIONS_PATH = DATA / "offene_fragen.jsonl"
SETTINGS_PATH = DATA / "einstellungen.json"
SOURCES_PATH = DATA / "quellen.json"  # zusätzliche Ordner und Dateien
INDEX_PATH = DATA / "index.json"  # Stand des Einlesens: welche Datei welche Abschnitte ergab
UPLOADS_PATH = DATA / "uploads"
MODELS_PATH = DATA / "modelle"  # lokal heruntergeladene Reranker-Modelle

COLLECTION = "wissen"
