@echo off
setlocal
cd /d "%~dp0"
if not exist "runtime\python\python.exe" (
 echo Falta el motor Python portable. Extrae la carpeta completa del ZIP.
 pause
 exit /b 1
)
if not exist "runtime\ffmpeg\ffmpeg.exe" (
 echo Falta FFmpeg. Extrae la carpeta completa del ZIP.
 pause
 exit /b 1
)
echo FRAME STUDIO - http://127.0.0.1:8010
echo Conserva esta ventana abierta mientras trabajas.
"runtime\python\python.exe" -I server.py --port 8010
pause
