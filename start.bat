@echo off
rem Spotify -> YouTube Music: first run creates .venv and installs dependencies, then starts the GUI.
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    echo [1/2] Tworze srodowisko Python .venv ...
    py -3 -m venv .venv || python -m venv .venv
    if errorlevel 1 (
        echo Nie znaleziono Pythona. Zainstaluj Python 3.14 z https://www.python.org/downloads/ ^(zaznacz "Add to PATH"^).
        pause
        exit /b 1
    )
    echo [2/2] Instaluje zaleznosci ...
    ".venv\Scripts\python.exe" -m pip install --upgrade pip >nul
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Instalacja zaleznosci nie powiodla sie.
        pause
        exit /b 1
    )
)
start "" ".venv\Scripts\pythonw.exe" main.py %*
