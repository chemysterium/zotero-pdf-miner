#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd -- "$project_root"
if [[ ! -x .venv/bin/python ]] || ! .venv/bin/python -c 'import tkinter, pymupdf, pymupdf4llm, pyzotero, httpx'; then
    bash ./setup.sh
fi
exec .venv/bin/python zotero_pdf_miner_gui.py
