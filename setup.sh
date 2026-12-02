#!/usr/bin/env bash
set -euo pipefail
project_root="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd -- "$project_root"

if ! python3 -c 'import sys, tkinter; assert sys.version_info >= (3, 11); root = tkinter.Tk(); root.withdraw(); root.destroy()'; then
    echo 'Install Python 3.11+ with Tk and run from a graphical desktop.' >&2
    echo 'Debian/Ubuntu: sudo apt install python3 python3-venv python3-tk' >&2
    exit 1
fi
# A .venv made with an older Python (3.10 was supported before) cannot run
# PyMuPDF 2; it is generated, so rebuild it.
if [[ -x .venv/bin/python ]] && ! .venv/bin/python -c 'import sys; sys.exit(sys.version_info < (3, 11))'; then
    echo 'The existing .venv uses Python older than 3.11; recreating it.'
    rm -rf -- .venv
fi
if [[ ! -x .venv/bin/python ]]; then
    if ! python3 -m venv .venv; then
        echo 'Could not create .venv. On Debian/Ubuntu install python3-venv.' >&2
        exit 1
    fi
fi
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python -c 'import tkinter, pymupdf, pymupdf4llm, pyzotero, httpx; print("Zotero PDF Miner is ready.")'
