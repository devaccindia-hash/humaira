@echo off
REM Double-click to start Humaira, or run from a terminal.
REM   Humaira.bat              -> the mode set in config.yaml (default: wake_word)
REM   Humaira.bat text         -> type to her
REM   Humaira.bat push_to_talk -> press Enter, then speak
REM   Humaira.bat wake_word    -> hands-free ("Humaira ...")
REM
REM She runs under a watchdog (humaira.supervisor): if she ever crashes or is
REM killed, she is relaunched automatically. To stop for good, quit her normally
REM (type quit, or press Esc on her window) - a clean exit ends the watchdog.
cd /d "%~dp0"
if "%~1"=="" (
    python -m humaira.supervisor
) else (
    python -m humaira.supervisor --mode %1
)
pause
