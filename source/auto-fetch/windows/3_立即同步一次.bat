@echo off
chcp 65001 >nul
cd /d "%~dp0"
python fetch_incidents.py --sync
echo.
echo 同步结束，结果记录在 sync_log.txt
pause
