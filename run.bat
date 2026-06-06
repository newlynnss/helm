@echo off
setlocal

:: ── Helm — Sea Scout Event Manager ──
:: Run locally without Docker.
:: Usage: run.bat [port]

set PORT=%1
if "%PORT%"=="" set PORT=8500

set DATA_DIR=%~dp0data
set VENV=%~dp0.venv

:: Create data directory
if not exist "%DATA_DIR%" mkdir "%DATA_DIR%"

:: Create virtual environment if needed
if not exist "%VENV%\Scripts\activate.bat" (
    echo Creating virtual environment...
    python -m venv "%VENV%"
    if errorlevel 1 (
        echo ERROR: Could not create virtual environment. Is Python 3.11+ installed?
        pause
        exit /b 1
    )
)

:: Activate and install/upgrade dependencies
call "%VENV%\Scripts\activate.bat"
echo Installing dependencies...
pip install -q -r "%~dp0requirements.txt"

:: Generate a secret key if not set
if "%SECRET_KEY%"=="" (
    for /f %%i in ('python -c "import secrets; print(secrets.token_hex(32))"') do set SECRET_KEY=%%i
    echo NOTE: Using a temporary SECRET_KEY. Set SECRET_KEY in your environment to persist sessions across restarts.
)

echo.
echo  ⚓  Helm is starting on http://localhost:%PORT%
echo      Data stored in: %DATA_DIR%
echo      Press Ctrl+C to stop.
echo.

python -m uvicorn app.main:app --host 0.0.0.0 --port %PORT% --reload

endlocal
