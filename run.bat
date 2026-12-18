@echo off
rem Keep this file ASCII-only with CRLF line endings.
rem cmd.exe parses batch files by byte offset; UTF-8 Chinese text or LF-only
rem line endings will split commands apart and make the window close instantly.
setlocal
cd /d "%~dp0"

set "PY=.venv\Scripts\python.exe"
set "PYW=.venv\Scripts\pythonw.exe"

if not exist "%PY%" goto :setup
if not exist "%PYW%" goto :broken
goto :launch

:setup
echo [setup] Creating virtual environment ...
where python >nul 2>&1
if errorlevel 1 goto :nopython
python -m venv .venv
if errorlevel 1 goto :failed
echo [setup] Installing dependencies, first run may take a few minutes ...
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 goto :failed
echo [setup] Verifying environment ...
"%PY%" main.py --check
if errorlevel 1 goto :failed

:launch
start "" "%PYW%" main.py %*
exit /b 0

:nopython
echo.
echo [!] Python 3.10+ was not found in PATH.
echo     Install it from https://www.python.org/downloads/
echo     and enable "Add python.exe to PATH" during setup.
echo.
pause
exit /b 1

:broken
echo.
echo [!] The virtual environment looks incomplete: pythonw.exe is missing.
echo     Delete the .venv folder and run this file again.
echo.
pause
exit /b 1

:failed
echo.
echo [!] Setup failed. See the messages above.
echo     If the environment looks broken, delete the .venv folder and run this file again.
echo.
pause
exit /b 1
