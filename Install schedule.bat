@echo off
rem Double-click once while signed in as Check In. Creates the twice-daily sync tasks for this account.
title Install Constant Contact sync schedule
cd /d "%~dp0"
set "RUNNER=%~dp0Run scheduled sync.bat"

echo Removing old CC sync tasks, if any...
schtasks /delete /tn "CA to CC SYNC" /f >nul 2>&1
schtasks /delete /tn "CC sync - Everyone" /f >nul 2>&1
schtasks /delete /tn "CC sync - Members" /f >nul 2>&1

echo Creating "CC sync - 1:30 AM" and "CC sync - 1:30 PM" for %USERNAME%...
schtasks /create /tn "CC sync - 1:30 AM" /tr "\"%RUNNER%\"" /sc daily /st 01:30 /it /f
if errorlevel 1 goto failed
schtasks /create /tn "CC sync - 1:30 PM" /tr "\"%RUNNER%\"" /sc daily /st 13:30 /it /f
if errorlevel 1 goto failed

schtasks /query /tn "CA to CC SYNC" >nul 2>&1 && echo NOTE: the old "CA to CC SYNC" task is still there. Delete it in Task Scheduler.
echo.
echo Done. The sync now runs at 1:30 AM and 1:30 PM while %USERNAME% is signed in.
echo To test now, run:  schtasks /run /tn "CC sync - 1:30 PM"
pause
exit /b 0

:failed
echo.
echo FAILED: Windows would not create the task. Send a screenshot of this window.
pause
exit /b 1
