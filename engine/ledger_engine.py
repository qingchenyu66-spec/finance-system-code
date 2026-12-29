#!/usr/bin/env python3
"""人员在职台账引擎：读取台账、确认/驳回钉钉草稿、手工增删改。

台账是离职判断的唯一数据源。所有写操作留痕（写入操作人与时间），
并保留历史版本备份，避免误改后无法恢复。
"""
from __future__ import annotations

import json
import shutil
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
LEDGER_FILE = ROOT / "config" / "employee_ledger.json"
DRAFT_FILE = ROOT / "data" / "staging" / "dingtalk_resignation_draft.json"
BACKUP_DIR = ROOT / "data" / "ledger_history"


def _load_ledger() -> dict:
    try:
        return json.loads(LEDGER_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"version": "empty", "records": [], "name_aliases": {}}


def _backup(ledger: dict) -> None:
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = BACKUP_DIR / f"employee_ledger_{ts}.json"
    dst.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")


def _save_ledger(ledger: dict) -> None:
    _backup(ledger)  # 写前备份旧版本
    ledger["version"] = _next_version(ledger.get("version", ""))
    LEDGER_FILE.write_text(json.dumps(ledger, ensure_ascii=False, indent=2), encoding="utf-8")


def _next_version(cur: str) -> str:
    """版本号末尾数字 +1，保持 2026-12-01-ledger-NN 格式。"""
    import re
    m = re.search(r"-(\d+)$", cur or "")
    if m:
        return cur[:m.start(1)] + f"{int(m.group(1)) + 1:02d}"
    return (cur or "ledger") + "-01"


def get_ledger() -> dict:
    """返回台账 + 草稿摘要，供前端展示。草稿逐条标记是否已在台账，避免重复写入。"""
    ledger = _load_ledger()
    draft = load_draft()
    existing = {(r.get("name") or "").strip() for r in ledger.get("records") or []}
    draft_recs = [dict(r, already_in_ledger=(r.get("name") or "").strip() in existing)
                  for r in (draft.get("records") or [])]
    return {
        "version": ledger.get("version", ""),
        "policy": ledger.get("policy", ""),
        "records": ledger.get("records") or [],
        "name_aliases": ledger.get("name_aliases") or {},
        "draft": {
            "generated_at": draft.get("generated_at", ""),
            "status": draft.get("status", ""),
            "queried_user_count": draft.get("queried_user_count", 0),
            "returned_count": draft.get("returned_count", 0),
            "note": draft.get("note", ""),
            "policy": draft.get("policy", ""),
            "records": draft_recs,
        },
    }


def load_draft() -> dict:
    try:
        return json.loads(DRAFT_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"status": "none", "records": []}


def confirm_draft(indices: list[int], operator: str) -> dict:
    """确认草稿中的若干条，写入台账；写后草稿标记已确认条数。"""
    draft = load_draft()
    recs = draft.get("records") or []
    if not recs:
        return {"ok": False, "error": "没有待确认的钉钉草稿，请先运行离职同步器"}
    ledger = _load_ledger()
    existing = {(r.get("name") or "").strip() for r in ledger.get("records") or []}
    existing_before = set(existing)
    added = []
    already_exists = []
    for i in indices:
        if i < 0 or i >= len(recs):
            continue
        src = recs[i]
        name = (src.get("name") or "").strip()
        if not name:
            continue
        if name in existing:
            already_exists.append(name)
            continue
        ledger.setdefault("records", []).append({
            "name": name,
            "user_id": src.get("user_id", ""),
            "status": src.get("status_cn") or "已离职",
            "last_work_month": src.get("last_work_month", ""),
            "source": "钉钉自动抓取",
            "note": f"财务 {operator} 确认于 {datetime.now().strftime('%Y-%m-%d %H:%M')}",
        })
        existing.add(name)
        added.append(name)
    if not added:
        if already_exists:
            return {"ok": False, "error": f"这 {len(already_exists)} 人已在台账，无需重复写入：{'、'.join(already_exists)}",
                    "already_exists": already_exists}
        return {"ok": False, "error": "所选条目无效，请重新勾选"}
    _save_ledger(ledger)
    # 草稿标记为部分已确认，避免重复写入
    draft["status"] = "partially_confirmed"
    draft["confirmed_at"] = datetime.now().isoformat(timespec="seconds")
    draft["confirmed_by"] = operator
    draft["confirmed_names"] = added
    DRAFT_FILE.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True, "added": added}


def dismiss_draft(operator: str) -> dict:
    """驳回整份草稿（不清空数据，仅标记状态，便于追溯）。"""
    draft = load_draft()
    if not draft.get("records"):
        return {"ok": False, "error": "没有待确认的草稿"}
    draft["status"] = "dismissed"
    draft["dismissed_at"] = datetime.now().isoformat(timespec="seconds")
    draft["dismissed_by"] = operator
    DRAFT_FILE.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"ok": True}


def upsert_record(values: dict, operator: str) -> dict:
    """手工新增或按姓名更新一条台账记录。"""
    ledger = _load_ledger()
    name = (values.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "姓名不能为空"}
    last_month = (values.get("last_work_month") or "").strip()
    if last_month and not _valid_period(last_month):
        return {"ok": False, "error": "最后在职月份格式应为 YYYY-MM"}
    rec = {
        "name": name,
        "user_id": (values.get("user_id") or "").strip(),
        "status": (values.get("status") or "已离职").strip(),
        "last_work_month": last_month,
        "source": "手工维护",
        "note": f"{operator} 于 {datetime.now().strftime('%Y-%m-%d %H:%M')} 维护",
    }
    records = ledger.setdefault("records", [])
    for i, existing in enumerate(records):
        if (existing.get("name") or "").strip() == name:
            records[i] = rec
            break
    else:
        records.append(rec)
    _save_ledger(ledger)
    return {"ok": True, "name": name}


def delete_record(name: str, operator: str) -> dict:
    ledger = _load_ledger()
    before = len(ledger.get("records") or [])
    ledger["records"] = [r for r in (ledger.get("records") or [])
                         if (r.get("name") or "").strip() != name.strip()]
    if len(ledger["records"]) == before:
        return {"ok": False, "error": "未找到该人员"}
    _save_ledger(ledger)
    return {"ok": True, "name": name}


def available_months() -> list[str]:
    """返回有钉钉月度考勤数据的月份列表（YYYY-MM，升序）。"""
    import re
    staging = ROOT / "data" / "staging"
    months = set()
    for p in staging.glob("dingtalk_api_????-??.csv"):
        m = re.search(r"(\d{4}-\d{2})", p.name)
        if m:
            months.add(m.group(1))
    return sorted(months)


def monthly_active(period: str) -> dict:
    """按月份统计在职人员总人数和明细。

    口径与钉钉月度明细、核算完全一致：以当月钉钉考勤 CSV 为名单，
    经 employee_filter 按人员在职台账过滤（离职当月标红保留、之后剔除）。
    """
    import csv
    import re
    from engine import employee_filter

    if not re.match(r"^\d{4}-\d{2}$", period or ""):
        return {"error": "月份格式应为 YYYY-MM", "period": period or ""}
    months = available_months()
    if period not in months:
        return {"error": f"{period} 无钉钉考勤数据", "period": period, "months": months}

    csv_path = ROOT / "data" / "staging" / f"dingtalk_api_{period}.csv"
    with csv_path.open(encoding="utf-8-sig", newline="") as fh:
        raw = list(csv.DictReader(fh))
    active, excluded = employee_filter.split_rows(raw, period)
    rows = employee_filter.annotate_rows(active, period)
    ledger = _load_ledger()
    by_name = {employee_filter.canonical_name(r.get("name")): r
               for r in ledger.get("records") or []}
    detail = []
    for r in rows:
        name = (r.get("name") or "").strip()
        rec = by_name.get(employee_filter.canonical_name(name)) or {}
        detail.append({
            "name": name,
            "dept": r.get("dept") or "",
            "dingtalk_userid": r.get("dingtalk_userid") or "",
            "status": "离职当月" if r.get("_employee_status") == "last_month" else "在职",
            "last_work_month": rec.get("last_work_month") or "",
            "ledger_status": rec.get("status") or "",
            "source": rec.get("source") or "",
        })
    last_month_count = sum(1 for d in detail if d["status"] == "离职当月")
    return {
        "period": period,
        "months": months,
        "total": len(detail),
        "last_month_count": last_month_count,
        "excluded_count": len(excluded),
        "rows": detail,
        "note": "口径与系统核算一致：离职员工在最后在职月份仍计入并标红，之后月份剔除；名单来自当月钉钉考勤抓取值，按人员在职台账过滤。",
    }


def _valid_period(s: str) -> bool:
    import re
    return bool(re.match(r"^\d{4}-\d{2}$", s))
