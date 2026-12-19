# DIBK工序事故调查清单

事故调查清单网页版（单文件 HTML）及自动抓取同步源码。

- 线上网页：https://rxy0924.github.io/
- `index.html`：GitHub Pages 发布的页面（自动加载网页源码）
- `source/web/事故调查清单.html`：网页可读源码
- `source/auto-fetch/fetch_incidents.py`：事故数据抓取、解析与云端合并脚本
- `source/auto-fetch/nas/`：NAS Docker 部署文件（openconnect + Playwright，每30分钟抓取）
- `source/auto-fetch/windows/`：Windows 本地运行脚本

抓取规则：按草稿、上报中、调查中、审批中、已结束 5 类状态分别查询，在“单元/主项”列筛选 DIBK，标题末尾追加“事件ID:####”；同时访问 estatus.cfm 流程条，抓取当前环节（草稿 / 第一审批人审批 / 第二审批人审批 / 分配调查组长 / 调查报告草稿 / 调查第一审批人审批 / 调查第二审批人审批 / 事故报告关闭）显示在详情卡片顶部。

> 部署提示：`nas/` 的 Dockerfile 与 `windows/` 的批处理均按同目录调用 `fetch_incidents.py`。部署前先将 `source/auto-fetch/fetch_incidents.py` 复制到对应目录（NAS 可执行 `cp ../fetch_incidents.py .`）。

部署前请根据 `.env.example` 创建自己的 `.env`，不要将真实账号密码提交到仓库。
