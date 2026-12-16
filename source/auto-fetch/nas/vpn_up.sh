#!/usr/bin/env bash
# 在容器内用 openconnect 拨通 Cisco AnyConnect 兼容 VPN
set -u
if [ "${SKIP_VPN:-0}" = "1" ]; then echo "[vpn] SKIP_VPN=1，直连"; exit 0; fi

SERVER="${VPN_SERVER:-vpn.whchem.com}"
USER_="${VPN_USER:?请在 .env 里配置 VPN_USER}"
PASS_="${VPN_PASS:?请在 .env 里配置 VPN_PASS}"
PROTO="${VPN_PROTOCOL:-anyconnect}"
EXTRA="${VPN_EXTRA_ARGS:-}"

echo "[vpn] 检查内网是否已经可达…"
if curl -4 -s -m 6 -o /dev/null -w "%{http_code}" "https://whchem.gensuite.cn/" 2>/dev/null | grep -qE "^(200|301|302|403)$"; then
  echo "[vpn] 无需拨号，已能访问 whchem.gensuite.cn"
  exit 0
fi

pkill -f "openconnect.*$SERVER" 2>/dev/null || true
echo "[vpn] 正在连接 $SERVER ($PROTO) …"
mkdir -p /tmp/vpnc
# openconnect 后台运行并写入 pid；密码从标准输入传入
printf '%s' "$PASS_" | openconnect --protocol="$PROTO" --user="$USER_" --passwd-on-stdin --non-inter \
  --pid-file=/tmp/vpn.pid --background $EXTRA "$SERVER"
rc=$?
if [ $rc -ne 0 ]; then
  echo "[vpn] openconnect 启动失败（退出码 $rc）。常见原因：账号密码错误、需要短信/令牌二次验证、或服务器不接受 openconnect 协议。"
  exit $rc
fi

echo "[vpn] 等待 tun0 建立…"
ok=0
for i in $(seq 1 30); do
  sleep 1
  if ip link show tun0 >/dev/null 2>&1 && ip addr show tun0 | grep -q "inet "; then ok=1; break; fi
done
if [ $ok -ne 1 ]; then
  echo "[vpn] 30 秒内未建立 tun0，可能认证未通过（MFA/证书/协议不兼容）。"
  cat /tmp/openconnect.log 2>/dev/null | tail -20
  exit 1
fi

# 有些环境需要把公司网段路由明确指向 tun0（vpnc-script 一般会自动加，这里做兜底）
for net in 10.0.0.0/8 172.16.0.0/12 192.168.0.0/16; do
  ip route replace "$net" dev tun0 2>/dev/null || true
done

echo "[vpn] 验证内网可达性…"
code=$(curl -4 -s -m 15 -o /dev/null -w "%{http_code}" "https://whchem.gensuite.cn/" 2>/dev/null)
echo "[vpn] whchem.gensuite.cn 返回 HTTP $code"
if ! echo "$code" | grep -qE "^(200|301|302|403)$"; then
  echo "[vpn] VPN 已连上但内网仍不可达，请检查 DNS / 路由 / 是否被接入策略限制。"
  exit 1
fi
echo "[vpn] VPN 连接成功"
