@echo off
chcp 65001 >nul
cd /d "%~dp0"
schtasks /Create /F /TN "事故清单每日自动抓取" /SC DAILY /ST 08:30 /TR "\"%~dp0run_sync.bat\""
schtasks /Create /F /TN "事故清单每日自动抓取-下午补抓" /SC DAILY /ST 13:30 /TR "\"%~dp0run_sync.bat\""
echo.
echo 已创建每天 08:30、13:30 两次自动抓取，抓取结果会同步到微信群公告里的清单网页。
echo 查看日志：sync_log.txt
echo 取消定时任务：
echo   schtasks /Delete /TN "事故清单每日自动抓取" /F
echo   schtasks /Delete /TN "事故清单每日自动抓取-下午补抓" /F
pause
