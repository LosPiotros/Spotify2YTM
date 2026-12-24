@echo off
rem Full quality check (lint, tests, security, secrets, code health)
cd /d "%~dp0"
".venv\Scripts\python.exe" tools\check.py %*
