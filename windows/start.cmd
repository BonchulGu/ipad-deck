@echo off
chcp 65001 >nul
if "%~1"=="auto" (set "DECK=-Auto") else (set "DECK=")
powershell.exe -NoLogo -NoProfile -ExecutionPolicy RemoteSigned -File "%~dp0deck.ps1" %DECK%
if errorlevel 1 (
  echo.
  echo If it says "not digitally signed": right-click the zip, Properties, check Unblock, and extract again.
  pause
)
