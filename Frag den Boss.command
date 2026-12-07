#!/bin/zsh
# Doppelklick im Finder startet „Frag den Boss“ und öffnet den Browser.
# Fenster offen lassen, solange die App laufen soll. Beenden: Fenster schließen oder Ctrl+C.

cd "${0:A:h}" || exit 1
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
URL="http://localhost:8000"
OLLAMA="http://localhost:11434/api/tags"

antwortet() { curl -s -o /dev/null -m 1 "$1"; }

# Läuft schon? Dann nur den Browser öffnen.
if antwortet "$URL"; then
  open "$URL"
  exit 0
fi

if [ ! -x .venv/bin/python ]; then
  echo "Fehler: .venv fehlt. Einmalig einrichten:"
  echo "  python3 -m venv .venv && .venv/bin/pip install -r requirements.txt"
  read -k1 "?Taste drücken zum Schließen …"
  exit 1
fi

# Ollama starten, falls es nicht läuft (nur nötig für lokale Modelle).
if ! antwortet "$OLLAMA"; then
  echo "Starte Ollama …"
  if [ -d /Applications/Ollama.app ]; then
    open -ga Ollama
  elif command -v ollama >/dev/null; then
    (ollama serve >/dev/null 2>&1 &)
  fi
  for i in {1..30}; do antwortet "$OLLAMA" && break; sleep 1; done
  antwortet "$OLLAMA" || echo "Hinweis: Ollama antwortet nicht. Externe Anbieter gehen trotzdem."
fi

# Sprachdienst: startet mit, wenn in den Einstellungen „Autostart“ gesetzt ist (Standard). Läuft er schon, passiert nichts.
SPRACH_AUTOSTART=$(.venv/bin/python -c "import einstellungen as e; print(int(e.load()['stimme']['dienst']['autostart']))" 2>/dev/null)

# Beim Beenden (Fenster schließen, Ctrl+C) auch den Sprachdienst stoppen, sonst bliebe er auf Port 7860 hängen.
sprachdienst_stoppen() {
  local pid; pid=$(cat data/voice.pid 2>/dev/null)
  if [ -n "$pid" ] && ps -p "$pid" -o command= 2>/dev/null | grep -q "voice.dienst"; then
    kill "$pid" 2>/dev/null
  fi
  rm -f data/voice.pid
}
trap sprachdienst_stoppen EXIT
trap 'exit 130' INT TERM HUP

# Browser öffnen, sobald der Server antwortet; danach ggf. den Sprachdienst starten.
( for i in {1..90}; do
    if antwortet "$URL"; then
      [ "${FDB_KEIN_BROWSER:-}" = "1" ] || open "$URL"
      [ "$SPRACH_AUTOSTART" = "1" ] && curl -s -m 60 -X POST "$URL/api/voice/start" >/dev/null
      break
    fi
    sleep 1
  done ) &

echo "Frag den Boss startet … (dieses Fenster offen lassen)"
.venv/bin/python server.py
