"""Prüfstand: Folgefragen umschreiben und Antworten nur aus dem passenden Fall.

Ruft das eingestellte Sprachmodell wirklich auf (Standard: Ollama mit gemma3:12b), läuft also nur mit laufendem
Ollama. Jeder Fall wird N-mal gefragt, weil die Antworten leicht schwanken.

    .venv/bin/python tests/pruefstand_antworten.py [N]

Exit 1, wenn ein Fall rot ist. Fälle mit „(bekannt)“ werden nur angezeigt: bekannte Grenze von gemma3:12b.
Entstanden aus Fehlerbildern vom 2026-12-06: „Und am samstag ?“ wurde nicht umgeschrieben, die Antwort übertrug die
Sonntag-Regel auf Samstag, und „Montag bis Samstag“ wurde für Freitag nicht erkannt.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from boss_core import NOT_FOUND, answer_stream, clean_answer, condense, renumber  # noqa: E402

N = int(sys.argv[1]) if len(sys.argv) > 1 else 3


def faq(frage: str, antwort: str) -> dict:
    return {"titel": frage, "text": f"{frage}\n{antwort}", "art": "faq"}


DI = faq("Wann habe ich dienstags Feierabend?", "Sofern keine offene Arbeiten stattfinden, ab 15 in absprache mit dem Vorgesetzten.")
SO = faq("Gilt die Regelung auch am Sonntag?", "Kern Arbeitszeiten sind 8-20 uhr. Sonntag ist dein freier tag, hier solltest du eigentlich gar nicht arbeiten.")
HO = faq("Darf ich im Homeoffice arbeiten?", "Ja, bis zu 2 Tage pro Woche. Montags sind alle im Büro wegen des Team-Meetings.")
DU = faq("Darf ich Kunden duzen?", "Nur wenn der Kunde es anbietet.")
UR = faq("Wie soll ich Urlaub beantragen?", "Mindestens 4 Wochen vorher per Mail. Es dürfen nicht mehr als zwei Leute aus demselben Team gleichzeitig Urlaub haben.")
TM = faq("Wann ist das wöchentliche Team-Meeting?", "Montags um 9 Uhr.")
# Allgemeiner Eintrag mit Zeitraum (Beispieltext, steht nicht in docs/boss.md)
HAUSE = faq("Wann kann ich nach Hause gehen?", "Montag bis Samstag gilt die Kernarbeitszeit von 8 bis 20 Uhr, danach kannst du gehen. Dienstags ab 15 Uhr, sofern keine offenen Arbeiten anstehen und in Absprache mit dem Vorgesetzten.")

VERLAUF = [
    ["Wann kann ich nachhause ?", "Du kannst dienstags ab 15 Uhr nach Hause gehen, sofern keine offenen Arbeiten sind und du das mit deinem Vorgesetzten abgesprochen hast [1]."],
    ["Gilt die Regelung auch für Sonntag?", "Ja, Sonntag ist dein freier Tag, du solltest da eigentlich gar nicht arbeiten. [1]"],
    ["Wann kann ich nach Hause gehen?", "Sofern keine offenen Arbeiten stattfinden, ab 15 Uhr in Absprache mit deinem Vorgesetzten [2]."],
]


def antwort(frage: str, hits: list[dict]) -> str:
    return clean_answer("".join(answer_stream(frage, hits)))


FAELLE = [
    ("1  Folgefrage „Und am samstag ?“ wird umgeschrieben", lambda: condense("Und am samstag ?", VERLAUF),
     lambda r: "samstag" in r.lower() and len(r.split()) >= 4),
    ("1b eigenständige Frage bleibt eigenständig", lambda: condense("Darf ich Kunden duzen?", VERLAUF),
     lambda r: "duzen" in r.lower() and "samstag" not in r.lower() and "sonntag" not in r.lower()),
    ("1c „Heute ist aber sonntag“ bleibt beim Thema", lambda: condense("Heute ist aber sonntag", VERLAUF[:1]),
     lambda r: "sonntag" in r.lower() and "welche" not in r.lower()),
    ("1d neues Thema bleibt unverändert", lambda: condense("Wie beantrage ich Urlaub?", VERLAUF),
     lambda r: "urlaub" in r.lower() and "regelung" not in r.lower() and "hause" not in r.lower()),
    ("1e „Und für Azubis?“ wird umgeschrieben", lambda: condense("Und für Azubis?", VERLAUF[:1]),
     lambda r: "azubi" in r.lower() and len(r.split()) >= 4),
    ("2  Samstag nicht aus Sonntag-Quelle", lambda: antwort("Gilt die Regelung auch am Samstag?", [SO, DU, DI]),
     lambda r: NOT_FOUND in r),
    ("2b Samstag (umgeschrieben) nicht aus Sonntag-Quelle", lambda: antwort("Wann kann ich am Samstag nach Hause gehen?", [SO, HO, DI]),
     lambda r: NOT_FOUND in r),
    ("3  Einschränkung „dienstags“ bleibt erhalten", lambda: antwort("Wann kann ich nach Hause gehen?", [HO, DI, DU]),
     lambda r: "dienstag" in r.lower()),
    ("3a (bekannt) „dienstags“ bei anderem Kontext", lambda: antwort("Wann kann ich nachhause ?", [DI, HO, UR, TM]),
     lambda r: "dienstag" in r.lower()),
    ("3b direkte Frage wird weiter beantwortet", lambda: antwort("Wann habe ich dienstags Feierabend?", [DI, HO]),
     lambda r: NOT_FOUND not in r and "15" in r),
    ("3c Sonntag-Frage wird weiter beantwortet", lambda: antwort("Muss ich sonntags arbeiten?", [SO, DI]),
     lambda r: NOT_FOUND not in r),
    ("5  (bekannt) Freitag aus Zeitraum „Montag bis Samstag“", lambda: antwort("wann kann ich freitags nachhause gehen ?", [HAUSE, DI]),
     lambda r: NOT_FOUND not in r and "20" in r),
    ("5b (bekannt) Mittwoch aus Zeitraum „Montag bis Samstag“", lambda: antwort("wann kann ich mittwochs nachhause gehen ?", [HAUSE, DI]),
     lambda r: NOT_FOUND not in r and "20" in r),
    ("5c Freitag nicht aus Dienstag-Regel", lambda: antwort("wann kann ich freitags nachhause gehen ?", [DI, HO, DU]),
     lambda r: NOT_FOUND in r),
    ("4  Quellen fortlaufend nummeriert", lambda: renumber("Ab 15 Uhr [2]. Sonst [2][3].", [{"nr": 2}, {"nr": 3}]),
     lambda r: r == ("Ab 15 Uhr [1]. Sonst [1][2].", [{"nr": 1}, {"nr": 2}])),
]


def main() -> int:
    rot = 0
    for name, frage, ok in FAELLE:
        ergebnisse = [frage() for _ in range(N)]
        gut = sum(ok(r) for r in ergebnisse)
        bekannt = "(bekannt)" in name
        rot += gut < N and not bekannt
        print(f"{'GRÜN' if gut == N else ('INFO' if bekannt else 'ROT ')} {gut}/{N}  {name}")
        for r in ergebnisse:
            if not ok(r):
                print(f"         ✗ {str(r)[:140]!r}")
    return 1 if rot else 0


if __name__ == "__main__":
    sys.exit(main())
