@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

set "PY_CMD="

python -c "import sys" >nul 2>&1
if %ERRORLEVEL% equ 0 (
    set "PY_CMD=python"
    goto :check_pyinstaller
)

py -3 -c "import sys" >nul 2>&1
if %ERRORLEVEL% equ 0 (
    set "PY_CMD=py -3"
    goto :check_pyinstaller
)

if exist "%LOCALAPPDATA%\Programs\Python\Python313\python.exe" (
    set "PY_CMD="%LOCALAPPDATA%\Programs\Python\Python313\python.exe""
    goto :check_pyinstaller
)

if exist "%LOCALAPPDATA%\Programs\Python\Python312\python.exe" (
    set "PY_CMD="%LOCALAPPDATA%\Programs\Python\Python312\python.exe""
    goto :check_pyinstaller
)

echo [ERROR] Python 3 was not found.
echo Please install Python 3.12+ from https://www.python.org/downloads/
pause
exit /b 1

:check_pyinstaller
%PY_CMD% -m PyInstaller --version >nul 2>&1
if %ERRORLEVEL% neq 0 (
    echo [ERROR] PyInstaller is not installed for %PY_CMD%.
    echo.
    echo To install PyInstaller, run:
    echo     %PY_CMD% -m pip install pyinstaller
    echo.
    pause
    exit /b 1
)

echo Building MultiAutoClicker.exe with PyInstaller...
%PY_CMD% -m PyInstaller --noconfirm --onefile --windowed --name MultiAutoClicker main.py
set "EXIT_CODE=%ERRORLEVEL%"

if %EXIT_CODE% neq 0 (
    echo.
    echo [ERROR] PyInstaller build failed with exit code %EXIT_CODE%.
    pause
    exit /b %EXIT_CODE%
)

echo.
echo [SUCCESS] Build completed: "%~dp0dist\MultiAutoClicker.exe"
pause
endlocal
