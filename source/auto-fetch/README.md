# 事故调查清单 · 自动抓取说明

脚本抓取 `excel_extracts_events.cfm`（功能化学品 / 站点 C=1853 / SD=6443），按状态分别查询：草稿、上报中、调查中、审批中、已结束，并保留全量查询补充作废记录。解析时仅保留“单元/主项”包含 DIBK 的记录，以“事件ID”为主键增量合并到云端清单；事故标题末尾追加“事件ID:####”。同时访问 `estatus.cfm`，按每个事故实际显示的流程条动态识别当前环节，不写死环节数量（兼容 8 环节、非高潜未遂、作废等不同流程）。

## 文件说明

| 文件 | 用途 |
|---|---|
| `fetch_incidents.py` | 主脚本（抓取 / 解析 / 合并 / 写入云端） |
| `nas/` | NAS Docker 部署：容器内 openconnect 拨 VPN + Playwright 抓取 + 每30分钟调度 |
| `windows/` | Windows 本地运行与计划任务脚本 |

> 部署前请先把 `fetch_incidents.py` 复制到 `nas/` 或 `windows/` 目录（两者按同目录文件构建/调用）。NAS 示例：`cp source/auto-fetch/fetch_incidents.py source/auto-fetch/nas/`。

## NAS（Docker）部署

见 `nas/README_NAS.md`。容器内常驻调度 `run_schedule.py` 默认每 30 分钟抓取一次（整点/半点对齐，可用 `SYNC_INTERVAL_MIN` 调整）。`SKIP_VPN=1` 时直连，不拨 VPN。

## 字段与合并规则

- 主键：源表 `事件ID` → `id = src<事件ID>`；网页人工新增记录（id 以 r 开头）不受影响。
- 自动更新字段：事故标题、事故等级、事故提报人、提报班组、事故发生时间、事故提报时间、调查小组成员、调查组长、原表状态、是否过期、当前进度（来自 estatus.cfm 流程条当前环节，抓取失败时保留旧值）。
- 人工补填保护：已填写的“事故调查截止日期”“事故调查结束时间”“事故暂定调查时间”不会被覆盖；新记录首次导入时按分级规则自动估算截止日期（未遂/五级 10 个工作日、四级 20 个工作日、三级及以上 30 个工作日，仅跳过周末）。
- 状态：作废不提醒；已结束/已关闭为已结束；草稿、上报中、调查中、审批中分别统计展示。

## 常用命令

```bash
python fetch_incidents.py --login                # 首次登录，保存会话
python fetch_incidents.py --sync                 # 抓取并同步
python fetch_incidents.py --sync --dry-run       # 只比对，不写云端
python fetch_incidents.py --inspect-progress     # 遍历云端所有事故，枚举流程条状态（不改云端）
python fetch_incidents.py --import-file xx.xlsx  # 本地导出表离线同步
```

> 登录状态保存在 `browser_profile/`，切勿提交到仓库。
