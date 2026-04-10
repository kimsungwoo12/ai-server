@echo off
cd /d "%~dp0"

echo Registering AI Server as Windows Task...

set "TASK_NAME=AIServer8000"
set "BAT_PATH=%~dp0start-service.bat"

schtasks /delete /tn "%TASK_NAME%" /f >nul 2>&1

schtasks /create /tn "%TASK_NAME%" ^
  /tr "\"%BAT_PATH%\"" ^
  /sc onstart ^
  /ru SYSTEM ^
  /rl HIGHEST ^
  /delay 0001:00 ^
  /f

echo Done. AI Server will auto-start on boot.
echo To remove: schtasks /delete /tn "%TASK_NAME%" /f
pause
