@echo off
title JARVIS Smart Mirror
echo ==================================================
echo   Starting JARVIS Smart Mirror (Fullscreen Mode)
echo ==================================================

cd /d "%~dp0"

REM Start Flask backend cleanly if port 5000 is not already listening
netstat -ano | findstr ":5000 " | findstr "LISTENING" >nul 2>&1
if errorlevel 1 (
    echo [*] Starting SmartMirror-Vox Flask Backend...
    start "JARVIS Backend" /min cmd /c "cd /d "%~dp0" && python -u app.py"
) else (
    echo [*] Backend already active on port 5000.
)

REM Wait for Flask /api/health to be ready (up to 12 seconds)
echo [*] Waiting for JARVIS backend initialization...
powershell -NoProfile -Command "$ok=$false; for($i=0;$i -lt 24;$i++){ try{ $r=Invoke-WebRequest -Uri 'http://127.0.0.1:5000/api/health' -UseBasicParsing -TimeoutSec 1; if($r.StatusCode -eq 200){ $ok=$true; break } }catch{}; Start-Sleep -Milliseconds 500 }; if(-not $ok){ exit 1 }"

set "URL=http://127.0.0.1:5000"
set "FLAGS=--app=%URL% --start-fullscreen --kiosk --autoplay-policy=no-user-gesture-required --disable-infobars"

REM Launch directly in Fullscreen Chrome or Edge (no F11 required)
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" (
    start "" "%ProgramFiles%\Google\Chrome\Application\chrome.exe" %FLAGS%
    goto :launched
)
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" (
    start "" "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" %FLAGS%
    goto :launched
)
if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" (
    start "" "%LocalAppData%\Google\Chrome\Application\chrome.exe" %FLAGS%
    goto :launched
)
if exist "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" (
    start "" "%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe" %FLAGS%
    goto :launched
)
if exist "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" (
    start "" "%ProgramFiles%\Microsoft\Edge\Application\msedge.exe" %FLAGS%
    goto :launched
)

start "" "%URL%"

:launched
echo ==================================================
echo   JARVIS Smart Mirror is LIVE in Fullscreen!
echo   Press Alt+F4 to exit fullscreen mirror.
echo ==================================================
