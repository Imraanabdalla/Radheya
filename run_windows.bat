@echo off
rem Sets everything up on the first run, then starts the assistant.
rem   run_windows.bat            desktop window
rem   run_windows.bat --check    find out why something doesn't work   (all options: --help)
setlocal EnableExtensions
title Radheya
cd /d "%~dp0"
set "PY=.venv\Scripts\python.exe"
set "MARK=.venv\installed-requirements.txt"
set "SUITABLE=import sys; sys.exit(not ((3, 11) <= sys.version_info[:2] <= (3, 13) and sys.maxsize > 2**32))"

if not exist "%PY%" goto :create
"%PY%" -c "%SUITABLE%" >nul 2>&1
if not errorlevel 1 goto :install
echo The folder .venv belongs to a Python version that doesn't work with all packages. Setting it aside.
ren ".venv" ".venv_old_%RANDOM%" || goto :failed

:create
set "FOUND="
for %%V in (3.12 3.13 3.11) do if not defined FOUND (
    py -%%V -c "%SUITABLE%" >nul 2>&1 && set "FOUND=py -%%V"
)
if not defined FOUND python -c "%SUITABLE%" >nul 2>&1 && set "FOUND=python"
if not defined FOUND goto :nopython
echo Creating the Python environment with %FOUND% ...
%FOUND% -m venv .venv || goto :failed

:install
rem Nothing to do if exactly these requirements were installed before.
fc /b requirements.txt "%MARK%" >nul 2>&1 && goto :settings
echo Installing packages. The first time this takes a few minutes ...
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt -c requirements.lock
if not errorlevel 1 goto :installed
echo.
echo Trying again with the newest versions ...
"%PY%" -m pip install --disable-pip-version-check -r requirements.txt || goto :failed
:installed
copy /y requirements.txt "%MARK%" >nul

:settings
if exist ".env" goto :run
copy .env.example .env >nul
echo.
echo A settings file .env was created. Add at least one AI key to it, save it, and press
echo "Re-check providers" in the Settings tab. Without a key only built-in commands work.
start "" notepad.exe .env

:run
"%PY%" main.py %*
if errorlevel 1 goto :stopped
exit /b 0

:nopython
echo.
echo Python 3.12 is needed (3.11 and 3.13 work as well; 3.14 and newer don't yet).
echo Install it from https://www.python.org/downloads/ or with this command, then run this file again:
echo     winget install Python.Python.3.12
goto :end

:failed
echo.
echo The installation did not finish. The reason is in the messages above.
echo Check your internet connection and run this file again.
goto :end

:stopped
echo.
echo The assistant ended with a problem. Details are above and in data\logs\assistant.log
echo To check your setup:  run_windows.bat --check
:end
pause
exit /b 1
