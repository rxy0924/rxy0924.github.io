FROM python:3.11-slim-bookworm

ENV DEBIAN_FRONTEND=noninteractive \
    TZ=Asia/Shanghai \
    PYTHONUNBUFFERED=1 \
    WHCHEM_CHROME=/usr/bin/chromium

# openconnect 连公司 VPN；chromium 为 Debian arm64 原生版；xvfb/x11vnc/novnc 仅首次登录用
RUN apt-get update && apt-get install -y --no-install-recommends \
      openconnect vpnc-scripts iproute2 ca-certificates curl \
      chromium fonts-noto-cjk \
      xvfb x11vnc novnc websockify tini \
 && rm -rf /var/lib/apt/lists/*

RUN pip install --no-cache-dir playwright==1.49.1 requests xlrd

WORKDIR /app
COPY fetch_incidents.py run_schedule.py entrypoint.sh vpn_up.sh login_vnc.sh /app/
RUN chmod +x /app/*.sh

RUN mkdir -p /app/browser_profile /app/exports

ENTRYPOINT ["/usr/bin/tini","--","/app/entrypoint.sh"]
CMD ["daemon"]
