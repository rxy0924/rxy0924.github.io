@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 即将打开浏览器，请用公司账号登录 EHS 系统（扫码或账号密码）。
echo 登录成功并看到 EHS 页面后，回到本窗口按回车。
python fetch_incidents.py --login
pause
