@echo off
rem ---------------------------------------------------------------------------
rem  Juejinshu blind-training trainer - experience launcher (PC, Windows)
rem
rem  ASCII only on purpose: cmd.exe parses this file with the OEM code page,
rem  so UTF-8 Chinese here would be garbled and can even eat line breaks.
rem  All Chinese text is printed by tools\exp.py (it sets UTF-8 itself).
rem
rem  Double click  -> scenario menu, Enter = 1 (onboard)
rem  Command line  -> start.cmd night            (same as: python tools\exp.py night)
rem                   start.cmd train --fresh
rem                   start.cmd c                 (self-check, 7 scenarios)
rem ---------------------------------------------------------------------------
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"
title Juejinshu - experience launcher

where python >nul 2>nul
if errorlevel 1 (
  echo [ERROR] python not found in PATH.
  echo         Install Python 3.10+ and tick "Add python.exe to PATH".
  pause
  exit /b 2
)

set "SCENARIO=%~1"
if /i "%SCENARIO%"=="c" goto check
if /i "%SCENARIO%"=="check" goto check
if not "%SCENARIO%"=="" goto run

:menu
echo.
echo   Juejinshu - pick a scenario   (Enter = 1)
echo     1  onboard  home screen with parameter cards
echo     2  train    straight to the training screen
echo     3  night    night theme + training screen
echo     4  pro      short selling + T+0, 120 days
echo     5  long     full history, span unlimited
echo     6  quick    40-day round, hits expiry in 39 steps
echo     7  empty    no resource library ^(degraded state^)
echo     c  check    run all 7 scenarios and print a verdict table
echo     q  quit
echo.
set "PICK="
set /p "PICK= pick [1-7/c/q] ^> "
if not defined PICK set "PICK=1"
if /i "%PICK%"=="q" exit /b 0
if /i "%PICK%"=="c" goto check
if /i "%PICK%"=="onboard" set "SCENARIO=onboard"
if /i "%PICK%"=="train"   set "SCENARIO=train"
if /i "%PICK%"=="night"   set "SCENARIO=night"
if /i "%PICK%"=="pro"     set "SCENARIO=pro"
if /i "%PICK%"=="long"    set "SCENARIO=long"
if /i "%PICK%"=="quick"   set "SCENARIO=quick"
if /i "%PICK%"=="empty"   set "SCENARIO=empty"
if "%PICK%"=="1" set "SCENARIO=onboard"
if "%PICK%"=="2" set "SCENARIO=train"
if "%PICK%"=="3" set "SCENARIO=night"
if "%PICK%"=="4" set "SCENARIO=pro"
if "%PICK%"=="5" set "SCENARIO=long"
if "%PICK%"=="6" set "SCENARIO=quick"
if "%PICK%"=="7" set "SCENARIO=empty"
if not defined SCENARIO (
  echo unknown choice: %PICK%
  goto menu
)

:run
echo.
python tools\exp.py %SCENARIO% %2 %3 %4 %5 %6 %7 %8 %9
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [exit %RC%] read the messages above.
  pause
)
exit /b %RC%

:check
echo.
python tools\exp.py --check --all %2 %3 %4 %5 %6 %7 %8 %9
set "RC=%ERRORLEVEL%"
if not "%RC%"=="0" (
  echo.
  echo [exit %RC%] see the table above.
  pause
)
exit /b %RC%
