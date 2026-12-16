# NAS 版部署：Docker 容器内定时抓取

容器 `shigu-sync` 内运行 Playwright 无头浏览器抓取 EHS 导出表，默认每 30 分钟执行一次（整点/半点对齐）；首次登录可通过 noVNC 完成，登录状态保存在 NAS 本地。

## 目录准备

仓库里的 `fetch_incidents.py` 统一放在 `source/auto-fetch/` 下，部署前先复制到 `nas/` 目录（与 Dockerfile 同级）：

```bash
cp source/auto-fetch/fetch_incidents.py source/auto-fetch/nas/
```

## 一、准备（在 NAS 上）

1. NAS 已安装 Docker / Compose。
2. 把整个 `nas/` 目录复制到 NAS，例如 `/vol1/docker/shigu-auto/`。
3. 进入目录创建环境变量文件：
   ```bash
   cp .env.example .env
   chmod 600 .env
   ```
   编辑 `.env`：
   ```
   VPN_USER=你的VPN账号
   VPN_PASS=你的VPN密码
   SYNC_INTERVAL_MIN=30
   ```
   如果容器所在网络已能直连内网，可设置 `SKIP_VPN=1` 跳过拨号。
4. 运行 `./setup.sh` 创建 `data/` 目录并构建镜像（首次会拉取 Chromium 依赖）。

## 二、首次登录（只需一次）

```bash
docker compose run --rm -p 6080:6080 shigu-sync login
```

- 容器内会启动 noVNC，浏览器打开 `http://NAS的IP:6080/vnc.html` 点“连接”。
- 在虚拟桌面的浏览器里完成公司 SSO 登录并进入 EHS 页面，脚本会自动检测并保存登录状态到 `data/browser_profile/`。

## 三、测试并启动

```bash
# 手动跑一次抓取
 docker compose run --rm shigu-sync once
 tail -n 20 data/sync_log.txt

# 启动常驻调度（默认每 30 分钟）
docker compose up -d --build
 docker logs -f shigu-sync
```

日志出现 `[sched] 每 30 分钟抓取一次（整点/半点对齐），调度启动` 即正常。网页 https://rxy0924.github.io/ 会定时拉取云端更新。

## 常见问题

- **登录过期**：日志出现“登录已失效”→ 重新执行一次“二、首次登录”。
- **修改抓取间隔**：改 `.env` 的 `SYNC_INTERVAL_MIN`，然后 `docker compose up -d --force-recreate`。
- **修改脚本**：改 `fetch_incidents.py` 后执行 `docker compose up -d --build`。
- **清理导出**：`data/exports/` 会保存每次导出表；如占用较多可定期清理旧文件，容器运行不依赖历史导出。
