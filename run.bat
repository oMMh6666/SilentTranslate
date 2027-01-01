@echo off
cd /d "%~dp0"
if exist ".venv\Scripts\pythonw.exe" (
  start "" ".venv\Scripts\pythonw.exe" "screen_translate.py"
) else (
  start "" pythonw "screen_translate.py"
)
