@echo off
cd /d "%~dp0"
if not exist .env copy .env.example .env
if not exist "..\.venv\Scripts\python.exe" python -B -m venv "..\.venv"
..\.venv\Scripts\python.exe -B -m pip install -r requirements.txt
pause