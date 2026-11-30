@echo off
rem Builds Schedule_GUI.exe from Schedule_GUI.pyw (run this on your Windows PC).
rem Needs Python installed. The .exe only holds the window; the carrier scripts still run with your Python.
cd /d "%~dp0"
if not exist Schedule_GUI.pyw (
  echo Schedule_GUI.pyw not found in this folder.
  pause
  exit /b 1
)
py -m pip install --upgrade pyinstaller
py -m PyInstaller --onefile --noconsole --clean --name Schedule_GUI Schedule_GUI.pyw
if exist dist\Schedule_GUI.exe (
  copy /y dist\Schedule_GUI.exe Schedule_GUI.exe >nul
  echo.
  echo Done: %~dp0Schedule_GUI.exe
) else (
  echo Build failed - see the messages above.
)
pause
