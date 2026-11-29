@echo off
rem In your BuildBot folder: double-click it to get the latest BuildBot from GitHub, or drop a new build's .zip on it.
rem In a new build's folder: double-click it and give your BuildBot folder, or drop your BuildBot folder on it.
rem One line on purpose: an update can replace this very file, and cmd reads a batch file line by line as it runs.
rem "call exit /b %%errorlevel%%" reads the code when it runs, after update.ps1 has ended, so its exit code is passed on.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1" %* & call exit /b %%errorlevel%%
