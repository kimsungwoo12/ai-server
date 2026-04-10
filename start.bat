@echo off
cd /d "%~dp0"

python --version >nul 2>&1
if errorlevel 1 (
    echo Python not found. Install Python 3.10+ from https://www.python.org
    pause
    exit /b 1
)

if not exist venv (
    echo Creating virtual environment...
    python -m venv venv
)

if not exist backend\.env (
    copy backend\.env.example backend\.env >nul
    echo Please set your API keys in backend\.env
    notepad backend\.env
    pause
)

echo Installing packages...
venv\Scripts\pip install -r backend\requirements.txt -q

echo Starting server at http://localhost:8000
start "" cmd /c "timeout /t 15 /nobreak >nul && start http://localhost:8000"

cd backend
..\venv\Scripts\uvicorn app.main:app --host 0.0.0.0 --port 8000 --reload

pause
