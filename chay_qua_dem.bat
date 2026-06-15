@echo off
REM ============================================================
REM  Chay nhieu video qua dem bang CLI (an toan, khong can trinh duyet)
REM  Cach dung:
REM    1) Mo file links.txt, dan link vao - moi dong 1 link
REM    2) Double-click file nay
REM  Ket qua nam trong thu muc output\, nhat ky trong log_qua_dem.txt
REM ============================================================
chcp 65001 >nul
setlocal enabledelayedexpansion
set PYTHONUTF8=1
cd /d "%~dp0"

REM ===== TUY CHINH TUY CHON AP CHO MOI VIDEO (sua dong duoi) =====
set OPTS=--unique --auto-hook --trim-silence --seo
REM Vi du them: --keep-music --auto-gender --aspect 9:16 --quality 1080
REM ==============================================================

set VENV=%~dp0.venv\Scripts\python.exe
set LINKS=%~dp0links.txt
set LOG=%~dp0log_qua_dem.txt

if not exist "%LINKS%" (
  echo Khong thay links.txt. Tao file links.txt, moi dong 1 link roi chay lai.
  pause
  exit /b 1
)

echo Tat che do ngu cua may trong luc chay...
powercfg /change standby-timeout-ac 0 >nul 2>&1
powercfg /change monitor-timeout-ac 0 >nul 2>&1

echo ===== Bat dau luc %date% %time% ===== > "%LOG%"

set /a i=0
for /f "usebackq eol=; tokens=* delims=" %%L in ("%LINKS%") do (
  if not "%%L"=="" (
    set /a i+=1
    echo.
    echo ===== VIDEO !i! : %%L =====
    echo. >> "%LOG%"
    echo ===== VIDEO !i! : %%L ===== >> "%LOG%"
    "%VENV%" "%~dp0remake.py" "%%L" %OPTS% --name video_!i! >> "%LOG%" 2>&1
  )
)

echo.
echo ===== XONG TAT CA !i! VIDEO =====
echo Ket qua: thu muc output\   ^|   Nhat ky: log_qua_dem.txt
echo ===== Xong luc %date% %time% ===== >> "%LOG%"
pause
