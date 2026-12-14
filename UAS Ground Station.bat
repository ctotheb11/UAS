@echo off
title UAS Ground Station
cd /d "%~dp0"
if exist ".venv\Scripts\python.exe" goto run

echo First run on this PC: setting up the ground station (needs internet once)...
set "PY=%LOCALAPPDATA%\Programs\Python\Python314\python.exe"
if not exist "%PY%" set "PY=python"
"%PY%" -m venv .venv
if errorlevel 1 goto fail
".venv\Scripts\python.exe" -m pip install -r requirements.txt
if errorlevel 1 goto fail

:run
rem OpenCV's video decoder only reads these at start-up (see receiver\video_env.py)
set "OPENCV_FFMPEG_CAPTURE_OPTIONS=fflags;nobuffer|flags;low_delay|probesize;500000|analyzeduration;500000|reorder_queue_size;0|protocol_whitelist;file,udp,rtp,rtsp,tcp,http,https,tls,crypto,data"
".venv\Scripts\python.exe" -m station %*
rem any non-zero exit, including native crashes (negative codes), keeps this window open
if %errorlevel% neq 0 (
  echo.
  echo The ground station stopped unexpectedly ^(exit code %errorlevel%^).
  echo Details: logs\station.log and logs\native_crash.log
  pause
)
exit /b

:fail
echo.
echo Setup failed. Check the internet connection and run this again.
pause
exit /b 1
