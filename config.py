"""Gemeinsame Einstellungen für alle Skripte."""

from pathlib import Path

ROOT = Path(__file__).parent
DOC_PATH = ROOT / "docs" / "boss.md"
VARIANTS_PATH = ROOT / "docs" / "boss_varianten.json"  # automatisch erzeugt, darf von Hand bearbeitet werden
DB_PATH = ROOT / "data" / "chroma"
OPEN_QUESTIONS_PATH = ROOT / "data" / "offene_fragen.jsonl"

COLLECTION = "boss"
EMBED_MODEL = "bge-m3"
LLM_MODEL = "gemma3:12b"
