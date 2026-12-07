"""Listet die Mistral-Stimmen und erzeugt pro Stimme denselben deutschen Testsatz als WAV.

Start: .venv/bin/python -m voice.stimmproben [--liste | --alle]
Ergebnis: voice/stimmproben/<name>.wav (nicht im Git). Die gewählte ID kommt als MISTRAL_VOICE_ID in voice/.env.
"""
import asyncio
import base64
import os
import re
import sys

from dotenv import load_dotenv
from mistralai.client import Mistral

ORDNER = os.path.join(os.path.dirname(__file__), "stimmproben")
TESTSATZ = ("Hallo, hier ist der digitale Assistent. Das Team-Meeting ist montags um 9:30 Uhr, "
            "und Rabatte bis 5 Prozent darfst du selbst geben.")
STANDARD_MODELL = "voxtral-mini-tts-3"  # -2603 kennt Stimmen wie Heidi nicht


async def stimmen_laden(client: Mistral) -> list:
    alle, offset = [], 0
    while True:
        antwort = await client.audio.voices.list_async(limit=50, offset=offset)
        seite = list(antwort.items)
        alle += seite
        offset += len(seite)
        if len(seite) < 50 or offset >= getattr(antwort, "total", offset):
            return alle


def dateiname(stimme) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "_", f"{stimme.name}_{stimme.id[:8]}")


async def main() -> None:
    load_dotenv(os.path.join(os.path.dirname(__file__), ".env"))
    modell = os.getenv("MISTRAL_TTS_MODELL", STANDARD_MODELL)
    key = os.getenv("MISTRAL_API_KEY")
    if not key:
        raise SystemExit("MISTRAL_API_KEY fehlt in voice/.env")
    os.makedirs(ORDNER, exist_ok=True)
    client = Mistral(api_key=key)
    stimmen = await stimmen_laden(client)
    if "--alle" not in sys.argv:  # sonst nur deutsche Stimmen (spart Kosten)
        stimmen = [s for s in stimmen if any(x.lower().startswith("de") for x in (s.languages or []))]
    print(f"{len(stimmen)} Stimmen ({'alle' if '--alle' in sys.argv else 'deutsch'}).\n")
    if "--liste" in sys.argv:
        for s in stimmen:
            print(f"{s.name}  id={s.id}  sprachen={','.join(s.languages or [])}  geschlecht={s.gender or '-'}")
        return
    for s in stimmen:
        info = f"{s.name}  id={s.id}  sprachen={','.join(s.languages or []) or '-'}  geschlecht={s.gender or '-'}"
        try:
            r = await client.audio.speech.complete_async(
                input=TESTSATZ, model=modell, voice_id=s.id, response_format="wav", stream=False)
            pfad = os.path.join(ORDNER, dateiname(s) + ".wav")
            with open(pfad, "wb") as f:
                f.write(base64.b64decode(r.audio_data))
            print(f"ok     {info}\n       → {os.path.relpath(pfad)}")
        except Exception as exc:
            if getattr(exc, "status_code", None) in (402, 429):
                raise SystemExit(f"Abbruch: Mistral antwortet mit {exc.status_code} "
                                 "(Abrechnung/Budget in der Mistral-Konsole prüfen).")
            print(f"FEHLER {info}\n       {type(exc).__name__}: {str(exc)[:150]}")


if __name__ == "__main__":
    asyncio.run(main())
