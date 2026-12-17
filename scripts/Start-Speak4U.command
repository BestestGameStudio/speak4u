#!/bin/bash
set -euo pipefail
export PATH="/opt/homebrew/bin:/usr/local/bin:$PATH"
cd "$(dirname "$0")"
wheel=(voiceu-*.whl)
if [[ "$(uname -sm)" != "Darwin arm64" ]]; then
    echo "Speak4U needs an Apple silicon Mac running a native terminal."
    exit 1
fi
if ! python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' || ! command -v ffmpeg >/dev/null; then
    echo "Install Python 3.11 or newer and FFmpeg, then run this launcher again."
    echo "With Homebrew, run: brew install python ffmpeg"
    exit 1
fi
env_dir="$HOME/Library/Application Support/Speak4U/${wheel[0]%.whl}"
workspace="${SPEAK4U_WORKSPACE:-$HOME/Documents/Speak4U}"
mkdir -p "$workspace"
if [[ ! -x "$env_dir/bin/speak4u" || ! -f "$env_dir/.installed" ]]; then
    echo "Installing Speak4U and its dependencies. This requires internet access."
    python3 -m venv "$env_dir"
    "$env_dir/bin/python" -m pip install "./${wheel[0]}"
    touch "$env_dir/.installed"
fi
echo "Workspace: $workspace"
echo "Keep this window open. Press Control-C to stop Speak4U."
cd "$workspace"
exec "$env_dir/bin/speak4u" --open --workspace "$workspace" --port "${PORT:-8766}"
