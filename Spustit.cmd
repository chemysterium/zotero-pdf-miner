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
  powershell -NoProfile -File ".\Setup.ps1"
) else (
  pwsh -NoProfile -File ".\Setup.ps1"
)
if errorlevel 1 (
  echo Setup failed. See the details above.
  pause
  popd
  exit /b 1
)
:run
start "" ".venv\Scripts\pythonw.exe" "zotero_pdf_miner_gui.py"
popd
