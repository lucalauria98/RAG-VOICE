"""Frag den Boss im Terminal – Oberfläche für Mitarbeiter."""

from boss_core import NO, YES, Session


def main() -> None:
    print("Frag den Boss – leere Eingabe beendet.\n")
    session = Session()
    while True:
        text = input("Du:   ").strip()
        if not text:
            break
        reply = session.handle(text)
        if session.question != text and text.lower().strip(" .!?") not in YES | NO:
            print(f"      (verstanden als: {session.question})")
        print(f"Boss: {reply}\n")


if __name__ == "__main__":
    main()
