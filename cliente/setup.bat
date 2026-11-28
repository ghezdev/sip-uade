@echo off
cd /d "%~dp0"
if not exist .env copy .env.example .env
if not exist "..\.venv\Scripts\python.exe" python -B -m venv "..\.venv"
..\.venv\Scripts\python.exe -B -m pip install -r requirements.txt
if not exist models mkdir models
if not exist "models\pose_landmarker_lite.task" powershell -NoProfile -Command "$ErrorActionPreference='Stop'; Invoke-WebRequest -UseBasicParsing -Uri 'https://storage.googleapis.com/mediapipe-models/pose_landmarker/pose_landmarker_lite/float16/1/pose_landmarker_lite.task' -OutFile 'models\pose_landmarker_lite.download.task'; Move-Item -LiteralPath 'models\pose_landmarker_lite.download.task' -Destination 'models\pose_landmarker_lite.task'"
pause
