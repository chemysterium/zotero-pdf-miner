@echo off
setlocal
pushd "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto setup
".venv\Scripts\python.exe" -c "import tkinter, pymupdf, pymupdf4llm, pyzotero, httpx" >nul 2>&1
if errorlevel 1 goto setup
goto run
:setup
where pwsh >nul 2>&1
if errorlevel 1 (
  powershell -NoProfile -ExecutionPolicy Bypass -File ".\Setup.ps1"
) else (
  pwsh -NoProfile -ExecutionPolicy Bypass -File ".\Setup.ps1"
)
if errorlevel 1 (
  echo Setup failed. See the details above.
  echo Requirements: Python 3.10+ with Tcl/Tk ^(python.org installer, "tcl/tk and IDLE"^)
  echo and internet access for the first installation. See "Desktop GUI" in README.md.
  pause
  popd
  exit /b 1
)
:run
start "" ".venv\Scripts\pythonw.exe" "zotero_pdf_miner_gui.py"
popd
