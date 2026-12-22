#!/usr/bin/env bash
# EntropyMix – one-command start (macOS / Linux / Raspberry Pi)
# First run creates a virtual environment and installs the dependencies.
set -e
cd "$(dirname "$0")"
if [ ! -d .venv ]; then
  echo "▸ First run: creating .venv and installing dependencies…"
  python3 -m venv .venv
  .venv/bin/pip install --quiet --upgrade pip
  .venv/bin/pip install --quiet -r requirements.txt
  .venv/bin/pip install --quiet -r requirements-xtouch.txt 2>/dev/null \
    || echo "  (X-Touch support skipped – on Linux: sudo apt install libasound2-dev, then .venv/bin/pip install python-rtmidi)"
fi
if ! .venv/bin/python -c "import numpy, sounddevice, pedalboard" 2>/dev/null; then
  .venv/bin/pip install --quiet -r requirements-audio.txt 2>/dev/null \
    || echo "  (Sound from this computer skipped – on Linux: sudo apt install libportaudio2, then .venv/bin/pip install -r requirements-audio.txt)"
fi
IP=$( (ipconfig getifaddr en0 || ipconfig getifaddr en1 || hostname -I | awk '{print $1}') 2>/dev/null | head -1)
echo "▸ Open http://localhost:8080 (on a phone/tablet: http://${IP:-<this-computer>}:8080)"
exec .venv/bin/python -m entropymix "${1:-config.toml}"
