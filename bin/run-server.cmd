@echo off
setlocal
set "SCRIPT_DIR=%~dp0"
for %%I in ("%SCRIPT_DIR%..") do set "PLUGIN_ROOT=%%~fI"
set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"

set "PYTHON_BIN=%PLUGIN_ROOT%\.venv\Scripts\python.exe"
if exist "%PYTHON_BIN%" (
  "%PYTHON_BIN%" -uB "%PLUGIN_ROOT%\server\hub_server.py" %*
  exit /b %ERRORLEVEL%
)

where py >nul 2>&1
if %ERRORLEVEL%==0 (
  py -3 -uB "%PLUGIN_ROOT%\server\hub_server.py" %*
  exit /b %ERRORLEVEL%
)

python -uB "%PLUGIN_ROOT%\server\hub_server.py" %*
exit /b %ERRORLEVEL%
