#!/usr/bin/env bash
# Install cuse from source on Linux, with OCR (docs/designs/linux.md, sections 3 and 5d).
#
#   bash /path/to/cuse/scripts/install-linux.sh [--no-system] [--dest DIR]
#
# Run it as yourself, not as root. It:
#   1. installs Python, git and Tesseract with the system's package manager (pacman or apt; it
#      asks for your password through sudo itself), unless --no-system;
#   2. clones this checkout (its current branch, committed work only) to DIR (default ~/cuse), or
#      pulls into it when it is already there;
#   3. makes a venv in DIR/.venv and installs cuse with RapidOCR and pytesseract;
#   4. links ~/.local/bin/cuse;
#   5. checks: the OCR engine, the Linux gate and OCR tests, `cuse --help`.
# Nothing is deleted. Your API key is not copied: put it in DIR/.env or run `cuse key`.
set -euo pipefail

SRC="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
DEST="$HOME/cuse"
SYSTEM=1
while [ $# -gt 0 ]; do
  case "$1" in
    --no-system) SYSTEM=0 ;;
    --dest) DEST="$2"; shift ;;
    *) echo "unknown option: $1" >&2; exit 2 ;;
  esac
  shift
done

say() { printf '\n\033[1m== %s\033[0m\n' "$*"; }
[ "$(id -u)" -ne 0 ] || { echo "Run this as your own user, not root." >&2; exit 1; }

if [ "$SYSTEM" = 1 ]; then
  say "System packages"
  if command -v pacman >/dev/null; then
    sudo pacman -S --needed --noconfirm python git tesseract tesseract-data-eng
  elif command -v apt-get >/dev/null; then
    sudo apt-get update -qq
    sudo apt-get install -y python3 python3-venv python3-pip git tesseract-ocr
  else
    echo "No pacman or apt: install python3 (with venv), git and tesseract yourself, then rerun with --no-system." >&2
    exit 1
  fi
fi

say "Source: $SRC -> $DEST"
BRANCH="$(git -c safe.directory="$SRC" -C "$SRC" rev-parse --abbrev-ref HEAD)"
if [ -d "$DEST/.git" ]; then
  git -c safe.directory="$SRC" -C "$DEST" pull --ff-only "$SRC" "$BRANCH"
else
  git -c safe.directory="$SRC" clone --branch "$BRANCH" "$SRC" "$DEST"
fi
git -C "$DEST" log --oneline -1

say "Python environment"
PY="$(command -v python3 || command -v python)"
"$PY" -V
[ -d "$DEST/.venv" ] || "$PY" -m venv "$DEST/.venv"
"$DEST/.venv/bin/python" -m pip install -q --upgrade pip
"$DEST/.venv/bin/pip" install -q -e "$DEST[dev,tesseract]"
if ! "$DEST/.venv/bin/pip" install -q -e "$DEST[ocr]"; then
  echo "RapidOCR could not be installed for $("$PY" -V); OCR falls back to Tesseract." >&2
fi

say "Command"
mkdir -p "$HOME/.local/bin"
ln -sf "$DEST/.venv/bin/cuse" "$HOME/.local/bin/cuse"
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "Add ~/.local/bin to PATH to run 'cuse' directly." ;; esac

say "Checks"
cd "$DEST"
.venv/bin/python - <<'EOF'
from agent.native import ocr
from cuse import platform_paths as pp
print("OCR engine:", ocr.engine() or "none")
print("WSL:", pp.is_wsl(), "| display:", __import__("os").environ.get("XDG_SESSION_TYPE", "unknown"))
EOF
.venv/bin/python -m pytest -q -p no:cacheprovider tests/harness/test_ocr_engines.py tests/harness/test_gate_linux.py
.venv/bin/cuse --help >/dev/null && echo "cuse --help: ok"

say "Done"
echo "Next: put your key in $DEST/.env (DEEPSEEK_API_KEY=...) or run 'cuse key', then:"
echo "  cuse --plain --toolsets files,shell \"write the output of uname -a to sys.txt\""
