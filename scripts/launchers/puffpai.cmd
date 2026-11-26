@echo off
rem Runs this folder's own puffpai command (the one in .venv), so .\puffpai works here with no PATH change.
rem install.ps1 copies this file next to the code (D172).
"%~dp0.venv\Scripts\puffpai.exe" %*
exit /b %errorlevel%
