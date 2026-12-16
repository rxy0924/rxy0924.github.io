@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 正在安装 Python 依赖（playwright / requests / xlrd）...
python -m pip install --upgrade pip
python -m pip install playwright requests xlrd
echo 正在下载 Chromium 浏览器（首次约 100MB，请稍等）...
python -m playwright install chromium
echo.
echo 安装完成！下一步请双击 2_首次登录.bat
pause
