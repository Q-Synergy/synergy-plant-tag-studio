@echo off
setlocal
set "APP=%~dp0Synergy Plant Tag Studio.exe"
if not exist "%APP%" (
  echo Synergy Plant Tag Studio.exe is missing from this folder.
  pause
  exit /b 1
)
start "" "%APP%"
