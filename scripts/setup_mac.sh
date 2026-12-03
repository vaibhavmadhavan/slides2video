#!/usr/bin/env bash
# One-time setup for s2v on macOS (Apple silicon). Review before running; it installs Homebrew packages.
set -euo pipefail
cd "$(dirname "$0")/.."

if ! command -v brew >/dev/null; then
  echo "Homebrew is required: https://brew.sh" >&2
  exit 1
fi

# System tools: ffmpeg (assembly), pandoc (OMML -> LaTeX), tesseract (OCR gate), espeak-ng (Kokoro OOV fallback),
# LibreOffice (PPTX -> PDF -> slide images), BasicTeX (MathTex), cairo/pango (Manim), pkg-config.
brew install ffmpeg pandoc tesseract espeak-ng pkg-config cairo pango
brew install --cask libreoffice basictex

# LaTeX packages Manim's default template needs
eval "$(/usr/libexec/path_helper)"
sudo tlmgr update --self
sudo tlmgr install standalone preview doublestroke relsize fundus-calligra wasysym physics dvisvgm \
  rsfs wasy cm-super jknapltx babel-english setspace tipa ragged2e microtype

# Python environment (3.11 or 3.12)
PY=${PYTHON:-python3.11}
"$PY" -m venv .venv
.venv/bin/pip install -U pip
.venv/bin/pip install -r requirements.txt
.venv/bin/pip install -e '.[render,voice,dev]'

# First run downloads the Kokoro weights; later runs are offline.
.venv/bin/s2v doctor --fetch
