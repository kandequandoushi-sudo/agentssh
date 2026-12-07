@echo off
setlocal EnableExtensions
title rsh launcher
set "RSH_BIN=%USERPROFILE%\.rsh\bin\rsh-start.cmd"
if exist "%RSH_BIN%" (
    call "%RSH_BIN%"
    goto :eof
)
echo [rsh] Not installed yet. Running install.ps1 (one-time)...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1"
if exist "%RSH_BIN%" (
    call "%RSH_BIN%"
) else (
    echo [rsh] Install did not complete. Check the errors above.
    pause
)