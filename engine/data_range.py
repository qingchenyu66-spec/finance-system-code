#!/usr/bin/env python3
"""数据起始期间过滤：系统只展示配置起始月之后的数据，原始文件不删除。

配置见 config/data_range.json。所有页面/报表统一通过本模块判断期间是否在范围内；
需要恢复更早数据时，只需把 start 改回对应月份（如 2024-01），无需重新导入。
"""
from __future__ import annotations

import csv
import json
import re
from functools import lru_cache
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "data_range.json"
STAGING = ROOT / "data" / "staging"


@lru_cache(maxsize=1)
def config() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"start": "", "end": None, "period_fields": {}}


def start_period() -> str:
    return str(config().get("start") or "").strip()


def end_period() -> str:
    return str(config().get("end") or "").strip()


def in_range(period: str) -> bool:
    """期间 YYYY-MM 是否在展示范围内；空期间默认保留（避免误删标识行）。"""
    p = str(period or "")[:7]
    if not re.match(r"^\d{4}-\d{2}$", p):
        return True
    start = start_period()
    end = end_period()
    if start and p < start:
        return False
    if end and p > end:
        return False
    return True


def parse_period(*values) -> str:
    """从多个候选值中提取第一个 YYYY-MM 期间。"""
    for v in values:
        s = str(v or "").strip()
        if not s:
            continue
        m = re.match(r"^(\d{4})[-/](\d{1,2})", s)
        if m:
            return f"{m.group(1)}-{int(m.group(2)):02d}"
        m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月", s)
        if m:
            return f"{m.group(1)}-{int(m.group(2)):02d}"
        # CRM 单号内嵌日期，如 CRM:SalesOrder:20220411-27A
        m = re.search(r"(\d{4})(\d{2})(\d{2})", s)
        if m and 1990 <= int(m.group(1)) <= 2100 and 1 <= int(m.group(2)) <= 12:
            return f"{m.group(1)}-{m.group(2)}"
    return ""


def period_fields(filename: str) -> list[str]:
    return list((config().get("period_fields") or {}).get(filename, []))


@lru_cache(maxsize=None)
def linked_date_spec(filename: str) -> dict:
    """返回某草稿文件的 CRM 关联日期配置；无配置返回空字典。"""
    return dict((config().get("linked_date_sources") or {}).get(filename, {}))


@lru_cache(maxsize=None)
def linked_date_index(filename: str) -> dict[str, str]:
    """构建 CRM 原始表 单号 -> createdOn 索引。

    发票草稿 source_ref 末段可能是 invoiceNumber 或 crm_id，两类都建键；
    报销草稿末段是 crm_id。原始表在 data/staging/，只读不修改。
    """
    spec = linked_date_spec(filename)
    if not spec:
        return {}
    src = STAGING / spec.get("source", "")
    if not src.exists():
        return {}
    id_fields = spec.get("id_fields") or []
    date_field = spec.get("date_field", "createdOn")
    index: dict[str, str] = {}
    with src.open(encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            created = str(row.get(date_field) or "").strip()
            if not created:
                continue
            for field in id_fields:
                key = str(row.get(field) or "").strip()
                if key and key not in index:
                    index[key] = created
    return index


def linked_period(row: dict, filename: str) -> str:
    """用 source_ref 末段关联 CRM 原始表，取 createdOn 的 YYYY-MM 期间。"""
    spec = linked_date_spec(filename)
    if not spec:
        return ""
    ref = str(row.get("source_ref") or "").strip()
    if not ref:
        return ""
    ref_id = ref.split(":")[-1].strip()
    created = linked_date_index(filename).get(ref_id, "")
    return parse_period(created)


def row_in_range(row: dict, filename: str) -> bool:
    """按文件名对应的期间字段判断该行是否应展示。

    发票/报销草稿的 source_ref 为纯 CRM 单号、不含日期，先用 CRM 关联
    createdOn 取期间；关联不到时回退到 source_ref 直接解析（空期间默认保留）。
    """
    fields = period_fields(filename)
    candidates = [row.get(f) for f in fields]
    candidates.append(row.get("source_ref"))
    period = parse_period(*candidates)
    if not period and linked_date_spec(filename):
        period = linked_period(row, filename)
    return in_range(period)


def filter_rows(rows: list[dict], filename: str) -> list[dict]:
    return [r for r in rows if row_in_range(r, filename)]
