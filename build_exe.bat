@echo off
rem Keep this file ASCII-only with CRLF line endings.
rem cmd.exe parses batch files by byte offset; UTF-8 Chinese or LF-only line
rem endings will split commands apart and the window will close instantly.
setlocal
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
if not exist "%PY%" goto :noenv

"%PY%" build_exe.py %*
set "RC=%errorlevel%"
echo.
if not "%RC%"=="0" goto :failed
echo [ok] Build finished. Open the dist folder to get the executable.
pause
exit /b 0

:failed
echo [!] Build failed. See the messages above.
pause
exit /b 1

:noenv
echo.
echo [!] .venv not found. Run run.bat once to create the environment first.
echo.
pause
exit /b 1
