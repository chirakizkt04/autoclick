@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "PY_CMD="

python -c "import sys, tkinter" >nul 2>&1
if %ERRORLEVEL% equ 0 (
    set "PY_CMD=python"
    goto :found
)

py -3 -c "import sys, tkinter" >nul 2>&1
if %ERRORLEVEL% equ 0 (
    set "PY_CMD=py -3"
    goto :found
)

if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" (
    "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" -c "import sys, tkinter" >nul 2>&1
    if %ERRORLEVEL% equ 0 (
        set "PY_CMD="%LOCALAPPDATA%\Programs\Python\Python313\python.exe""
        goto :found
    )
)

if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" -c "import sys, tkinter" >nul 2>&1
    if %ERRORLEVEL% equ 0 (
        set "PY_CMD="%LOCALAPPDATA%\Programs\Python\Python312\python.exe""
        goto :found
    )
)

echo [ERROR] Python 3 (with tkinter) was not found.
echo Please install Python 3.12+ from https://www.python.org/downloads/
echo and ensure "Add python.exe to PATH" and "tcl/tk" are enabled.
pause
exit /b 1

:found
echo Starting Multi-Point Auto Clicker using %PY_CMD% ...
%PY_CMD% "%~dp0main.py" %*
set "EXIT_CODE=%ERRORLEVEL%"

if %EXIT_CODE% neq 0 (
    echo.
    echo [ERROR] Application exited with error code %EXIT_CODE%.
    pause
    exit /b %EXIT_CODE%
)

endlocal
