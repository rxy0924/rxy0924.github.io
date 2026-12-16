#!/usr/bin/env bash
# 启动网页版虚拟桌面（noVNC，端口 6080），供人工在浏览器里完成公司 SSO 登录
set -e
export DISPLAY=:99
echo "[login] 启动虚拟显示 Xvfb…"
Xvfb :99 -screen 0 1280x800x24 >/tmp/xvfb.log 2>&1 &
sleep 1
x11vnc -display :99 -forever -shared -nopw -rfbport 5900 >/tmp/x11vnc.log 2>&1 &
websockify --web /usr/share/novnc 6080 localhost:5900 >/tmp/novnc.log 2>&1 &
sleep 1
echo "[login] noVNC 已启动：在电脑浏览器打开 http://<NAS的IP>:6080/vnc.html 点“连接”即可看到桌面"
export VNC_MODE=1
export LOGIN_WAIT_SEC="${LOGIN_WAIT_SEC:-1200}"
python /app/fetch_incidents.py --login
echo "[login] 登录流程结束，登录状态已保存在 ./data/browser_profile"
