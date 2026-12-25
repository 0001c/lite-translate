@echo off
cd /d "%~dp0"
where pythonw >nul 2>nul
if %errorlevel%==0 (
    start "" pythonw "%~dp0run.pyw"
) else (
    start "" /B python "%~dp0run.pyw"
)

