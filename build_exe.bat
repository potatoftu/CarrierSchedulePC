@echo off
setlocal
cd /d "%~dp0"
title Build CarrierSchedulePC distribution

if not exist Schedule_GUI.pyw (
  echo Schedule_GUI.pyw not found in: %~dp0
  pause
  exit /b 1
)

where py >nul 2>&1
if errorlevel 1 (
  echo Python Launcher (py) was not found. Install Python 3 and rerun this script.
  pause
  exit /b 1
)

py -3 --version
if errorlevel 1 (
  echo Python 3 could not be started.
  pause
  exit /b 1
)

echo Installing the pinned build tool ...
py -3 -m pip install -r requirements-build.txt
if errorlevel 1 (
  echo Could not install the build tool.
  pause
  exit /b 1
)

set "OUT=%~dp0dist\CarrierSchedulePC"
if exist "%OUT%" rmdir /s /q "%OUT%"
mkdir "%OUT%"
if errorlevel 1 (
  echo Could not create output folder: "%OUT%"
  pause
  exit /b 1
)

echo Building the GUI launcher ...
py -3 -m PyInstaller --noconfirm --clean --onefile --noconsole --name Schedule_GUI --distpath "%OUT%" --workpath "%~dp0build\pyinstaller" --specpath "%~dp0build" Schedule_GUI.pyw
if errorlevel 1 (
  echo Build failed - see the messages above.
  pause
  exit /b 1
)

rem Include the carrier scripts and files required by the launcher in the same folder.
copy /y "*.py" "%OUT%\" >nul
if errorlevel 1 goto :copy_error
copy /y "*.pyw" "%OUT%\" >nul
if errorlevel 1 goto :copy_error
copy /y "*.xlsx" "%OUT%\" >nul
if errorlevel 1 goto :copy_error
for %%F in (install_requirements.bat clean_cache.bat build_exe.bat requirements.txt requirements-build.txt README.md README_SETUP.txt BUILD_AND_INSTALL.md) do (
  if exist "%%F" copy /y "%%F" "%OUT%\" >nul
  if errorlevel 1 goto :copy_error
)
echo.
echo Distribution created: "%OUT%"
echo NOTE: This is not a standalone application. The target PC still needs Python,
echo the packages in requirements.txt, and the Playwright Chromium browser.
pause
exit /b 0

:copy_error
echo Could not copy required distribution files.
pause
exit /b 1
