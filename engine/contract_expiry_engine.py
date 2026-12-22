#!/usr/bin/env python3
"""员工劳动合同到期提醒引擎（全员只读）。

数据源：data/staging/dingtalk_roster.json 的 employees，字段来自钉钉智能人事
「现合同到期日」sys05-nowContractEndTime（2026-12-08 接入）。

规则：
  - 按今天计算距到期日的剩余天数；
  - 已过期（<0）/ 30 天内（0–30）/ 31–60 天：均属需提醒范围（到期前 60 天起）；
  - 60 天以上：不提醒但仍列示，便于查看；
  - 到期日为空：单列「待 HR 补录」，不参与提醒（钉钉字段存在但当前全员未填）。

本引擎只读，不修改任何源文件；数据为空时返回结构完整的空清单，供前端显示提示。
"""
from __future__ import annotations

import json
from datetime import date, datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ROSTER = ROOT / "data" / "staging" / "dingtalk_roster.json"

REMIND_DAYS = 60
URGENT_DAYS = 30

STATUS_CN = {
    "expired": "已过期",
    "urgent": "30天内到期",
    "soon": "31-60天到期",
    "later": "60天以上",
    "unfilled": "待HR补录到期日",
}


def _parse_date(value) -> date | None:
    """解析 YYYY-MM-DD / YYYY/MM/DD / 毫秒时间戳，失败返回 None。"""
    s = str(value or "").strip()
    if not s:
        return None
    if s.isdigit() and len(s) >= 10:
        try:
            return datetime.fromtimestamp(int(s) / 1000).date()
        except (ValueError, OSError, OverflowError):
            return None
    for fmt in ("%Y-%m-%d", "%Y/%m/%d", "%Y.%m.%d"):
        try:
            return datetime.strptime(s[:10], fmt).date()
        except ValueError:
            continue
    return None


def _status(days: int | None) -> str:
    if days is None:
        return "unfilled"
    if days < 0:
        return "expired"
    if days <= URGENT_DAYS:
        return "urgent"
    if days <= REMIND_DAYS:
        return "soon"
    return "later"


def contract_expiry(today: date | None = None) -> dict:
    """返回全员合同到期提醒清单与统计。"""
    today = today or date.today()
    roster: dict = {}
    if ROSTER.exists():
        try:
            roster = json.loads(ROSTER.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            roster = {}
    employees = roster.get("employees") or []

    items = []
    for e in employees:
        end = _parse_date(e.get("contract_end_date"))
        days = (end - today).days if end else None
        status = _status(days)
        items.append({
            "name": e.get("name", ""),
            "dept": e.get("dept", ""),
            "dingtalk_userid": e.get("dingtalk_userid", ""),
            "join_date": e.get("join_date", ""),
            "contract_start_date": e.get("contract_start_date") or "",
            "contract_end_date": end.isoformat() if end else "",
            "contract_type": e.get("contract_type") or "",
            "contract_period": e.get("contract_period") or "",
            "days_left": days,
            "status": status,
            "status_cn": STATUS_CN[status],
        })

    # 提醒范围：已过期 + 30天内 + 31-60天；按紧急程度排序（天数小的在前，未填的放最后）
    order = {"expired": 0, "urgent": 1, "soon": 2, "later": 3, "unfilled": 4}
    items.sort(key=lambda x: (order[x["status"]],
                              x["days_left"] if x["days_left"] is not None else 99999,
                              x["name"]))
    counts = {k: sum(1 for x in items if x["status"] == k) for k in STATUS_CN}
    remind_count = counts["expired"] + counts["urgent"] + counts["soon"]

    field = roster.get("contract_field") or {}
    return {
        "today": today.isoformat(),
        "remind_days": REMIND_DAYS,
        "urgent_days": URGENT_DAYS,
        "source": "钉钉智能人事花名册 sys05-nowContractEndTime",
        "generated_at": roster.get("generated_at", ""),
        "roster_version": roster.get("version", ""),
        "field_available": bool(field.get("available")),
        "field_note": field.get("note", ""),
        "total": len(items),
        "counts": counts,
        "remind_count": remind_count,
        "items": items,
    }
