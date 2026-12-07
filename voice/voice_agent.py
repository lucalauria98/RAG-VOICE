"""Voice Agent für „Frag den Boss“ – Gerüst (Phase 0).

Läuft als eigener Prozess und spricht über HTTP mit dem RAG-Server.
Start: .venv/bin/python -m voice.voice_agent --help
"""
import argparse
import os

STANDARD_RAG_URL = "http://127.0.0.1:8000"


def lade_env() -> None:
    """Liest voice/.env, falls python-dotenv installiert ist."""
    try:
        from dotenv import load_dotenv
    except ImportError:
        return
    load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))


def parser_bauen() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="python -m voice.voice_agent",
        description="Voice Agent für „Frag den Boss“ (Gerüst, Phase 0).",
    )
    p.add_argument("--transport", choices=["browser", "telefon"], default="browser",
                   help="browser = SmallWebRTC (Phase 2), telefon = Twilio (Phase 3)")
    p.add_argument("--rag-url", default=None,
                   help=f"Adresse des RAG-Servers (Standard: RAG_URL aus .env oder {STANDARD_RAG_URL})")
    return p


def main() -> None:
    lade_env()
    args = parser_bauen().parse_args()
    rag_url = args.rag_url or os.getenv("RAG_URL", STANDARD_RAG_URL)
    print(f"Voice Agent (Gerüst): transport={args.transport}, rag={rag_url}")
    print("Noch keine Pipeline – kommt in Phase 1/2.")


if __name__ == "__main__":
    main()
