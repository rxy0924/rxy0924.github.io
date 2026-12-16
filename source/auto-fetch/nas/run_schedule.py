#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""NAS 容器内常驻调度：按 SYNC_INTERVAL_MIN（默认 30 分钟）抓取一次，整点/半点对齐"""
import datetime as dt
import os
import subprocess
import sys
import time

try:
    INTERVAL_MIN = max(1, int(os.environ.get("SYNC_INTERVAL_MIN", "30")))
except ValueError:
    INTERVAL_MIN = 30


def next_run(now):
    """返回下一个整点/半点对齐的抓取时间（按 INTERVAL_MIN 分钟间隔）"""
    base = now.replace(hour=0, minute=0, second=0, microsecond=0)
    step = INTERVAL_MIN * 60
    elapsed = (now - base).total_seconds()
    slots = int(elapsed // step) + 1
    return base + dt.timedelta(seconds=slots * step)


def vpn_alive():
    try:
        r = subprocess.run(["ip", "link", "show", "tun0"], capture_output=True, timeout=5)
        return r.returncode == 0
    except Exception:
        return False


def main():
    print(f"[sched] 每 {INTERVAL_MIN} 分钟抓取一次（整点/半点对齐），调度启动", flush=True)
    while True:
        nxt = next_run(dt.datetime.now())
        wait = (nxt - dt.datetime.now()).total_seconds()
        print(f"[sched] 下次抓取 {nxt:%Y-%m-%d %H:%M:%S}（等待 {max(0, int(wait))} 秒）", flush=True)
        while True:
            remaining = (nxt - dt.datetime.now()).total_seconds()
            if remaining <= 0:
                break
            time.sleep(min(remaining, 30))
        try:
            if os.environ.get("SKIP_VPN", "0") != "1":
                subprocess.run(["/app/vpn_up.sh"], timeout=120)  # 内部会先测内网可达性，不通才重新拨号
            print(f"[sched] {dt.datetime.now():%H:%M:%S} 开始抓取", flush=True)
            subprocess.run([sys.executable, "/app/fetch_incidents.py", "--sync"], timeout=300)
        except Exception as e:
            print(f"[sched] 本次抓取异常：{e}", flush=True)
        time.sleep(1)


if __name__ == "__main__":
    main()
