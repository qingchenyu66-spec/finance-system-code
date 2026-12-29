#!/usr/bin/env python3
"""按月判断员工在职状态（在职 / 离职当月 / 已离职）。

用户口径（2026-12-02）：
- 离职员工在其在职最后一个月仍进入钉钉考勤、差异核对、工资与提成核算，
  但所有相关行在界面标红，便于财务区分；
- 最后一个月之后不再显示、不再参与核算；
- 不按“没有逐日打卡”一刀切排除，董事长/副总裁等高管仍保留。

识别方式：
1. 姓名含“离职”标记（如“丁晖远（离职）”）；
2. 行内状态字段明确为“离职”；
3. 姓名归一化后命中 config/employee_status.json 的 excluded_names / name_aliases。

最后在职月份来自配置 last_active_month；默认按现有 10 月工资/提成/签字考勤推定为 2026-10，
如实际月份不同，只需修改配置即可，无需改代码。
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STATUS_FILE = ROOT / "config" / "employee_status.json"
LEDGER_FILE = ROOT / "config" / "employee_ledger.json"
SHARED_ALIAS_FILE = ROOT / "config" / "name_aliases.json"
NAME_MARKERS = ("离职",)


def _ledger() -> dict:
    """读取人员在职台账；不存在或非法时返回空字典。"""
    try:
        return json.loads(LEDGER_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _ledger_index() -> dict:
    """按规范姓名索引台账记录。"""
    led = _ledger()
    aliases = {normalize_name(k): normalize_name(v)
               for k, v in _shared_aliases().items()}
    aliases.update({normalize_name(k): normalize_name(v)
                    for k, v in (led.get("name_aliases") or {}).items()})
    idx: dict[str, dict] = {}
    for rec in led.get("records") or []:
        nm = normalize_name(rec.get("name"))
        nm = aliases.get(nm, nm)
        if nm:
            idx[nm] = rec
    return idx


def text(v) -> str:
    return "" if v is None else str(v).strip()


def normalize_name(v) -> str:
    """把“丁晖远（离职）”归一化为“丁晖远”。"""
    name = text(v)
    name = re.sub(r"[（(][^）)]*离职[^）)]*[）)]", "", name)
    return name.strip()


def _config() -> dict:
    try:
        return json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"excluded_names": []}


def _shared_aliases() -> dict:
    """读取随代码分发的跨源姓名别名（本地员工状态配置可覆盖）。"""
    try:
        return json.loads(SHARED_ALIAS_FILE.read_text(encoding="utf-8")).get("aliases") or {}
    except (OSError, ValueError):
        return {}


def canonical_name(v) -> str:
    cfg = _config()
    aliases = {}
    for k, val in _shared_aliases().items():
        aliases[normalize_name(k)] = normalize_name(val)
    for k, val in (cfg.get("name_aliases") or {}).items():
        aliases[normalize_name(k)] = normalize_name(val)
    name = normalize_name(v)
    return aliases.get(name, name)


def _row_name(row: dict) -> str:
    """取行内姓名：工资/考勤用 name，提成确认表用 sales。"""
    for key in ("name", "sales", "销售", "员工姓名"):
        value = text(row.get(key))
        if value:
            return value
    return ""


def exclusion_reason(row: dict) -> str:
    """返回离职识别原因；空字符串表示非离职人员。台账优先，旧配置兜底。"""
    name = _row_name(row)
    if not name:
        return ""
    if any(marker in name for marker in NAME_MARKERS):
        return "姓名含离职标记"
    status = text(row.get("status")) or text(row.get("employee_status"))
    if any(marker in status for marker in NAME_MARKERS):
        return "人员状态为离职"
    canon = canonical_name(name)
    # 1) 人员在职台账优先
    rec = _ledger_index().get(canon)
    if rec:
        rec_status = text(rec.get("status"))
        if any(marker in rec_status for marker in NAME_MARKERS):
            return "人员在职台账"
        if rec.get("last_work_month"):
            return "人员在职台账"
    # 2) 兼容旧配置名单
    excluded = {normalize_name(x) for x in _config().get("excluded_names", [])}
    if canon in excluded:
        return "离职人员清单"
    return ""


def is_departed(row: dict) -> bool:
    return bool(exclusion_reason(row))


def employee_status(row: dict, period: str = "") -> str:
    """返回 active / last_month / inactive。"""
    if not is_departed(row):
        return "active"
    canon = canonical_name(_row_name(row))
    # 台账优先取最后在职月
    rec = _ledger_index().get(canon)
    last_month = text(rec.get("last_work_month")) if rec else ""
    if not last_month:
        # 兼容旧配置
        last_month = text((_config().get("last_active_month") or {}).get(canon))
    if not last_month:
        return "inactive"
    period = text(period)
    if not period:
        return "inactive"
    if period > last_month:
        return "inactive"
    if period == last_month:
        return "last_month"
    return "active"


def configured_excluded_names() -> list[str]:
    """离职人员规范姓名：台账 + 旧配置合并去重（别名不重复计数）。

    台账现在也记录在在职员工（含新入职），因此只统计有 last_work_month
    或状态为离职的记录，避免把在职人员误算为“已排除”。
    """
    names = {canonical_name(x) for x in _config().get("excluded_names", []) if text(x)}
    for name, rec in _ledger_index().items():
        status = text(rec.get("status"))
        if rec.get("last_work_month") or any(m in status for m in NAME_MARKERS):
            names.add(name)
    return sorted(n for n in names if n)


def is_inactive(row: dict, period: str | None = None) -> bool:
    """兼容旧调用：不传期间时按“已离职”判断；传期间时按月份判断。"""
    if period is None:
        return is_departed(row)
    return employee_status(row, period) == "inactive"


def split_rows(rows: list[dict], period: str | None = None) -> tuple[list[dict], list[dict]]:
    """返回（纳入核算的行，不纳入的行）。"""
    keep, drop = [], []
    for r in rows or []:
        (drop if is_inactive(r, period) else keep).append(r)
    return keep, drop


def active_rows(rows: list[dict], period: str | None = None) -> list[dict]:
    return split_rows(rows, period)[0]


def annotate_rows(rows: list[dict], period: str) -> list[dict]:
    """复制行并附加 `_employee_status`，供前端标红使用。"""
    out = []
    for r in rows or []:
        item = dict(r)
        item["_employee_status"] = employee_status(item, period)
        item["_employee_mark"] = "离职" if item["_employee_status"] == "last_month" else "在职"
        out.append(item)
    return out


def active_count(rows: list[dict], period: str | None = None) -> int:
    return len(active_rows(rows, period))
