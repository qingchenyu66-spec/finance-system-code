#!/usr/bin/env python3
"""按「合同所属年份 + 合同收到月份」口径导入合同大表两个明细 sheet。

用户 2026-12-04 拍板的新规则（config/contract_count_rule.json）：
  1. 合同项目明细表：合同所属年份=2026 年，合同收到月份取文本中「合同X月回」的 X。
  2. 合同项目明细表 (AI)：同样年份与收到月份，且核算类型=框架。
输出独立的 data/staging/contract_received.csv，不覆盖 contract.csv，
以免影响应收应付（仍取原始未回款/未付款列）及其他报表。

用法：python3 scripts/import_contracts_received.py [--source 目录] [--year 2026]
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
from datetime import datetime
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parents[1]
RULE_FILE = ROOT / "config" / "contract_count_rule.json"
DEFAULT_SOURCE = Path(os.path.expanduser("~/Desktop/工作流"))
DEFAULT_OUT = ROOT / "data" / "staging"


def clean(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float):
        return round(v, 6)
    return str(v).strip()


def parse_received_month(text: str, rule: dict) -> int | None:
    """从「合同收到月份」自由文本解析合同收到的月份，不误取执行日期。"""
    s = str(text or "")
    cfg = rule.get("month_parse", {})
    m = re.search(cfg.get("pattern_primary", r"(?:合同)?(\d{1,2})月(?:已)?回"), s)
    if m:
        v = int(m.group(1))
        return v if 1 <= v <= 12 else None
    m = re.search(cfg.get("pattern_dated", r"合同\s*\d{4}\.(\d{1,2})\.\d+\s*回"), s)
    if m:
        return int(m.group(1))
    m = re.match(cfg.get("pattern_range", r"^\s*\d{4}\.(\d{1,2})\."), s)
    if m:
        return int(m.group(1))
    return None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--source", default=str(DEFAULT_SOURCE))
    ap.add_argument("--year", type=int, default=2026)
    ap.add_argument("--out", default=str(DEFAULT_OUT))
    args = ap.parse_args()

    rule = json.loads(RULE_FILE.read_text(encoding="utf-8"))
    src = Path(args.source) / rule["source_file"]
    out = Path(args.out) / "contract_received.csv"
    wb = openpyxl.load_workbook(src, read_only=True, data_only=True)

    # 两个 sheet 共有列（1–29、32 未付款、33 利润）位置一致。
    idx = {
        "project_status": 1, "accounting_type": 5, "completed_month": 3, "exec_month": 9,
        "company": 11, "project_name": 12, "contract_type": 13, "is_new_client": 14,
        "region": 15, "sales": 16, "media": 17, "payee": 18, "total_amount": 19,
        "receivable": 20, "receivable_due": 21, "received": 22, "received_month": 23,
        "unpaid": 24, "cost_vendor": 25, "cost_total": 26, "cost_paid": 27,
        "cost_due": 29, "unpaid_pay": 32, "gross_profit": 33,
    }
    fields = (["source_ref", "source_sheet", "contract_year", "contract_received_raw",
               "contract_received_month"] + list(idx))
    rows = []
    for sheet_cfg in rule["sources"]:
        sheet = sheet_cfg["sheet"]
        if sheet not in wb.sheetnames:
            raise SystemExit(f"源表缺少 sheet：{sheet}")
        ws = wb[sheet]
        wanted_type = sheet_cfg.get("accounting_type_filter")
        year_label = f"{args.year}年"
        for r, row in enumerate(ws.iter_rows(min_row=3, values_only=True), 3):
            if len(row) < 12 or not row[11]:
                continue
            year = clean(row[5])
            if year != year_label:
                continue
            atype = clean(row[4])
            if wanted_type and atype != wanted_type:
                continue
            raw = clean(row[9])
            month = parse_received_month(raw, rule)
            if month is None:
                continue
            item = {
                "source_ref": f"{rule['source_file']}::{sheet}!A{r}:AI{r}",
                "source_sheet": sheet,
                "contract_year": year,
                "contract_received_raw": raw,
                "contract_received_month": f"{args.year}-{month:02d}",
            }
            item.update({k: clean(row[c - 1] if c - 1 < len(row) else None)
                         for k, c in idx.items()})
            rows.append(item)
    wb.close()

    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    by_month: dict[str, int] = {}
    for item in rows:
        p = item["contract_received_month"]
        by_month[p] = by_month.get(p, 0) + 1
    print(f"已写入 {out}：{len(rows)} 行")
    print("逐月合同数：" + "，".join(f"{k}={by_month[k]}" for k in sorted(by_month)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
