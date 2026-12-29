@echo off
rem MultiSpeakerMixer console launcher: starts the loopback server and opens a normal
rem (never always-on-top) Edge/Chrome app window. Uses pythonw so no console stays open.
setlocal
set "MSM_ROOT=%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
  start "" pythonw "%MSM_ROOT%launch_console.py" %*
) else (
  start "" /min python "%MSM_ROOT%launch_console.py" %*
)
endlocal
