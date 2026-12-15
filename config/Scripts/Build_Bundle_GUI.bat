@echo off
setlocal
cd /d "%~dp0"

where py >nul 2>nul
if %errorlevel%==0 (
    py "%~dp0build_bundle.py" --gui %*
) else (
    python "%~dp0build_bundle.py" --gui %*
)

if errorlevel 1 (
    echo.
    echo [ERROR] Bundle Builder zakonczyl sie bledem.
    pause
)
endlocal
