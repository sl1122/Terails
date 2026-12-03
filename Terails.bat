@echo off
cd /d "%~dp0"
start "" pythonw -m terails
if errorlevel 1 python -m terails
