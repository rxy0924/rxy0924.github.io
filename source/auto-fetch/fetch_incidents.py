#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
事故调查清单 · 每日自动抓取同步脚本（WHChem EHS excel_extracts_events）

常用命令：
  python fetch_incidents.py --login               首次登录：打开浏览器人工登录一次（带记忆浏览器配置）
  python fetch_incidents.py --sync                抓取 01-Jan-2026 至今天的本装置事故，增量合并到云端清单
  python fetch_incidents.py --sync --dry-run      只抓取比对、打印差异，不写入云端
  python fetch_incidents.py --import-file xx.xlsx 用本地已下载的导出表离线同步（不访问内网）
  python fetch_incidents.py --selftest            自检：解析内置样例校验字段映射

说明：
  - 依赖：pip install playwright requests && playwright install chromium
  - 登录状态保存在脚本同目录 browser_profile/ 里；失效时 --sync 会给出提示，重新 --login 即可
  - 合并规则：以源表“事件ID”为主键（id=src<事件ID>），新增则追加，已存在则更新源表字段；
    页面上人工补填的“事故调查截止日期/结束时间/暂定调查时间”不会被覆盖
  - 状态规则：O列“作废” → 标记作废、不提醒；Z列“否”且状态为已关闭/调查审批 → 已结束；
    其余（Z列“是”或仍在调查中的）→ 调查中，按截止日提醒
"""
import argparse
import datetime as dt
import json
import os
import re
import sys
import time
import zipfile
import xml.etree.ElementTree as ET
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
PROFILE_DIR = BASE_DIR / "browser_profile"
EXPORTS_DIR = BASE_DIR / "exports"
LOG_FILE = BASE_DIR / "sync_log.txt"

STORE_KEY = "shigu-qingdan-5410f7f160b0d6eae33e"
API_READ = f"https://textdb.online/{STORE_KEY}"
API_UPDATE = "https://textdb.online/update"

ESTATUS_URL = (
    "https://whchem.gensuite.cn/WHChem/ehs/measure/estatus.cfm"
    "?Org=1&Loc=%E5%8A%9F%E8%83%BD%E5%8C%96%E5%AD%A6%E5%93%81&ID={src_id}"
)
EXPORT_URL = (
    "https://whchem.gensuite.cn/WHChem/ehs/measure/excel_extracts_events.cfm"
    "?getdata=y&Org=1&Loc=%E5%8A%9F%E8%83%BD%E5%8C%96%E5%AD%A6%E5%93%81&Crit=Yes&Scope=Site"
    "&DS={ds}&DE={de}&DS1=&DE1=&DS2=&DE2=&CG=&Search=&eventStatus={status}&WR=&sortby=assocevent"
    "&C=1853&SD=6443&Location_Type=&archiveEvents=no&gso=1&AR=0"
)
# 按状态分别查询；最后一个是全量兜底，只用来补充“作废”状态
STATUS_QUERIES = [
    ("draft", "draft", "草稿"),
    ("reporting", "firstRptApprover,secondRptApprover,thirdRptApprover", "上报中"),
    ("investigating", "designateLead,investigationDraft", "调查中"),
    ("approval", "firstInvestApprover,secondInvestApprover", "审批中"),
    ("done", "eventRptClosed", "已结束"),
    ("all", "", None),
]
LOOKBACK_DAYS = 30   # 兼容旧配置；默认抓取窗口为当年 1 月 1 日至今天

MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

LEVEL_MAP = {
    "未遂事故": "未遂事故", "5级": "五级事故", "五级事故": "五级事故",
    "4级": "四级事故", "四级事故": "四级事故", "3级": "三级事故", "三级事故": "三级事故",
    "2级": "二级事故", "二级事故": "二级事故", "1级": "一级事故", "一级事故": "一级事故",
    "near miss": "未遂事故", "level 5": "五级事故", "level 4": "四级事故",
    "level 3": "三级事故", "level 2": "二级事故", "level 1": "一级事故",
}
STATUS_MAP = {
    "draft": "草稿",
    "first report approver": "上报中", "second report approver": "上报中", "third report approver": "上报中",
    "designate lead": "调查中", "investigation draft": "调查中", "investigating": "调查中",
    "first invest approver": "审批中", "second invest approver": "审批中",
    "pending closure": "审批中", "closed - pending approval": "审批中",
    "event rpt closed": "已结束", "closed": "已结束", "已关闭": "已结束",
    "obsolete": "作废", "作废": "作废",
}
TEAM_MAP = {
    "甲班": "甲班", "乙班": "乙班", "丙班": "丙班", "丁班": "丁班", "白班": "白班",
    "shift a": "甲班", "shift b": "乙班", "shift c": "丙班", "shift d": "丁班",
    "shift day": "白班", "day shift": "白班", "day": "白班",
}
DONE_STATUSES = ("已结束", "已关闭")  # 只有调查结束/已关闭才代表调查结束；是否过期(Z列)不用于判断结束


def log(msg):
    line = f"[{dt.datetime.now():%Y-%m-%d %H:%M:%S}] {msg}"
    print(line)
    try:
        with open(LOG_FILE, "a", encoding="utf-8") as f:
            f.write(line + "\n")
    except Exception:
        pass


# ============ 日期/时间解析 ============
def workdays_for(level):
    if level in ("未遂事故", "五级事故"):
        return 10
    if level == "四级事故":
        return 20
    if level in ("三级事故", "二级事故", "一级事故"):
        return 30
    return 0


def add_workdays(date_str, n):
    d = dt.date.fromisoformat(date_str)
    added = 0
    while added < n:
        d += dt.timedelta(days=1)
        if d.weekday() < 5:
            added += 1
    return d.isoformat()


def parse_time(s):
    s = (s or "").replace("(UTC+8)", "").replace("(CST)", "").strip()
    ap = re.search(r"(上午|下午|晚上|凌晨|中午)", s)
    ap_en = re.search(r"\b(AM|PM)\b", s, re.I)
    t = re.search(r"(\d{1,2})[:：](\d{2})", s)
    if not t:
        return None
    ap = ap.group(1) if ap else ""
    hh, mm = int(t.group(1)), int(t.group(2))
    if ap in ("下午", "晚上") and hh < 12:
        hh += 12
    elif ap in ("上午", "凌晨") and hh == 12:
        hh = 0
    elif ap == "中午" and hh < 11:
        hh += 12
    if ap_en:
        if ap_en.group(1).upper() == "PM" and hh < 12:
            hh += 12
        elif ap_en.group(1).upper() == "AM" and hh == 12:
            hh = 0
    return hh, mm


def to_dt(date_s, time_s):
    """把 日期 + 中文时间文本 转成 YYYY-MM-DDTHH:MM"""
    if not date_s:
        return ""
    s = str(date_s).strip()
    # 纯日期文本或 Excel 序列值
    m = re.search(r"(\d{4})[-/年](\d{1,2})[-/月](\d{1,2})", s)
    m_en = re.search(r"^(\d{1,2})-([A-Za-z]{3})-(\d{4})$", s)
    if m:
        d = f"{int(m.group(1)):04d}-{int(m.group(2)):02d}-{int(m.group(3)):02d}"
    elif m_en:
        mon = MONTHS.index(m_en.group(2).title()) + 1 if m_en.group(2).title() in MONTHS else 0
        if not mon:
            return ""
        d = f"{int(m_en.group(3)):04d}-{mon:02d}-{int(m_en.group(1)):02d}"
    elif re.fullmatch(r"\d+(\.\d+)?", s):
        base = dt.date(1899, 12, 30) + dt.timedelta(days=int(float(s)))
        d = base.isoformat()
    else:
        return ""
    p = parse_time(time_s)
    if not p:
        return ""
    return f"{d}T{p[0]:02d}:{p[1]:02d}"


# ============ Excel(xlsx) 解析 ============
def read_xlsx_rows(path):
    ns = {"m": "http://schemas.openxmlformats.org/spreadsheetml/2006/main"}
    z = zipfile.ZipFile(path)
    names = z.namelist()
    # 共享字符串
    shared = []
    if "xl/sharedStrings.xml" in names:
        root = ET.fromstring(z.read("xl/sharedStrings.xml"))
        for si in root.findall("m:si", ns):
            shared.append("".join(t.text or "" for t in si.iter() if t.tag.endswith("}t")))
    # 取第一张工作表（按 workbook.xml 顺序更稳，这里简化）
    sheet = None
    for n in names:
        if re.fullmatch(r"xl/worksheets/sheet\d+\.xml", n):
            sheet = n
            break
    if not sheet:
        raise ValueError("文件不是有效的 xlsx")
    root = ET.fromstring(z.read(sheet))
    out = []
    for r in root.findall(".//m:sheetData/m:row", ns):
        d = {}
        for c in r.findall("m:c", ns):
            ref = c.get("r") or ""
            col = re.match(r"[A-Z]+", ref).group(0) if re.match(r"[A-Z]+", ref) else ""
            if not col:
                continue
            t = c.get("t")
            if t == "inlineStr":
                isn = c.find("m:is", ns)
                val = "".join(x.text or "" for x in isn.iter() if x.tag.endswith("}t")) if isn is not None else ""
            else:
                v = c.find("m:v", ns)
                val = v.text if v is not None else ""
                if t == "s" and val != "":
                    try:
                        val = shared[int(val)]
                    except Exception:
                        pass
            d[col] = val
        out.append(d)
    return out


def read_html_table_rows(path):
    """兼容导出为 HTML 表格（.xls 实为网页表格）的情况"""
    from html.parser import HTMLParser
    raw = Path(path).read_bytes()
    text = None
    for enc in ("utf-8", "gb18030", "utf-16", "latin-1"):
        try:
            text = raw.decode(enc)
            if "<t" in text.lower():
                break
        except Exception:
            continue
    if text is None:
        raise ValueError("无法解码导出文件")

    class TP(HTMLParser):
        def __init__(self):
            super().__init__()
            self.rows = []
            self.cur = None
            self.cell = None
        def handle_starttag(self, tag, attrs):
            tag = tag.lower()
            if tag == "tr":
                self.cur = {}
            elif tag in ("td", "th") and self.cur is not None:
                self.cell = []
        def handle_endtag(self, tag):
            tag = tag.lower()
            if tag in ("td", "th") and self.cell is not None and self.cur is not None:
                col_idx = len(self.cur)
                self.cur[col_idx] = "".join(self.cell).strip()
                self.cell = None
            elif tag == "tr" and self.cur is not None:
                self.rows.append(self.cur)
                self.cur = None
        def handle_data(self, data):
            if self.cell is not None:
                self.cell.append(data)

    def col_letter(i):
        s = ""
        i += 1
        while i:
            i, r = divmod(i - 1, 26)
            s = chr(65 + r) + s
        return s

    tp = TP()
    tp.feed(text)
    out = []
    for r in tp.rows:
        out.append({col_letter(i): v for i, v in r.items()})
    return out


def read_any_rows(path):
    allb = Path(path).read_bytes()
    raw = allb[:8]
    if raw[:2] == b"PK":
        return read_xlsx_rows(path)
    low = allb[:300000].lower()
    if b"<table" in low or b"<tr" in low or b"<!doctype html" in low:
        return read_html_table_rows(path)
    if raw[:4] == b"\xd0\xcf\x11\xe0":
        raise ValueError("导出文件是老式 .xls(OLE) 格式，请安装 xlrd：pip install xlrd 后重试；或将文件另存为 .xlsx")
    raise ValueError("无法识别的导出文件格式（前8字节 %r）" % raw)


def find_cols(rows):
    """根据表头文字定位列，返回 (表头行号, {字段名: 列字母})"""
    want = {
        "事件ID": ["事件ID", "Event ID"], "公司范围事故ID": ["公司范围事故ID", "Business Event ID", "Business Event Id"],
        "单元/主项": ["单元/主项", "单元", "Unit"],
        "事故标题": ["事故标题", "Event Title"],
        "事故等级": ["事故等级", "Case Level", "Event Level", "Level"],
        "发起人": ["发起人", "Initiator"], "班组": ["班组", "Shift"], "组长": ["调查组组长", "Investigation Lead"],
        "事件发生日期": ["事件发生日期", "Event Date"], "事件发生时间": ["事件发生时间", "Event Time"],
        "上报日期": ["上报日期", "Reported Date"], "上报时间": ["上报时间", "Reported Time"],
        "调查组成员": ["调查组成员", "Investigation Team Member"],
        "状态": ["状态", "Status"], "是否过期": ["是否过期", "Overdue"],
    }
    for idx, row in enumerate(rows[:15]):
        vals = [(col, str(v).strip().replace("\n", "")) for col, v in row.items() if v]
        hit = {}
        for col, v in vals:
            for k, labels in want.items():
                if k in hit:
                    continue
                if any(v == lbl or v.startswith(lbl) for lbl in labels):
                    hit[k] = col
        if "事件ID" in hit and "事故标题" in hit and "状态" in hit:
            return idx, hit
    raise ValueError("未在表头中找到 事件ID/事故标题/状态 等列，请检查导出文件格式")


def rows_to_records(rows, forced_status=None):
    hdr_idx, col = find_cols(rows)
    records = []
    for row in rows[hdr_idx + 1:]:
        src = str(row.get(col.get("事件ID"), "") or "").strip()
        if not src or not re.fullmatch(r"\d+", src):
            continue
        # 只保留“单元/主项”为 DIBK 的记录
        unit = str(row.get(col.get("单元/主项"), "") or "").strip()
        if "DIBK" not in unit.upper():
            continue
        # 从查询批次取得的状态优先；离线导入时按 Status 列映射
        status_raw = str(row.get(col.get("状态"), "") or "").strip()
        mapped_status = STATUS_MAP.get(status_raw.lower(), STATUS_MAP.get(status_raw, status_raw))
        status = forced_status or mapped_status
        overdue = str(row.get(col.get("是否过期"), "") or "").strip()
        raw_title = str(row.get(col.get("事故标题"), "") or "").strip() or "（原表未填写标题）"
        # 统一标题后缀为“事件ID:<事件ID>”（兼容已带旧后缀的标题）
        clean_title = re.sub(r"\s*(?:公司范围事故ID|事件ID)\s*[:：]\s*\d+\s*$", "", raw_title).strip() or "（原表未填写标题）"
        title = f"{clean_title} 事件ID:{src}"
        level_raw = str(row.get(col.get("事故等级"), "") or "").strip()
        level = LEVEL_MAP.get(level_raw) or LEVEL_MAP.get(level_raw.lower(), "")
        reporter = str(row.get(col.get("发起人"), "") or "").strip()
        team_raw = str(row.get(col.get("班组"), "") or "").strip()
        team = TEAM_MAP.get(team_raw.lower(), team_raw)
        leader = str(row.get(col.get("组长"), "") or "").strip()
        occurred = to_dt(row.get(col.get("事件发生日期")), row.get(col.get("事件发生时间")))
        reported = to_dt(row.get(col.get("上报日期")), row.get(col.get("上报时间")))
        raw_members = str(row.get(col.get("调查组成员"), "") or "")
        members = "、".join(x.strip() for x in raw_members.replace("，", ",").split(",") if x.strip())
        void = (status == "作废")
        n = workdays_for(level)
        deadline = add_workdays(reported[:10], n) if (n and reported and not void) else ""
        rec = {
            "id": "src" + src, "srcId": src, "title": title, "level": level, "reporter": reporter, "team": team, "leader": leader,
            "occurredAt": occurred, "reportTime": reported, "plannedTime": "",
            "members": members, "deadline": deadline, "endTime": "",
            "srcStatus": status, "srcOverdue": overdue, "deleted": False,
        }
        if void:
            rec["void"] = True
            rec.pop("closed", None)
        elif status in DONE_STATUSES:
            rec["closed"] = True
        records.append(rec)
    return records



# ============ 事故进度（estatus.cfm） ============
# 流程条环节不是固定 8 个：非高潜未遂、作废等事故的流程可能更少。
# 脚本按页面实际显示的流程条动态识别步骤，因此不再写死环节列表。
PROGRESS_JS = r"""
(() => {
  const vis = el => {
    try {
      const r = el.getBoundingClientRect();
      const st = getComputedStyle(el);
      return r.width > 0 && r.height > 0 && st.display !== 'none' && st.visibility !== 'hidden' && st.opacity !== '0';
    } catch(e) { return false; }
  };
  const norm = t => (t || '').replace(/\s+/g, ' ').trim();
  const stripNo = t => t.replace(/^\s*[0-9０-９]+[.、:：\s]*/, '').trim();
  const parseRgb = c => {
    const m = String(c || '').match(/rgba?\(([^)]+)\)/);
    if (!m) return null;
    const p = m[1].split(',').map(x => parseFloat(x));
    return p.length >= 3 ? {r:p[0], g:p[1], b:p[2], a:p.length > 3 ? p[3] : 1} : null;
  };
  const isGreen = c => { const p = parseRgb(c); return !!(p && p.a > 0.1 && p.g > p.r + 10 && p.g > p.b + 10); };
  const isColoredBox = c => {
    const p = parseRgb(c);
    if (!p || p.a < 0.2) return false;
    if (p.r > 240 && p.g > 240 && p.b > 240) return false;
    return true;
  };
  const hasReachedClass = el => {
    let n = el;
    for (let i = 0; i < 5 && n; i++, n = n.parentElement) {
      const s = ((n.className && String(n.className)) + ' ' + (n.id || '') + ' ' + (n.getAttribute('aria-current') || '')).toLowerCase();
      if (/completed|complete|finished|done|passed|success|visited|active|current|selected|step-current/.test(s)) return true;
    }
    return false;
  };
  const bgOf = el => {
    let n = el;
    for (let i = 0; i < 6 && n; i++, n = n.parentElement) {
      const st = getComputedStyle(n);
      const c = st.backgroundColor || '';
      const p = parseRgb(c);
      if (p && p.a > 0.1) return c;
      const bi = st.backgroundImage || '';
      if (bi && bi !== 'none' && /gradient/.test(bi)) return bi;
    }
    return '';
  };
  const stepish = t => {
    if (!t || t.length > 26) return false;
    if (/^(编辑|查看|导出|下载|返回|首页|菜单|保存|提交|取消|确定|刷新|报告模板|智能代理)$/.test(t)) return false;
    if (/^[0-9０-９]+/.test(t)) return true;
    return /(草稿|审批|调查|组长|报告|关闭|作废|结案|归档|批准|处理|整改|验证|结束|上报|评审|签发|确认|复核|分析|跟踪|追踪)/.test(t);
  };

  // 先尝试从“万华事故批准 / 流程 / 事故批准”所在区域收集，避免抓到页面其他色块
  let candidates = [];
  const allEls = Array.from(document.querySelectorAll('a,button,li,td,span,div'));
  const containers = [];
  for (const el of allEls) {
    if (!vis(el)) continue;
    const t = norm(el.innerText || el.textContent);
    if (t && t.length <= 30 && /(万华事故批准|事故批准|事故流程|流程进度)/.test(t)) {
      const r = el.getBoundingClientRect();
      if (r.height >= 8 && r.height <= 60) {
        let p = el.parentElement;
        for (let i = 0; i < 3 && p; i++, p = p.parentElement) {
          const pr = p.getBoundingClientRect();
          if (pr.height <= 220 && pr.width <= window.innerWidth + 5) containers.push(p);
        }
      }
    }
  }
  const scanRoots = containers.length ? containers : [document.body];
  const seenEl = new Set();
  for (const root of scanRoots) {
    if (!root) continue;
    const els = Array.from(root.querySelectorAll('a,button,li,td,span,div'));
    for (const el of els) {
      if (seenEl.has(el) || !vis(el)) continue;
      seenEl.add(el);
      const raw = norm(el.innerText || el.textContent);
      if (!raw || raw.length < 2 || raw.length > 30) continue;
      if (!stepish(raw)) continue;
      const rect = el.getBoundingClientRect();
      if (rect.top > 560) continue;
      if (rect.height < 14 || rect.height > 72 || rect.width < 24 || rect.width > 340) continue;
      const bg = bgOf(el);
      if (!isColoredBox(bg) && !hasReachedClass(el)) continue;
      const t = stripNo(raw) || raw;
      const nm = raw.match(/^\s*([0-9０-９]+)/);
      const num = nm ? parseInt(nm[1].replace(/[０-９]/g, c => String.fromCharCode(c.charCodeAt(0) - 0xFEE0)), 10) : 0;
      const reached = isGreen(bg) || hasReachedClass(el);
      candidates.push({step: num, label: t, text: raw, reached: !!reached, bg: String(bg).slice(0, 100), cls: String(el.className || '').slice(0, 100), x: Math.round(rect.left), y: Math.round(rect.top), w: Math.round(rect.width), h: Math.round(rect.height)});
    }
  }
  // 去重：同一环节常有外层 div 与内层 span 同时命中，保留面积更小、颜色更明确的节点
  const dedup = [];
  candidates.sort((a, b) => (a.step || 999) - (b.step || 999) || a.y - b.y || a.x - b.x || (a.w * a.h) - (b.w * b.h));
  for (const c of candidates) {
    let merged = false;
    for (const d of dedup) {
      const near = Math.abs(c.x - d.x) < 25 && Math.abs(c.y - d.y) < 18;
      if (near && (c.step === d.step || c.label === d.label || c.label.includes(d.label) || d.label.includes(c.label))) {
        if ((c.reached && !d.reached) || (c.reached === d.reached && c.w * c.h < d.w * d.h)) Object.assign(d, c);
        merged = true;
        break;
      }
    }
    if (!merged) dedup.push(c);
  }
  dedup.sort((a, b) => {
    if (a.step && b.step) return a.step - b.step;
    if (Math.abs(a.y - b.y) < 18) return a.x - b.x;
    return a.y - b.y;
  });
  // 只保留同一组流程条（首行起 130px 内的换行步骤）
  let steps = dedup;
  if (steps.length) {
    const minY = Math.min.apply(null, steps.map(s => s.y));
    steps = steps.filter(s => s.y <= minY + 130);
    steps = steps.map((s, i) => ({step: s.step || (i + 1), label: s.label, reached: !!s.reached, bg: s.bg}));
  }
  const all = document.querySelectorAll('[class*="active" i],[class*="current" i],[class*="selected" i],[aria-current="step"],[aria-current="true"],.on');
  const current = [];
  for (const el of all) {
    if (!vis(el)) continue;
    const t = norm(el.innerText || el.textContent);
    if (t && t.length >= 2 && t.length <= 60 && !/^(编辑|查看|提交|保存|取消|确定|返回)$/.test(t)) {
      if (!current.includes(t)) current.push(t);
    }
    if (current.length >= 8) break;
  }
  const bodyText = norm(document.body ? (document.body.innerText || document.body.textContent) : '');
  return {url: location.href, title: document.title || '', steps: steps, current: current, bodyText: bodyText.slice(0, 12000)};
})()
"""


def parse_progress(data):
    """从 estatus 页面流程条提取当前环节；兼容 8 环节、非高潜未遂、作废等不同流程。"""
    if not isinstance(data, dict):
        return ""
    steps = data.get("steps") or []
    if isinstance(steps, list) and steps:
        reached = []
        for st in steps:
            if not isinstance(st, dict):
                continue
            lbl = re.sub(r"\s+", " ", str(st.get("label") or "")).strip()
            if not lbl:
                continue
            try:
                num = int(st.get("step") or 0)
            except Exception:
                num = 0
            if st.get("reached"):
                reached.append((num, lbl))
        if reached:
            return max(reached, key=lambda x: x[0])[1]
    # 兜底：页面直接写明当前环节文字
    body = str(data.get("bodyText") or "")
    m = re.search(r"(?:当前进度|当前状态|流程状态|当前环节|所处环节)\\s*[:：]\\s*([^\\n\\r]{1,30})", body)
    if m:
        val = re.sub(r"\\s+", " ", m.group(1)).strip(" ：:·|，,。;；")
        if val and not re.match(r"^(查看|编辑|点击|无|暂无)$", val):
            return val[:60]
    for t in (data.get("current") or []):
        val = re.sub(r"\\s+", " ", str(t or "")).strip()
        if val and len(val) <= 40 and re.search(r"(草稿|审批|调查|组长|报告|关闭|作废|结案|归档|批准)", val):
            return val
    return ""

def fetch_progress_map(src_ids, headless=True):
    """用已登录浏览器会话批量访问 estatus.cfm，返回 {事件ID: 进度文本}。"""
    from playwright.sync_api import sync_playwright
    result = {}
    src_ids = [str(x).strip() for x in src_ids if str(x).strip()]
    if not src_ids:
        return result
    with sync_playwright() as p:
        kw = {"headless": headless, "accept_downloads": True}
        if os.environ.get("WHCHEM_CHROME"):
            kw["executable_path"] = os.environ["WHCHEM_CHROME"]
        if os.environ.get("WHCHEM_PROXY"):
            kw["proxy"] = {"server": os.environ["WHCHEM_PROXY"]}
        ctx = p.chromium.launch_persistent_context(str(PROFILE_DIR), **kw)
        try:
            stf = PROFILE_DIR / "storage_state.json"
            if stf.exists():
                try:
                    ctx.add_cookies(json.loads(stf.read_text(encoding="utf-8")).get("cookies", []))
                except Exception as e:
                    log(f"进度抓取加载登录会话失败：{e}")
            page = ctx.pages[0] if ctx.pages else ctx.new_page()
            login_lost = False
            for sid in src_ids:
                if login_lost:
                    break
                url = ESTATUS_URL.format(src_id=sid)
                try:
                    page.goto(url, wait_until="domcontentloaded", timeout=30000)
                except Exception as e:
                    log(f"[进度] {sid} 打开失败：{str(e).splitlines()[0][:100]}")
                    continue
                data = None
                prog = ""
                for _ in range(4):
                    try:
                        data = page.evaluate(PROGRESS_JS)
                    except Exception:
                        data = None
                    if data:
                        u = str(data.get("url") or "")
                        txt = str(data.get("bodyText") or "")
                        if "iam.whchem.com" in u or "统一身份认证" in txt[:500] or "login" in u.lower():
                            log("[进度] 登录已失效，请运行 --login 重新登录")
                            login_lost = True
                            break
                        prog = parse_progress(data)
                        if prog:
                            break
                    page.wait_for_timeout(700)
                if prog:
                    result[sid] = prog
                    steps_txt = " → ".join(f"{s.get('label')}{'✓' if s.get('reached') else '·'}" for s in (data.get("steps") or []) if isinstance(s, dict))
                    log(f"[进度] {sid} → {prog}" + (f"（流程条：{steps_txt}）" if steps_txt else ""))
                elif not login_lost:
                    log(f"[进度] {sid} 暂未识别到流程环节")
            if not login_lost:
                log(f"[进度] 已获取 {len(result)}/{len(src_ids)} 条事故进度")
        finally:
            try:
                ctx.storage_state(path=str(PROFILE_DIR / "storage_state.json"))
            except Exception:
                pass
            ctx.close()
    return result


def log_progress_summary(progress_map):
    from collections import Counter
    vals = [str(v).strip() for v in (progress_map or {}).values() if str(v).strip()]
    if not vals:
        log("[进度] 环节汇总：本次未识别到任何流程环节")
        return []
    c = Counter(vals)
    parts = [f"{k}（{v} 条）" for k, v in c.most_common()]
    log("[进度] 全部事故环节汇总（共 %d 条）：%s" % (len(vals), "；".join(parts)))
    out = EXPORTS_DIR / "progress_summary.json"
    try:
        EXPORTS_DIR.mkdir(exist_ok=True)
        payload = {"updatedAt": dt.datetime.now().isoformat(timespec="seconds"), "count": len(vals), "counts": dict(c), "records": progress_map}
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        log(f"[进度] 汇总文件已写入：{out.name}")
    except Exception as e:
        log(f"[进度] 写汇总文件失败：{e}")
    return parts


# ============ 云端读写 ============
def cloud_get():
    import requests
    r = requests.get(API_READ + f"?{int(time.time())}", timeout=30,
                     headers={"User-Agent": "Mozilla/5.0", "Cache-Control": "no-cache"})
    r.raise_for_status()
    data = r.json()
    if isinstance(data, dict) and isinstance(data.get("records"), list):
        return data["records"]
    return []


def cloud_put(records):
    import requests
    payload = json.dumps({"v": 1, "records": records}, ensure_ascii=False)
    r = requests.post(API_UPDATE, data={"key": STORE_KEY, "value": payload}, timeout=40,
                      headers={"User-Agent": "Mozilla/5.0"})
    r.raise_for_status()
    j = r.json()
    return bool(j and j.get("status") == 1)


# ============ 合并逻辑 ============
SRC_FIELDS = ["title", "level", "reporter", "team", "leader", "occurredAt", "reportTime", "members", "srcStatus", "srcOverdue"]


def merge_into(remote, incoming):
    """把抓取到的记录增量合并进云端记录，返回 (合并后的列表, 新增数, 更新数, 无变化数)"""
    now_ms = int(time.time() * 1000)
    by_id = {}
    for r in remote:
        if r and r.get("id"):
            by_id[r["id"]] = r
    added = updated = same = 0

    for rec in incoming:
        old = by_id.get(rec["id"])
        if old is None:
            base_ts = rec.get("reportTime") or rec.get("occurredAt") or dt.date.today().isoformat() + "T00:00"
            try:
                ct = int(time.mktime(time.strptime(base_ts, "%Y-%m-%dT%H:%M"))) * 1000
            except Exception:
                ct = now_ms
            new = dict(rec)
            new["createdAt"] = ct
            new["updatedAt"] = now_ms
            if old is not None:
                pass
            by_id[rec["id"]] = new
            added += 1
            continue

        new = dict(old)
        changed = False
        # 源表字段以源表为准（但源表标题为空时不覆盖人工补的标题）
        for k in SRC_FIELDS:
            v = rec.get(k, "")
            if k == "title" and str(v).startswith("（原表未填写标题）") and old.get("title") and not str(old.get("title")).startswith("（原表未填写标题）"):
                continue
            if new.get(k) != v:
                new[k] = v
                changed = True
        # 事故进度：仅在本次抓取到新进度时覆盖，抓取失败不清空旧值
        if rec.get("progress"):
            if new.get("progress") != rec.get("progress") or new.get("progressUpdatedAt") != rec.get("progressUpdatedAt"):
                new["progress"] = rec.get("progress")
                new["progressUpdatedAt"] = rec.get("progressUpdatedAt")
                changed = True
        # 状态标记
        for flag in ("void", "closed"):
            want = bool(rec.get(flag))
            have = bool(new.get(flag))
            if want != have:
                if want:
                    new[flag] = True
                else:
                    new.pop(flag, None)
                changed = True
        # 截止日期：没填过才自动补；人工填过的不动
        if not new.get("deadline") and rec.get("deadline"):
            new["deadline"] = rec["deadline"]
            changed = True
        if changed:
            new["updatedAt"] = now_ms
            by_id[rec["id"]] = new
            updated += 1
        else:
            same += 1

    merged = sorted(by_id.values(), key=lambda x: (x.get("createdAt") or 0))
    return merged, added, updated, same


def _read_rows_any(xlsx_path):
    try:
        return read_any_rows(xlsx_path)
    except ValueError as e:
        if 'xlrd' in str(e):
            import xlrd
            wb = xlrd.open_workbook(xlsx_path)
            sh = wb.sheet_by_index(0)
            rows = []
            for ri in range(sh.nrows):
                rows.append({chr(65 + ci) if ci < 26 else 'A' + chr(65 + ci - 26): sh.cell_value(ri, ci) for ci in range(sh.ncols)})
            return rows
        raise


def do_sync_files(files, dry=False, label="", fetch_progress=True, headless=True):
    """files: [(path, forced_status, only_void), ...]，按事件ID去重合并"""
    by_id = {}
    for item in files:
        xlsx_path, forced_status, only_void = item
        rows = _read_rows_any(xlsx_path)
        recs = rows_to_records(rows, forced_status=forced_status)
        if only_void:
            recs = [r for r in recs if r.get("void")]
        for rec in recs:
            if only_void and rec["id"] in by_id:
                continue
            by_id[rec["id"]] = rec
    incoming = list(by_id.values())
    if fetch_progress and incoming and not dry:
        try:
            pmap = fetch_progress_map([r.get("srcId") for r in incoming], headless=headless)
            now_prog = int(time.time() * 1000)
            for rec in incoming:
                p = pmap.get(str(rec.get("srcId") or ""))
                if p:
                    rec["progress"] = p
                    rec["progressUpdatedAt"] = now_prog
            log_progress_summary(pmap)
        except Exception as e:
            log(f"[进度] 抓取事故进度失败（不影响主数据同步）：{str(e).splitlines()[0][:120]}")
    remote = cloud_get()
    merged, added, updated, same = merge_into(remote, incoming)
    log(f"[{label}] 抓取 {len(incoming)} 条（作废 {sum(1 for r in incoming if r.get('void'))} 条）｜新增 {added}｜更新 {updated}｜无变化 {same}")
    if added:
        for r in incoming:
            if not any(x.get("id") == r["id"] for x in remote):
                log(f"  + 新增：{r['srcId']} {r['level'] or '未分级'} {r['title'][:40]}")
    if dry:
        log("dry-run：未写入云端")
        return
    if added or updated:
        ok = cloud_put(merged)
        log("写入云端：" + ("成功" if ok else "失败"))
        if not ok:
            raise SystemExit(2)
    else:
        log("无新增/变化，无需写入")


def do_sync(xlsx_path, dry=False, label=""):
    do_sync_files([(xlsx_path, None, False)], dry=dry, label=label)


# ============ 抓取 ============
def build_url(day=None, event_status=""):
    day = day or dt.date.today()
    start = dt.date(day.year, 1, 1)
    end = day + dt.timedelta(days=1)
    ds = f"{start.day:02d}-{MONTHS[start.month - 1]}-{start.year}"
    de = f"{end.day:02d}-{MONTHS[end.month - 1]}-{end.year}"
    from urllib.parse import quote
    return EXPORT_URL.format(ds=ds, de=de, status=quote(event_status, safe=""))


def is_login_html(content):
    head = content[:3000].lower()
    return ("<html" in head) or ("iam.whchem.com" in head) or ("saml" in head)


def login():
    from playwright.sync_api import sync_playwright
    EXPORTS_DIR.mkdir(exist_ok=True)
    print("即将打开浏览器窗口。请在窗口中完成公司账号登录（含扫码/验证码），")
    print("登录成功并看到 EHS 页面后，直接关闭浏览器窗口或回到本终端按回车即可。")
    with sync_playwright() as p:
        kw = {"headless": False, "accept_downloads": True}
        if os.environ.get("WHCHEM_CHROME"):
            kw["executable_path"] = os.environ["WHCHEM_CHROME"]
        if os.environ.get("WHCHEM_PROXY"):
            kw["proxy"] = {"server": os.environ["WHCHEM_PROXY"]}
        ctx = p.chromium.launch_persistent_context(str(PROFILE_DIR), **kw)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto("https://whchem.gensuite.cn/WHchem/ehs/measure/excel_extracts_events.cfm?C=1853&AR=0", timeout=60000)
        if os.environ.get("VNC_MODE") == "1":
            # 无终端环境（NAS 容器 + noVNC）：保持浏览器打开，等待人工在网页里完成登录
            wait_sec = int(os.environ.get("LOGIN_WAIT_SEC", "1200"))
            done_flag = Path("/tmp/login_done")
            try:
                done_flag.unlink()
            except Exception:
                pass
            print(f"请在 noVNC 页面中完成登录，最长等待 {wait_sec} 秒；完成后可关闭浏览器或等待自动保存。", flush=True)
            waited = 0
            jumped = False
            while waited < wait_sec:
                pages = [pg for pg in ctx.pages if not pg.is_closed()]
                logged = False
                for pg in pages:
                    u = pg.url or ""
                    if "whchem.gensuite.cn" in u and "iam" not in u and "login" not in u.lower():
                        logged = True
                    if (not jumped) and "ecs.whchem.com" in u and "login" not in u.lower() and waited > 10:
                        # SSO 登录后若落到协同办公平台，自动再跳到 EHS 页面以建立 EHS 会话
                        jumped = True
                        try:
                            print("检测到已登录协同办公平台，自动跳转 EHS 页面…", flush=True)
                            pg.goto("https://whchem.gensuite.cn/WHchem/ehs/measure/ehs_event_list.cfm?C=1853", timeout=60000)
                        except Exception as e:
                            print("跳转 EHS 页面异常：", str(e)[:120], flush=True)
                if logged and waited > 15:
                    print("检测到已进入 EHS 页面，再等 10 秒保存登录状态…", flush=True)
                    page.wait_for_timeout(10000)
                    break
                page.wait_for_timeout(2000)
                waited += 2
        else:
            try:
                input("登录完成后按回车保存登录状态…")
            except EOFError:
                page.wait_for_timeout(120000)
        try:
            ctx.storage_state(path=str(PROFILE_DIR / "storage_state.json"))
        except Exception as e:
            print("保存 storage_state 失败:", e)
        ctx.close()
    log("登录状态已保存到 browser_profile/（含会话 Cookie）")


def fetch_all_with_browser(headless=True, day=None):
    """按状态分别下载导出文件；返回 [(路径, 强制状态, 是否仅取作废)]，登录失效返回 None"""
    from playwright.sync_api import sync_playwright
    EXPORTS_DIR.mkdir(exist_ok=True)
    today = day or dt.date.today()
    files = []
    with sync_playwright() as p:
        kw = {"headless": headless, "accept_downloads": True}
        if os.environ.get("WHCHEM_CHROME"):
            kw["executable_path"] = os.environ["WHCHEM_CHROME"]
        if os.environ.get("WHCHEM_PROXY"):
            kw["proxy"] = {"server": os.environ["WHCHEM_PROXY"]}
        ctx = p.chromium.launch_persistent_context(str(PROFILE_DIR), **kw)
        try:
            import json as _json
            _stf = PROFILE_DIR / "storage_state.json"
            if _stf.exists():
                try:
                    ctx.add_cookies(_json.loads(_stf.read_text(encoding="utf-8")).get("cookies", []))
                except Exception as _e:
                    log(f"加载登录会话失败：{_e}")

            for key, status_param, status_label in STATUS_QUERIES:
                url = build_url(day, status_param)
                resp = ctx.request.get(url, timeout=90000)
                ctype = (resp.headers.get("content-type") or "").lower()
                body = resp.body()
                final_url = resp.url
                head_txt = body[:4000].decode("utf-8", "ignore")
                is_zip = body[:2] == b"PK"
                is_ole = body[:4] == b"\xd0\xcf\x11\xe0"
                full_txt = body.decode("utf-8", "ignore")
                full_lower = full_txt.lower()
                is_html_table = ("<tr" in full_lower) and ("Event ID" in full_txt or "事件ID" in full_txt or "事故标题" in full_txt)

                if not (is_zip or is_ole or is_html_table):
                    if "iam.whchem.com" in full_txt[:30000] or "统一身份认证" in full_txt[:30000] or "login" in final_url.lower():
                        log(f"[{key}] 登录已失效或返回的是登录网页（最终地址 {final_url[:80]}…），请运行 --login 重新登录")
                        return None
                    if "data mining" in full_lower or "excel_extracts_events" in full_lower:
                        log(f"[{key}] {status_label or '全部'} 0 条（当前没有该状态事故）")
                        continue
                    snippet = " ".join(body[:300].decode("utf-8", "ignore").split())
                    log(f"[{key}] 导出接口返回异常内容（{ctype}，{len(body)} 字节）：{snippet}；可能当前网络不在公司内网/VPN，或会话已过期")
                    return None

                ext = ".xls" if is_html_table and not is_zip else ".xlsx"
                out = EXPORTS_DIR / f"事故导出_{today:%Y-%m-%d}_{key}{ext}"
                out.write_bytes(body)
                log(f"[{key}] 已下载导出表：{out.name}（{len(body)} 字节，{ctype}）")
                if key == "all":
                    files.append((out, None, True))
                else:
                    files.append((out, status_label, False))
            return files
        finally:
            try:
                ctx.storage_state(path=str(PROFILE_DIR / "storage_state.json"))
            except Exception:
                pass
            ctx.close()



def inspect_progress(headless=True):
    """只遍历云端事故，访问 estatus.cfm 枚举所有流程环节，不改写云端数据。"""
    remote = cloud_get()
    ids = []
    for r in remote:
        if not isinstance(r, dict) or r.get("deleted"):
            continue
        sid = str(r.get("srcId") or "")
        if not sid and str(r.get("id") or "").startswith("src"):
            sid = str(r.get("id"))[3:]
        if sid and sid not in ids:
            ids.append(sid)
    log(f"[枚举] 云端共 {len(ids)} 条事故，开始逐一抓取流程条…")
    pmap = fetch_progress_map(ids, headless=headless)
    log_progress_summary(pmap)
    missing = [sid for sid in ids if sid not in pmap]
    if missing:
        log("[枚举] 未识别到环节的事故ID：" + ", ".join(missing))
    return pmap


def selftest():
    """用脚本内置的最小 xlsx 结构做自检（不依赖外部文件）"""
    print("workdays:", workdays_for("未遂事故"), workdays_for("四级事故"), workdays_for("一级事故"))
    print("add_workdays 2026-12-03 +10 =", add_workdays("2026-12-03", 10))
    print("to_dt:", to_dt("2026-12-03", "下午3:56"), "|", to_dt("2026-12-03", "5:00 下午 (UTC+8)"))
    print("to_dt serial:", to_dt("46351", "上午8:31"))
    print("progress 8-steps:", parse_progress({"steps": [{"step": 1, "label": "草稿", "reached": True}, {"step": 7, "label": "调查第二审批人审批", "reached": True}, {"step": 8, "label": "事故报告关闭", "reached": False}]}))
    print("progress 4-steps:", parse_progress({"steps": [{"step": 1, "label": "草稿", "reached": True}, {"step": 2, "label": "分配调查组长", "reached": True}, {"step": 3, "label": "调查报告草稿", "reached": False}, {"step": 4, "label": "事故报告关闭", "reached": False}]}))
    print("progress 2-steps:", parse_progress({"steps": [{"step": 1, "label": "草稿", "reached": True}, {"step": 2, "label": "事故报告关闭", "reached": True}]}))
    print("title sample:", rows_to_records([{"A":"事件ID","B":"事故标题","C":"状态","D":"单元/主项","E":"公司范围事故ID"},{"A":"12345","B":"测试事故 公司范围事故ID: 999","C":"草稿","D":"DIBK","E":"999"}])[0]["title"])
    print("selftest ok")


def main():
    ap = argparse.ArgumentParser(description="事故清单每日自动抓取")
    ap.add_argument("--login", action="store_true", help="打开浏览器人工登录一次")
    ap.add_argument("--sync", action="store_true", help="抓取并同步（默认操作）")
    ap.add_argument("--import-file", help="使用本地 xlsx 导出表同步，不访问内网")
    ap.add_argument("--dry-run", action="store_true", help="只比对不写入云端")
    ap.add_argument("--headful", action="store_true", help="sync 时显示浏览器窗口（排查登录问题）")
    ap.add_argument("--no-progress", action="store_true", help="跳过 estatus.cfm 事故进度抓取")
    ap.add_argument("--inspect-progress", action="store_true", help="遍历云端所有事故，枚举流程条上的所有状态（不改云端）")
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args()

    if args.selftest:
        selftest(); return
    if args.login:
        login(); return
    if args.import_file:
        do_sync(args.import_file, dry=args.dry_run, label="本地文件"); return

    if args.inspect_progress:
        inspect_progress(headless=not args.headful); return

    try:
        files = fetch_all_with_browser(headless=not args.headful)
    except Exception as e:
        msg = str(e)
        log(f"启动浏览器失败：{msg.splitlines()[0] if msg else e}")
        if "Executable doesn't exist" in msg or "playwright install" in msg:
            log("请先双击 1_安装依赖.bat（或执行 python -m playwright install chromium）")
        sys.exit(1)
    if files is None:
        sys.exit(1)
    do_sync_files(files, dry=args.dry_run, label="在线抓取", fetch_progress=not args.no_progress, headless=not args.headful)


if __name__ == "__main__":
    main()
