@echo off
if not exist "%~dp0.venv\Scripts\pythonw.exe" (
  echo Run scripts\setup.ps1 first.
  exit /b 1
)
start "" /D "%~dp0." "%~dp0.venv\Scripts\pythonw.exe" -I -X utf8 -m vins_audio %*
