#!/usr/bin/env python3
"""从《8、艾迪亚2026年业务情况汇总.xlsx》线上 sheet 提取线上合同。

目的：合同大表按完成月份过滤时，线上合同因 completed_month 为空而漏出报表。
本脚本把线上 sheet 中未被合同大表已归集月份覆盖的合同单独写入 staging，
供项目经营/经营情况报表合并读取，避免重复计数。

用法：
    python3 scripts/import_business_summary_online.py
"""
from __future__ import annotations

import csv
import re
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
SRC = Path("/Users/aidiya/Desktop/工作流/8、艾迪亚2026年业务情况汇总.xlsx")
CONTRACT_CSV = ROOT / "data" / "staging" / "contract.csv"
OUT = ROOT / "data" / "staging" / "contract_online_summary.csv"


def text(v) -> str:
    return "" if v is None else str(v).strip()


def num(v) -> float:
    try:
        return float(str(v or "").replace(",", "").replace("¥", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0


def norm(v) -> str:
    return re.sub(r"[\s（）()\-—_]+", "", text(v))


def month_of(v) -> str:
    if isinstance(v, datetime):
        return v.strftime("%Y-%m")
    m = re.match(r"(\d{4})[-年/](\d{1,2})", text(v))
    return f"{m.group(1)}-{int(m.group(2)):02d}" if m else ""


def main() -> int:
    if not SRC.exists():
        raise SystemExit(f"源文件不存在：{SRC}")
    wb = load_workbook(SRC, read_only=True, data_only=True)
    if "线上" not in wb.sheetnames:
        raise SystemExit("《艾迪亚2026年业务情况汇总.xlsx》缺少「线上」工作表")

    with CONTRACT_CSV.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        fields = list(reader.fieldnames or [])
        existing = list(reader)

    covered = {norm(r.get("project_name")) for r in existing
               if text(r.get("completed_month"))}

    rows = []
    skipped = []
    ws = wb["线上"]
    for idx, raw in enumerate(ws.iter_rows(min_row=2, values_only=True), 2):
        name = text(raw[2]) if len(raw) > 2 else ""
        if not name:
            continue
        key = norm(name)
        if key in covered:
            skipped.append({"name": name, "reason": "合同大表已有完成月份归集，跳过避免重复"})
            continue
        month = month_of(raw[0]) if raw else ""
        if not month:
            skipped.append({"name": name, "reason": "线上 sheet 无有效合同日期"})
            continue
        amount = num(raw[4]) if len(raw) > 4 else 0.0
        unpaid = num(raw[8]) if len(raw) > 8 else 0.0
        cost = num(raw[6]) if len(raw) > 6 else 0.0
        profit = num(raw[7]) if len(raw) > 7 else 0.0
        row = {k: "" for k in fields}
        row.update({
            "source_ref": f"8、艾迪亚2026年业务情况汇总.xlsx::线上!第{idx}行",
            "project_status": "线上业务汇总",
            "accounting_type": "按执行",
            "completed_month": f"{month}-01",
            "exec_month": f"{month}-01",
            "company": "",
            "project_name": name,
            "contract_type": text(raw[1]) if len(raw) > 1 else "",
            "sales": text(raw[3]) if len(raw) > 3 else "",
            "total_amount": round(amount, 2) if amount else "",
            "received": round(amount - unpaid, 2) if amount and amount >= unpaid else "",
            "unpaid": round(unpaid, 2) if unpaid else "",
            "cost_total": round(cost, 2) if cost else "",
            "gross_profit": round(profit, 2) if profit else round(amount - cost, 2),
        })
        rows.append(row)

    OUT.parent.mkdir(parents=True, exist_ok=True)
    with OUT.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)

    print(f"已写入 {OUT.relative_to(ROOT)}：{len(rows)} 笔线上合同")
    for r in rows:
        print(f"  {r['completed_month'][:7]} | {r['project_name']} | ¥{r['total_amount'] or 0}")
    if skipped:
        print(f"跳过 {len(skipped)} 笔：")
        for s in skipped:
            print(f"  {s['name']} — {s['reason']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
