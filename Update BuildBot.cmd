@echo off
rem Updates the BuildBot you already have to the build this file came with: double-click it, or drop your BuildBot folder on it.
rem One line on purpose: an update can replace this very file, and cmd reads a batch file line by line as it runs.
rem "call exit /b %%errorlevel%%" reads the code when it runs, after update.ps1 has ended, so its exit code is passed on.
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0update.ps1" %* & call exit /b %%errorlevel%%
