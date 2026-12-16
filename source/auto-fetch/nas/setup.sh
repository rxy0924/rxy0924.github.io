#!/usr/bin/env bash
# NAS 上首次准备：创建持久化目录、复制 .env、构建镜像
set -e
cd "$(dirname "$0")"
mkdir -p data/browser_profile data/exports
touch data/sync_log.txt
[ -f .env ] || { cp .env.example .env; echo "已生成 .env，请先编辑填入 VPN_USER / VPN_PASS 后再运行本脚本。"; exit 0; }
docker compose build
echo "构建完成。接下来执行：docker compose run --rm -p 6080:6080 shigu-sync login"
