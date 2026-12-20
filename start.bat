@echo off
setlocal
cd /d "%~dp0"
set "PYTHON_CMD="
set "PYTHON_INSTALL_ATTEMPTED="

:find_python
where py >nul 2>nul
if not errorlevel 1 (
    py -3 --version >nul 2>nul
    if not errorlevel 1 (
        set "PYTHON_CMD=py -3"
        goto :install
    )
)
where python >nul 2>nul
if not errorlevel 1 (
    python --version >nul 2>nul
    if not errorlevel 1 (
        set "PYTHON_CMD=python"
        goto :install
    )
)
if exist "%LocalAppData%\Programs\Python\Python312\python.exe" (
    set PYTHON_CMD="%LocalAppData%\Programs\Python\Python312\python.exe"
    goto :install
)
if defined PYTHON_INSTALL_ATTEMPTED goto :python_missing
where winget >nul 2>nul
if errorlevel 1 (
    echo Windows Package Manager ^(winget^) not found.
    goto :python_missing
)
echo Python not found. Installing Python 3.12 using winget...
set "PYTHON_INSTALL_ATTEMPTED=1"
winget install --id Python.Python.3.12 --exact --scope user --silent --accept-package-agreements --accept-source-agreements
if errorlevel 1 (
    echo Automatic Python installation failed.
    goto :python_missing
)
set "PATH=%LocalAppData%\Programs\Python\Launcher;%LocalAppData%\Programs\Python\Python312;%PATH%"
goto :find_python

:python_missing
echo Install Python 3 from https://www.python.org/downloads/ and enable "Add Python to PATH".
pause
exit /b 1

:install
echo Checking and installing dependencies...
%PYTHON_CMD% -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
    echo Failed to install dependencies. Check Python, pip and internet connection.
    pause
    exit /b 1
)
echo Starting DeepSeek Agent...
%PYTHON_CMD% "%~dp0chat.py"
echo.
echo Program finished.
pause
