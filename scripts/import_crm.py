#!/usr/bin/env python3
"""通过只读账号拉取 CRM 审批/合同数据。

凭据只从环境变量读取，不写入任何文件。
流程：登录 → 跟随 token 跳转（必须，否则列表页只返回空壳）→ 解析列表页
       <th data-field> 得到 showingFields → 调 getGridData 分页取数 → 输出 JSON/CSV。
"""
from __future__ import annotations

import csv
import json
import os
import re
import sys
from datetime import datetime
from html import unescape
from http.cookiejar import CookieJar
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import HTTPCookieProcessor, Request, build_opener

BASE = os.environ.get("CRM_BASE", "https://bj166.365.wisecrm.com").rstrip("/")
USER = os.environ.get("CRM_USER")
PASSWORD = os.environ.get("CRM_PASSWORD")
PAGE_SIZE = int(os.environ.get("CRM_PAGE_SIZE", "100"))
MAX_PAGES = int(os.environ.get("CRM_MAX_PAGES", "100"))
# --full：保留全量历史并写到 crm_<key>.full.*，不影响按展示范围过滤的正式文件
full_mode = False
OUT = Path(__file__).resolve().parents[1] / "data" / "staging"

# key -> (实体名, 列表页路径)
ENTITIES = {
    "sales_contract": ("SalesOrder", "/salesOrder/showGrid"),
    "media_contract": ("e__zyht", "/genericEntity/showGrid"),
    "media_payment": ("e__yfkx", "/genericEntity/showGrid"),
    "expense": ("e__grbx", "/genericEntity/showGrid"),
    "invoice": ("Invoice", "/invoice/showGrid"),
    "lead": ("e__xs", "/genericEntity/showGrid"),
    "return_plan": ("ReturnMoneyPlan", "/returnMoneyPlan/showGrid"),
    "return_record": ("ReturnMoneyRecord", "/returnMoneyRecord/showGrid"),
    "media_invoice": ("e__cgfp", "/genericEntity/showGrid"),
    "invoice_detail": ("e__kpmx", "/genericEntity/showGrid"),  # 开票明细子表（开票内容）
}

# 发票实体需额外抓取的字段（列表页默认不显示，但接口可取；2026-12-09 用户要求）。
# 客户开票公司取 c__kehukaipiaogongsi 而非 accountId（后者是「客户名称」简称）。
EXTRA_FIELDS = {
    "Invoice": [
        ("c__kehukaipiaogongsi", "客户开票公司"),
        ("c__kpgs", "开票公司"),
        ("c__qianyuegongsi", "开票公司（新）"),
        ("c__caiwushijikaipiaoriqi", "财务实际开票日期"),
        ("c__kaipiaoneirong", "开票内容"),
        ("c__lingquxiaoshoumingcheng", "领票销售名称"),
    ],
}


def build_opener_with_session():
    """登录并返回已建立完整会话的 opener。"""
    if not USER or not PASSWORD:
        raise RuntimeError("请设置环境变量 CRM_USER 和 CRM_PASSWORD")
    opener = build_opener(HTTPCookieProcessor(CookieJar()))
    data = urlencode({"emailMobilePhone": USER, "password": PASSWORD,
                      "remember": "1", "__location": ""}).encode()
    req = Request(BASE + "/login/login", data=data,
                  headers={"X-Requested-With": "XMLHttpRequest", "Referer": BASE + "/login"})
    result = json.loads(opener.open(req, timeout=30).read().decode("utf-8"))
    token_url = result.get("success")
    if not token_url:
        raise RuntimeError("CRM 登录失败：" + str(result.get("error") or result.get("againError") or result))
    if token_url.startswith("http"):
        # 关键：必须跟随跳转，否则后续 showGrid 只返回无字段的空壳页面
        opener.open(Request(token_url), timeout=30).read()
    return opener


def fetch_fields(opener, entity: str, page_path: str) -> tuple[list[str], dict[str, str]]:
    """从列表页表头解析字段名和中文标签。"""
    url = f"{BASE}{page_path}?entity={entity}"
    html = opener.open(Request(url), timeout=30).read().decode("utf-8", "replace")
    fields: list[str] = []
    labels: dict[str, str] = {}
    pattern = re.compile(r"<th[^>]*data-field=['\"]([^'\"]+)['\"][^>]*>(.*?)</th>", re.S | re.I)
    for m in pattern.finditer(html):
        name = m.group(1)
        label = unescape(re.sub(r"<[^>]+>", "", m.group(2))).strip()
        if name not in labels:
            fields.append(name)
            labels[name] = label
    if not fields:
        raise RuntimeError(f"{entity}: 列表页未解析到任何字段（页面长度 {len(html)}）")
    # 并入该实体需额外抓取的字段（接口可取但列表页默认不显示）
    for code, label in EXTRA_FIELDS.get(entity, []):
        if code not in labels:
            fields.append(code)
            labels[code] = label
    return fields, labels


def fetch_grid(opener, entity: str, fields: list[str], page_no: int,
               page_size: int = PAGE_SIZE) -> dict:
    showing = ",".join(fields)
    # 排序字段留空：CRM 端不接受 sortField="id"（报 No such field: id，HTTP 500）。
    # 改用 CRM 默认顺序 + crm_id 去重，保证数据变动时不重复也不遗漏（复核意见第6点）。
    body = ('{entityName="%s",showingFields="%s",pageNo=%d,pageSize=%d,'
            'filter="",sortField="",ascending="true"}'
            % (entity, showing, page_no, page_size)).encode("utf-8")
    url = (f"{BASE}/genericEntity/getGridData?no_loadbar&entity={entity}"
           f"&pageNum={page_no}&pageSize={page_size}")
    req = Request(url, data=body,
                  headers={"Content-Type": "text/plain; charset=UTF-8",
                           "X-Requested-With": "XMLHttpRequest"})
    text = opener.open(req, timeout=30).read().decode("utf-8", "replace")
    data = json.loads(text)
    if "rows" not in data:
        raise RuntimeError(f"{entity}: 取数响应异常：{text[:200]}")
    return data


def cell_value(cell: dict) -> str:
    """把网格单元格的 value 统一转成字符串；引用字段附带 id。"""
    value = cell.get("value")
    if isinstance(value, (dict, list)):
        value = json.dumps(value, ensure_ascii=False)
    if value is None:
        value = ""
    ident = cell.get("id")
    if ident and cell.get("type") == "reference":
        return f"{value}|{ident}"
    return str(value)


def rows_to_dicts(rows: list, fields: list[str]) -> list[dict]:
    """row[0] 是主键单元格，其余按 fields 顺序对齐。"""
    result = []
    for row in rows:
        if not isinstance(row, list) or not row:
            continue
        item = {"crm_id": cell_value(row[0])}
        for idx, name in enumerate(fields):
            cell = row[idx + 1] if idx + 1 < len(row) else {}
            item[name] = cell_value(cell) if isinstance(cell, dict) else ""
        result.append(item)
    return result


def data_start() -> str:
    """从 config/data_range.json 读取展示起始期间，默认 2026-01。"""
    cfg_path = Path(__file__).resolve().parents[1] / "config" / "data_range.json"
    try:
        cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
        return str(cfg.get("start") or "").strip()
    except (OSError, ValueError):
        return ""


def within_start(row: dict, start: str) -> bool:
    """按行内日期字段判断是否 >= 起始期间；无日期字段时保留。

    2026-12-09：发票实体优先用「财务实际开票日期」判断，避免申请日期早、
    财务实际开票日期在起始期之后的发票（如艾亿欧那张）被误过滤。
    """
    if not start:
        return True
    date_keys = ("createdOn", "orderDate", "invoiceDate", "assigned_at",
                 "approved_at", "receivedDate", "actualPaymentDate", "date", "period")
    if "c__caiwushijikaipiaoriqi" in row:
        actual = str(row.get("c__caiwushijikaipiaoriqi") or "").strip()
        if actual:
            date_keys = ("c__caiwushijikaipiaoriqi",) + date_keys
    dates = [str(row.get(k) or "") for k in date_keys]
    for value in dates:
        m = re.match(r"^(\d{4})[-/](\d{1,2})", value)
        if m:
            period = f"{m.group(1)}-{int(m.group(2)):02d}"
            return period >= start
    return True  # 无日期字段不擅自排除，避免误删


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    header = ["crm_id"] + fields
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    global full_mode
    full_mode = ("--full" in sys.argv[1:])
    opener = build_opener_with_session()
    started_at = datetime.now().isoformat(timespec="seconds")
    report = {
        "base": BASE,
        "sync_started_at": started_at,
        "generated_at": started_at,
        "page_size": PAGE_SIZE,
        "max_pages": MAX_PAGES,
        "sort_field": "",
        "ascending": True,
        "sort_note": "CRM 端不接受 sortField=id（HTTP 500: No such field），改用默认顺序 + crm_id 去重",
        "overlap_window": 1,
        "account": USER,
        "date_range": ("全量历史（--full，写入 .full 文件，不改变展示范围）"
                       if full_mode else os.environ.get("CRM_DATE_RANGE") or (
                           f"{data_start()} 起（按 config/data_range.json；原始文件仍存全量）")),
        "permission_note": "账号具备各实体列表页只读权限；权限清单需由公司书面确认后补录",
        "entities": {},
    }
    keys = [k for k in sys.argv[1:] if k in ENTITIES] or list(ENTITIES)
    for key in keys:
        entity, page_path = ENTITIES[key]
        try:
            fields, labels = fetch_fields(opener, entity, page_path)
            all_rows: list[dict] = []
            seen: set[str] = set()
            truncated = False
            page_no = 0
            for page_no in range(1, MAX_PAGES + 1):
                data = fetch_grid(opener, entity, fields, page_no)
                batch = rows_to_dicts(data.get("rows", []), fields)
                for row in batch:
                    if row["crm_id"] not in seen:
                        seen.add(row["crm_id"])
                        all_rows.append(row)
                if len(data.get("rows", [])) < PAGE_SIZE:
                    break
            else:
                # 循环用尽 MAX_PAGES 仍未遇到短页：视为截断，明确失败，不能当成功
                truncated = True
                raise RuntimeError(
                    f"{entity}: 已达 MAX_PAGES={MAX_PAGES} 上限且末页仍为满页，"
                    f"数据可能截断；请用 CRM_MAX_PAGES 调大后重跑，不得把截断当成功")
            fetched_count = len(all_rows)
            start = data_start()
            # --full：保留全量历史，但写到独立文件（crm_<key>.full.*）。
            # 不覆盖按展示范围过滤的 crm_<key>.*，因此任何报表口径都不受影响；
            # 用途只有「项目主数据」这类按 ID 串线、不做期间过滤的底层场景。
            if full_mode:
                suffix = ".full"
                report_row_key = f"{key}_full"
            else:
                suffix = ""
                report_row_key = key
                if start:
                    all_rows = [r for r in all_rows if within_start(r, start)]
            (OUT / f"crm_{key}{suffix}.json").write_text(
                json.dumps(all_rows, ensure_ascii=False, indent=2), encoding="utf-8")
            (OUT / f"crm_{key}{suffix}.fields.json").write_text(
                json.dumps({"entity": entity, "page": page_path, "fields": fields,
                            "labels": labels}, ensure_ascii=False, indent=2), encoding="utf-8")
            write_csv(OUT / f"crm_{key}{suffix}.csv", all_rows, fields)
            report["entities"][report_row_key] = {
                "entity": entity, "fields": len(fields),
                "rows": len(all_rows), "rows_fetched": fetched_count,
                "rows_dropped_before_start": 0 if full_mode else fetched_count - len(all_rows),
                "pages": page_no, "truncated": truncated,
                "full_mode": full_mode,
                "fetched_at": datetime.now().isoformat(timespec="seconds")}
        except Exception as exc:
            report["entities"][key] = {"entity": entity, "error": str(exc)[:300],
                                       "fetched_at": datetime.now().isoformat(timespec="seconds")}
    report["sync_finished_at"] = datetime.now().isoformat(timespec="seconds")
    (OUT / "crm_import_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
