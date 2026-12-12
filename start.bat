@echo off
setlocal
chcp 65001 >nul
set PYTHONUTF8=1
if /I "%~1"=="--debug" (
    set HEARSHAPE_DEBUG=1
    set HEARSHAPE_TIMING=1
)
cd /d "%~dp0"
echo.
echo   === HearShape — Real-time Song Recognizer ===
echo   Starting server... Browser will open automatically.
echo   Debug log file: %~dp0logs\hearshape.log
echo   Tip: run "start.bat --debug" for verbose console debug logs.
echo   To stop, click the [Stop Server] button on the website.
echo.
if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0app.py"
) else if exist "%~dp0python\python.exe" (
    "%~dp0python\python.exe" "%~dp0app.py"
) else (
    python "%~dp0app.py"
)
if errorlevel 1 (
    echo.
    echo   HearShape stopped with an error. Details: %~dp0logs\hearshape.log
    pause
)
