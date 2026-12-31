@echo off
setlocal
cd /d "%~dp0"
set "APP_DIR=%~dp0"
set "VENV_PY=%APP_DIR%.venv\Scripts\python.exe"
set "VENV_PYW=%APP_DIR%.venv\Scripts\pythonw.exe"

echo.
echo  QuickRemind - setup
echo ====================

where py >nul 2>nul
if errorlevel 1 (
  echo Python Launcher was not found.
  echo Install 64-bit Python 3.11-3.15 from https://www.python.org/downloads/windows/
  echo During setup, enable the Python Launcher option.
  pause
  exit /b 1
)

if not exist "%VENV_PY%" (
  echo Creating a private Python environment...
  py -3 -m venv "%APP_DIR%.venv"
  if errorlevel 1 goto :failed
)

echo Installing QuickRemind packages...
"%VENV_PY%" -m pip install --upgrade pip
if errorlevel 1 goto :failed
"%VENV_PY%" -m pip install -r "%APP_DIR%requirements.lock"
if errorlevel 1 goto :failed

echo Creating a shortcut in your Windows Startup folder...
set "QR_APP_DIR=%APP_DIR%"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$w=New-Object -ComObject WScript.Shell; $p=Join-Path $env:APPDATA 'Microsoft\Windows\Start Menu\Programs\Startup\QuickRemind.lnk'; $s=$w.CreateShortcut($p); $s.TargetPath=(Join-Path $env:QR_APP_DIR '.venv\Scripts\pythonw.exe'); $s.Arguments=('\"' + (Join-Path $env:QR_APP_DIR 'app.pyw') + '\"'); $s.WorkingDirectory=$env:QR_APP_DIR; $s.Description='QuickRemind background reminder app'; $s.Save()"
if errorlevel 1 echo Warning: startup shortcut could not be created. You can still start QuickRemind manually.

echo.
echo Setup complete. QuickRemind will start now and at future Windows sign-ins.
start "" "%VENV_PYW%" "%APP_DIR%app.pyw"
echo.
echo Global hotkey: Ctrl + Alt + Space
echo Click the QuickRemind tray icon anytime to open your reminder list.
echo.
pause
exit /b 0

:failed
echo.
echo Setup failed. Check the error above and try install.bat again.
pause
exit /b 1
