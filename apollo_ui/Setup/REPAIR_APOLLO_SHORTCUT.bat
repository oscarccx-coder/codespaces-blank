@echo off
setlocal EnableExtensions
title Apollo - Repair desktop shortcut
choice /C YN /N /M "Replace the Apollo and Apollo Setup desktop shortcuts for this installation? [Y/N]: "
if errorlevel 2 exit /b 0
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0create_shortcuts.ps1"
if errorlevel 1 (
    echo [ERROR] Shortcut repair failed.
    pause
    exit /b 1
)
echo [OK] Start Apollo from the updated desktop shortcut. No CMD window is needed.
pause
