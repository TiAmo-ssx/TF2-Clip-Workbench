@echo off
setlocal
cd /d "%~dp0"
if not exist "bin\tf2-clip-parser.exe" goto needbuild
if not exist "bin\tf2-position-replay.exe" goto needbuild
where python >nul 2>nul
if errorlevel 1 (
    echo Python 3.11+ is required. See README.md.
    pause
    exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" -c "import flask, imageio_ffmpeg" >nul 2>nul
if errorlevel 1 (
    ".venv\Scripts\python.exe" -m pip install -r requirements.txt
    if errorlevel 1 goto failed
)
".venv\Scripts\python.exe" run.py serve
if errorlevel 1 goto failed
exit /b 0
:needbuild
echo Please download TF2-Clip-Workbench.exe from GitHub Releases or build the Rust parsers first.
start "" "https://github.com/TiAmo-ssx/TF2-Clip-Workbench/releases/latest"
pause
exit /b 1
:failed
pause
exit /b 1
