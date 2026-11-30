@echo off
setlocal
title Install requirements - Carrier Schedule tools
echo ============================================================
echo  Installs: Python, Google Chrome, playwright, openpyxl,
echo            pdfplumber, nodriver, beautifulsoup4 and the Playwright Chromium browser.
echo  Needs internet. Uses winget (Windows 10/11).
echo ============================================================
echo.

where winget >nul 2>&1
if errorlevel 1 (
  echo winget was not found. Update "App Installer" from the Microsoft Store,
  echo or install Python manually from https://www.python.org/downloads/
  echo ^(tick "Add python.exe to PATH"^), then run this file again.
  pause
  exit /b 1
)

rem ---------- 1. Python ----------
call :detect
if defined PYCMD goto :have_python
echo [1/5] Installing Python 3.12 ...
winget install -e --id Python.Python.3.12 --silent --accept-package-agreements --accept-source-agreements
call :detect
if not defined PYCMD (
  echo.
  echo Python was installed but this window cannot see it yet.
  echo Close this window and double-click install_requirements.bat again.
  pause
  exit /b 1
)
goto :python_ready
:have_python
echo [1/5] Python already installed - skipped.
:python_ready
%PYCMD% --version

rem ---------- 2. Google Chrome ----------
set "HAVE_CHROME="
if exist "%ProgramFiles%\Google\Chrome\Application\chrome.exe" set "HAVE_CHROME=1"
if exist "%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe" set "HAVE_CHROME=1"
if exist "%LocalAppData%\Google\Chrome\Application\chrome.exe" set "HAVE_CHROME=1"
if defined HAVE_CHROME (
  echo [2/5] Google Chrome already installed - skipped.
) else (
  echo [2/5] Installing Google Chrome ...
  winget install -e --id Google.Chrome --silent --accept-package-agreements --accept-source-agreements
)

rem ---------- 3. Python packages ----------
echo [3/5] Updating pip ...
%PYCMD% -m pip install --upgrade pip --quiet --disable-pip-version-check
echo [4/5] Installing playwright, openpyxl, pdfplumber, nodriver, beautifulsoup4 ...
%PYCMD% -m pip install --upgrade playwright openpyxl pdfplumber nodriver beautifulsoup4 --disable-pip-version-check
if errorlevel 1 (
  echo.
  echo pip install failed - see the messages above.
  pause
  exit /b 1
)

rem ---------- 5. Playwright Chromium ----------
echo [5/5] Installing the Playwright Chromium browser ...
%PYCMD% -m playwright install chromium
if errorlevel 1 (
  echo.
  echo Chromium install failed - see the messages above.
  pause
  exit /b 1
)

rem ---------- check ----------
echo.
%PYCMD% -c "import playwright, openpyxl, pdfplumber, nodriver, bs4; print('Check OK: playwright, openpyxl, pdfplumber, nodriver, beautifulsoup4 can be imported')"
if errorlevel 1 (
  echo Check FAILED - one of the packages cannot be imported.
  pause
  exit /b 1
)
echo.
echo All done. You can now open Schedule_GUI.exe ^(or py all.py^).
pause
exit /b 0

rem ---------- find a working Python ----------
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
