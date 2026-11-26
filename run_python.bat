@echo off
REM ── Bereeze Footwear POS Billing System – Web Edition ──
REM Run this file to start the Web POS server and open it in your browser.

cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
    echo Python not found. Please install Python 3.10 or newer.
    pause
    exit /b 1
)

echo Starting Bereeze Footwear Web POS System on http://127.0.0.1:8000 ...
python -m pos_billing %*

pause
