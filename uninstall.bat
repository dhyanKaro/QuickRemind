@echo off
setlocal
set "STARTUP=%APPDATA%\Microsoft\Windows\Start Menu\Programs\Startup\QuickRemind.lnk"
if exist "%STARTUP%" del "%STARTUP%"
echo Removed QuickRemind from Windows startup.
echo Your reminders database was not deleted.
echo To remove your reminders too, delete: %%LOCALAPPDATA%%\QuickRemind
pause
