@echo off
cd /d "%~dp0"
cd backend
..\venv\Scripts\uvicorn app.main:app --host 0.0.0.0 --port 8000
