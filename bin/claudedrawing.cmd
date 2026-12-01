@echo off
setlocal
set PYTHONUTF8=1
python "%~dp0..\scripts\app.py" %*
exit /b %ERRORLEVEL%
