@echo off
echo Removing old firewall rules...
netsh advfirewall firewall delete rule name="AI Server 3482" >nul 2>&1
netsh advfirewall firewall delete rule name="AI Server 3482 OUT" >nul 2>&1
netsh advfirewall firewall delete rule name="AI Server 34821" >nul 2>&1
netsh advfirewall firewall delete rule name="AI Server 34821 OUT" >nul 2>&1

echo Opening port 8000 in Windows Firewall...
netsh advfirewall firewall add rule name="AI Server 8000" dir=in action=allow protocol=TCP localport=8000
netsh advfirewall firewall add rule name="AI Server 8000 OUT" dir=out action=allow protocol=TCP localport=8000
echo Done. Port 8000 is now open.
pause
