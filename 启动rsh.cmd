@echo off
setlocal EnableExtensions
title rsh launcher
set "RSH_HOME=%USERPROFILE%\.rsh"
set "RSH_GUI=%RSH_HOME%\bin\rsh-gui.cmd"
set "RSH_EXE=%RSH_HOME%\bin\rsh.exe"
set "RSH_CLI=%RSH_HOME%\bin\rsh.cmd"

if exist "%RSH_GUI%" (
    call "%RSH_GUI%"
    goto :eof
)
if exist "%RSH_EXE%" (
    start "" "%RSH_EXE%" gui
    goto :eof
)
if exist "%RSH_CLI%" (
    call "%RSH_CLI%" start
    goto :eof
)

echo [rsh] Not installed yet. Running install.ps1 (one-time)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
if exist "%RSH_GUI%" (
    call "%RSH_GUI%"
    goto :eof
)
if exist "%RSH_EXE%" (
    start "" "%RSH_EXE%" gui
    goto :eof
)
if exist "%RSH_CLI%" (
    call "%RSH_CLI%" start
    goto :eof
)
echo [rsh] Install did not complete. Check the errors above.
pause
