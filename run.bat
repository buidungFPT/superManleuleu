@echo off
REM Tien ich chay nhanh: keo tha hoac go link
REM Vi du:  run.bat "https://www.bilibili.com/video/BVxxxx"  ten_video
chcp 65001 >nul
set PYTHONUTF8=1
set VENV=%~dp0.venv\Scripts\python.exe

if "%~1"=="" (
  echo Cach dung: run.bat "LINK_HOAC_FILE" [ten_output]
  echo   vi du: run.bat "https://www.bilibili.com/video/BVxxxx" video1
  exit /b 1
)

set NAME=%~2
if "%NAME%"=="" set NAME=output

"%VENV%" "%~dp0remake.py" "%~1" --name "%NAME%" %3 %4 %5 %6
pause
