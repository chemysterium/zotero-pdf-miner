$ErrorActionPreference = 'Stop'
$projectRoot = $PSScriptRoot
$venvPath = Join-Path $projectRoot '.venv'
$pythonPath = Join-Path $venvPath 'Scripts\python.exe'
$versionCheck = 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)'

# A .venv made with an older Python (3.10 was supported before) cannot run
# PyMuPDF 2; it is generated, so rebuild it with the newest installed Python.
if (Test-Path -LiteralPath $pythonPath) {
    & $pythonPath -c $versionCheck
    if ($LASTEXITCODE -ne 0) {
        Write-Host 'The existing .venv uses Python older than 3.11; recreating it.'
        Remove-Item -LiteralPath $venvPath -Recurse -Force
    }
}

if (-not (Test-Path -LiteralPath $pythonPath)) {
    if (Get-Command py -ErrorAction SilentlyContinue) {
        & py -3 -m venv --without-pip $venvPath
    } elseif (Get-Command python -ErrorAction SilentlyContinue) {
        & python -m venv --without-pip $venvPath
    } else {
        throw 'Install Python 3.11+ including Tcl/Tk, then run Setup.ps1 again.'
    }
    if ($LASTEXITCODE -ne 0) { throw 'Could not create the virtual environment.' }
}

& $pythonPath -c 'import sys, tkinter; assert sys.version_info >= (3, 11), "Python 3.11+ is required"; root = tkinter.Tk(); root.withdraw(); root.destroy()'
if ($LASTEXITCODE -ne 0) { throw 'Python 3.11+ with working Tcl/Tk is required. Install it from python.org (with "tcl/tk and IDLE"), then run Setup.ps1 again.' }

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
