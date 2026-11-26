@echo off
rem BuildBot setup for Windows: double-click this. It runs install.ps1 next to it, with whatever you pass.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0install.ps1" %*
exit /b %errorlevel%
