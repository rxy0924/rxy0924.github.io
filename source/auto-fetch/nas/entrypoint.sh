#!/usr/bin/env bash
set -e
MODE="${1:-daemon}"
case "$MODE" in
  login)
    if [ "${SKIP_VPN:-0}" != "1" ]; then /app/vpn_up.sh; fi
    exec /app/login_vnc.sh
    ;;
  once)
    if [ "${SKIP_VPN:-0}" != "1" ]; then /app/vpn_up.sh; fi
    cd /app && exec python /app/fetch_incidents.py --sync
    ;;
  daemon|*)
    if [ "${SKIP_VPN:-0}" != "1" ]; then
      /app/vpn_up.sh || echo "[boot] VPN 本次未连上，稍后由定时任务重试"
    fi
    cd /app && exec python /app/run_schedule.py
    ;;
esac
