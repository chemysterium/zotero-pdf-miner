$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$venvPath = Join-Path $projectRoot '.venv'
$pythonPath = Join-Path $venvPath 'Scripts\python.exe'

if (-not (Test-Path -LiteralPath $pythonPath)) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -m venv --without-pip $venvPath
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -m venv --without-pip $venvPath
    } else {
        throw 'Install Python 3.10+ including Tcl/Tk, then run Setup.ps1 again.'
    }
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
}

& $pythonPath -c 'import sys, tkinter; assert sys.version_info >= (3, 10), "Python 3.10+ is required"; root = tkinter.Tk(); root.withdraw(); root.destroy()'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.10+ with working Tcl/Tk is required. Repair the Python installation.' }

if (Get-Command uv -ErrorAction SilentlyContinue) {
    & uv pip install --python $pythonPath --cache-dir (Join-Path $projectRoot '.uv-cache') -r (Join-Path $projectRoot 'requirements.txt')
} else {
    & $pythonPath -m ensurepip --upgrade
    if ($LASTEXITCODE -ne 0) { throw 'Could not install pip.' }
    & $pythonPath -m pip install -r (Join-Path $projectRoot 'requirements.txt')
}
if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
& $pythonPath -c 'import tkinter, pymupdf, pymupdf4llm, pyzotero, httpx; print("Zotero PDF Miner is ready.")'
if ($LASTEXITCODE -ne 0) { throw 'Dependency check failed.' }
