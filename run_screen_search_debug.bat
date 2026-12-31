@echo off
chcp 65001 >nul
cd /d %~dp0
echo [screen_search] Debug mode. Default shortcuts: Ctrl+Shift+F / Ctrl+Alt+X / Ctrl+Alt+N
echo (Console stays open for tracebacks. Save your notes and quit from the tray menu.)
echo.

if exist "%~dp0.venv\Scripts\python.exe" (
    "%~dp0.venv\Scripts\python.exe" "%~dp0screen_search.py"
    goto :done
)

where python.exe >nul 2>&1
if %errorLevel% equ 0 (
    python.exe "%~dp0screen_search.py"
    goto :done
)

echo [screen_search] No Python found. Run setup.bat first, or install Python 3.10+.

:done
pause