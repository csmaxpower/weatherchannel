#!/usr/bin/env bash
# One-time setup for scripts/music-voices.py: a virtualenv outside the repo
# with faster-whisper and the CUDA libraries it needs. Re-run to upgrade.
set -euo pipefail
VENV="${WHISPER_VENV:-$HOME/.venvs/whisper}"
python3 -m venv "$VENV"
"$VENV/bin/pip" install -q --upgrade pip
"$VENV/bin/pip" install -q faster-whisper "av>=14,<16" nvidia-cublas-cu12 nvidia-cudnn-cu12
echo "ready: run with  $VENV/bin/python scripts/music-voices.py christmas"
