@echo off
cd /d "%~dp0"
start "" pythonw -m meridian
if errorlevel 1 python -m meridian
