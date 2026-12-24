@echo off
rem Double-click to remove everything this project installed on Windows (VM, Hyper-V switch, face data, this folder).
rem Re-launches itself as administrator so the Hyper-V switch can be removed too.
net session >nul 2>&1 || (powershell -NoProfile -Command "Start-Process -Verb RunAs -FilePath '%~f0'" & exit /b)
rem One line on purpose: uninstall.ps1 deletes this .bat, and cmd reads a .bat line by line.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp05g-door-access\win\uninstall.ps1" & pause & exit /b
