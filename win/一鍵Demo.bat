@echo off
rem Double-click to run the demo without a Pi 4: laptop camera + simulated lock inside the VM (still over 5G).
rem Same as: powershell -ExecutionPolicy Bypass -File 5g-door-access\win\demo.ps1
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp05g-door-access\win\demo.ps1"
pause
