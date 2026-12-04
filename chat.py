"""Frag den Boss im Terminal – Oberfläche für Mitarbeiter."""

from boss_core import NO, YES
from graph import Session


def main() -> None:
    print("Frag den Boss – leere Eingabe beendet.\n")
    session = Session()
    while True:
        text = input("Du:   ").strip()
        if not text:
            break
        result = session.handle(text)
        if result["frage"] and result["frage"] != text and text.lower().strip(" .!?") not in YES | NO:
            print(f"      (verstanden als: {result['frage']})")
        print(f"Boss: {result['antwort']}")
        for source in result["quellen"]:
            page = f", S. {source['seite']}" if source["seite"] else ""
            print(f"      [{source['nr']}] {source['titel'] if source['art'] == 'faq' else source['pfad'] + page}")
        print()


if __name__ == "__main__":
    main()
