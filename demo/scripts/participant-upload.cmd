@echo off
setlocal
where py >nul 2>nul
if %ERRORLEVEL%==0 (
  py -3 "%~dp0participant_upload.py" %*
) else (
  python "%~dp0participant_upload.py" %*
)
