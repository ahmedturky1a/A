#!/usr/bin/env bash
# Runs once when the codespace is created: installs everything the server needs, free of charge.
set -euo pipefail
cd "$(dirname "$0")/.."
sudo apt-get update -y
sudo apt-get install -y --no-install-recommends ffmpeg fonts-dejavu fonts-noto-core
python -m venv "$HOME/ccs-venv"
"$HOME/ccs-venv/bin/pip" install --quiet -r backend/requirements.txt
# Free offline voices (Arabic + English): Piper runs as its own program; voices are MIT.
python -m venv "$HOME/piper"
"$HOME/piper/bin/pip" install --quiet piper-tts==1.9.1
"$HOME/piper/bin/python" -m piper.download_voices --download-dir "$HOME/piper/voices" \
  ar_JO-kareem-medium en_US-lessac-medium || echo "Voices could not be downloaded; videos will be subtitled instead."
# Cloudflare quick tunnel: gives the server a public https address with no account.
mkdir -p "$HOME/.local/bin"
curl -fsSL -o "$HOME/.local/bin/cloudflared" \
  https://github.com/cloudflare/cloudflared/releases/latest/download/cloudflared-linux-amd64
chmod +x "$HOME/.local/bin/cloudflared"
