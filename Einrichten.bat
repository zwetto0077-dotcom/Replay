@echo off
setlocal
cd /d "%~dp0"
title Replay Buffer - Einrichtung

if not exist replay_buffer.py (
    echo replay_buffer.py fehlt. Lege es in denselben Ordner wie diese Datei.
    goto fehler
)

rem --- Python suchen (der Microsoft-Store-Platzhalter zaehlt nicht) ---
set "PY="
py -3 --version >nul 2>nul && set "PY=py -3"
if not defined PY (
    python --version >nul 2>nul && set "PY=python"
)

if not defined PY (
    echo Python fehlt und wird jetzt installiert ...
    winget install -e --id Python.Python.3.12 --accept-package-agreements --accept-source-agreements
    if errorlevel 1 (
        echo.
        echo Automatische Installation nicht moeglich. Installiere Python bitte selbst von
        echo https://www.python.org/downloads/ und setze dabei den Haken "Add python.exe to PATH".
        echo Starte danach diese Datei erneut.
        pause
        exit /b 1
    )
    echo.
    echo Python ist installiert. Bitte diese Datei JETZT NOCH EINMAL starten.
    pause
    exit /b 0
)

rem --- ffmpeg herunterladen (falls nicht vorhanden) ---
if not exist ffmpeg.exe (
    echo Lade ffmpeg herunter, das dauert etwas ...
    powershell -NoProfile -Command "$ProgressPreference='SilentlyContinue'; Invoke-WebRequest 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile ffmpeg.zip" || goto fehler
    powershell -NoProfile -Command "Expand-Archive ffmpeg.zip -DestinationPath ffmpeg_tmp -Force; Get-ChildItem ffmpeg_tmp -Recurse -Filter ffmpeg.exe | Select-Object -First 1 | Copy-Item -Destination ffmpeg.exe" || goto fehler
    rmdir /s /q ffmpeg_tmp
    del ffmpeg.zip
)
if not exist ffmpeg.exe goto fehler

rem --- exe bauen ---
echo Baue ReplayBuffer.exe ...
%PY% -m pip install --upgrade pyinstaller || goto fehler
%PY% -m PyInstaller --noconfirm --onefile --noconsole --name ReplayBuffer replay_buffer.py || goto fehler
copy /y dist\ReplayBuffer.exe ReplayBuffer.exe >nul || goto fehler
rmdir /s /q build dist 2>nul
del ReplayBuffer.spec 2>nul

echo.
echo Fertig! Starte ab jetzt ReplayBuffer.exe (ffmpeg.exe muss daneben liegen).
pause
exit /b 0

:fehler
echo.
echo Etwas ist schiefgelaufen. Schick mir die Meldung oben.
pause
exit /b 1
