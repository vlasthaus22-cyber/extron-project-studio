@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"
if errorlevel 1 goto failed

set "STUDIO_PYTHON=%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"
if exist "%STUDIO_PYTHON%" (
    "%STUDIO_PYTHON%" -c "import reportlab" >nul 2>nul
    if not errorlevel 1 goto bundled
)

where py >nul 2>nul
if not errorlevel 1 (
    py -3 -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul
    if not errorlevel 1 (
        py -3 app.py %*
        goto finished
    )
)

where python >nul 2>nul
if not errorlevel 1 (
    python -c "import sys; sys.exit(sys.version_info < (3, 11))" >nul 2>nul
    if not errorlevel 1 (
        python app.py %*
        goto finished
    )
)

:bundled
if exist "%STUDIO_PYTHON%" (
    "%STUDIO_PYTHON%" app.py %*
    goto finished
)

echo Для запуска нужен Python 3.11 или новее. https://www.python.org/downloads/windows/
goto failed

:finished
if not errorlevel 1 exit /b 0

:failed
pause
exit /b 1
