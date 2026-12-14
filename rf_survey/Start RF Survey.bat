@echo off
title RF Survey - live view
set "ROOT=%~dp0"
if exist "%ROOT%rfsurvey\__main__.py" (
  cd /d "%ROOT%"
) else if exist "%ROOT%rf-survey\rfsurvey\__main__.py" (
  cd /d "%ROOT%rf-survey"
) else (
  echo Could not find the RF survey program next to this file:
  echo %ROOT%
  pause
  exit /b 1
)
set "PY=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m rfsurvey live %*
if errorlevel 1 pause
