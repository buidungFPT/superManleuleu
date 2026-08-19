@echo off
REM Mo giao dien web cua tool
chcp 65001 >nul
set PYTHONUTF8=1
"%~dp0.venv\Scripts\python.exe" "%~dp0gui.py"
pause
