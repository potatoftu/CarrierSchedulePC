@echo off
setlocal
cd /d "%~dp0"
title Install requirements - Carrier Schedule tools
echo ============================================================
echo  Installs Python, Google Chrome, pinned Python packages,
echo  and the Playwright Chromium browser.
echo  Needs internet. Uses winget (Windows 10/11).
echo ============================================================
echo.

where winget >nul 2>&1
if errorlevel 1 (
  echo winget was not found. Update "App Installer" from the Microsoft Store,
  echo or install Python manually from https://www.python.org/downloads/
  echo (tick "Add python.exe to PATH"), then run this file again.
  pause
  exit /b 1
)

call :detect
if not defined PYCMD goto :install_python
echo Python already installed.
goto :python_ready

:install_python
echo Installing Python 3.12 ...
winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
if errorlevel 1 (
  echo Python installation failed. Install Python 3.12 manually and rerun this file.
  pause
  exit /b 1
)
call :detect
if not defined PYCMD (
  echo Python was installed but this window cannot see it yet.
  echo Close this window and run install_requirements.bat again.
  pause
  exit /b 1
)

:python_ready
%PYCMD% --version
if errorlevel 1 goto :python_error

set "HAVE_CHROME="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "HAVE_CHROME=1"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "HAVE_CHROME=1"
if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" set "HAVE_CHROME=1"
if defined HAVE_CHROME (
  echo Google Chrome already installed - skipped.
) else (
  echo Installing Google Chrome ...
  winget install -e --id Google.Chrome --silent --accept-package-agreements --accept-source-agreements
  if errorlevel 1 echo Chrome installation did not complete. Playwright may still use its own Chromium browser.
)

echo Installing pinned direct dependencies from requirements.txt ...
%PYCMD% -m pip install --disable-pip-version-check -r requirements.txt
if errorlevel 1 (
  echo.
  echo Dependency installation failed - see the messages above.
  pause
  exit /b 1
)

echo Installing the Playwright Chromium browser ...
%PYCMD% -m playwright install chromium
if errorlevel 1 (
  echo Chromium installation failed - see the messages above.
  pause
  exit /b 1
)

echo.
%PYCMD% -c "import playwright, openpyxl, pdfplumber, nodriver, bs4; print('Check OK: required packages can be imported')"
if errorlevel 1 (
  echo Dependency check failed.
  pause
  exit /b 1
)
echo.
echo Setup complete. Open Schedule_GUI.pyw, or Schedule_GUI.exe if built.
pause
exit /b 0

:python_error
echo Python could not be started. Check the Python installation and PATH.
pause
exit /b 1

:detect
set "PYCMD="
py -3 --version >nul 2>&1
if not errorlevel 1 (
  set "PYCMD=py -3"
  goto :eof
)
for /d %%D in ("%LocalAppData%\Programs\Python\Python3*") do if exist "%%D\python.exe" set PYCMD="%%D\python.exe"
for /d %%D in ("%ProgramFiles%\Python3*") do if exist "%%D\python.exe" set PYCMD="%%D\python.exe"
goto :eof
