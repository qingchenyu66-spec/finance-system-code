#!/usr/bin/env python3
"""导入《8、2026年内账经营情况表.xlsx》中系统缺失的两类固定成本明细。

来源工作表：
  人工明细  -> hr_cost_detail.csv  公司承担社保 / 公司承担公积金（按人、按月、按部门）
  管理费用表 -> overhead_monthly.csv 房租+物业 / 集团分摊房租物业费（按月、按公司）

只读原始 Excel，写标准 CSV 到 data/staging/；写前备份旧文件。原始 Excel 不改动。
"""
from __future__ import annotations

import csv
import shutil
import warnings
from datetime import datetime
from pathlib import Path

from openpyxl import load_workbook

warnings.filterwarnings("ignore")

ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT / "data" / "staging"
SRC = Path("/Users/aidiya/Desktop/工作流/8、2026年内账经营情况表.xlsx")


def period_of(value) -> str:
    if isinstance(value, (datetime,)):
        return value.strftime("%Y-%m")
    text = str(value or "").strip()
    if len(text) >= 7 and text[4] == "-":
        return text[:7]
    return ""


def num(value) -> float:
    try:
        return round(float(value or 0), 2)
    except (TypeError, ValueError):
        return 0.0


def backup(path: Path) -> None:
    if path.exists():
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        shutil.copy2(path, STAGING / f"_backup_{path.stem}.{stamp}")


def write_csv(name: str, header: list[str], rows: list[dict]) -> Path:
    path = STAGING / name
    backup(path)
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    return path


def import_labor(wb) -> tuple[str, int]:
    """人工明细：公司承担社保/公积金。"""
    ws = wb["人工明细"]
    header = [
        "period", "name", "department", "position",
        "company_social", "company_housing_fund", "total",
        "base_wage", "declared_wage", "source_ref",
    ]
    rows: list[dict] = []
    for r in range(2, ws.max_row + 1):
        name = str(ws.cell(r, 2).value or "").strip()
        period = period_of(ws.cell(r, 1).value)
        if not name or not period:
            continue
        item = {
            "period": period,
            "name": name,
            "department": str(ws.cell(r, 6).value or "").strip(),
            "position": str(ws.cell(r, 7).value or "").strip(),
            "company_social": num(ws.cell(r, 3).value),
            "company_housing_fund": num(ws.cell(r, 4).value),
            "total": num(ws.cell(r, 5).value),
            "base_wage": num(ws.cell(r, 9).value),
            "declared_wage": num(ws.cell(r, 10).value),
            "source_ref": f"内账经营情况表:人工明细!第{r}行",
        }
        rows.append(item)
    path = write_csv("hr_cost_detail.csv", header, rows)
    return path.name, len(rows)


def import_overhead(wb) -> tuple[str, int]:
    """管理费用表：房租+物业与集团分摊。"""
    ws = wb["管理费用表"]
    header = [
        "period", "company_short", "company_full",
        "reimbursement", "recruitment", "other", "promotion", "handling_fee",
        "rent_property", "vat", "income_tax",
        "group_alloc_rent", "group_alloc_other", "group_alloc_fee", "group_alloc_tax",
        "management_total", "source_ref",
    ]
    rows: list[dict] = []
    for r in range(2, ws.max_row + 1):
        period = period_of(ws.cell(r, 3).value)
        if not period:
            continue
        item = {
            "period": period,
            "company_short": str(ws.cell(r, 1).value or "").strip(),
            "company_full": str(ws.cell(r, 2).value or "").strip(),
            "reimbursement": num(ws.cell(r, 4).value),
            "recruitment": num(ws.cell(r, 5).value),
            "other": num(ws.cell(r, 6).value),
            "promotion": num(ws.cell(r, 8).value),
            "handling_fee": num(ws.cell(r, 9).value),
            "rent_property": num(ws.cell(r, 10).value),
            "vat": num(ws.cell(r, 11).value),
            "income_tax": num(ws.cell(r, 12).value),
            "group_alloc_rent": num(ws.cell(r, 13).value),
            "group_alloc_other": num(ws.cell(r, 14).value),
            "group_alloc_fee": num(ws.cell(r, 15).value),
            "group_alloc_tax": num(ws.cell(r, 16).value),
            "management_total": num(ws.cell(r, 17).value),
            "source_ref": f"内账经营情况表:管理费用表!第{r}行",
        }
        rows.append(item)
    path = write_csv("overhead_monthly.csv", header, rows)
    return path.name, len(rows)


def main() -> int:
    if not SRC.exists():
        print(f"源文件不存在：{SRC}")
        return 1
    wb = load_workbook(SRC, data_only=True)
    results = [import_labor(wb), import_overhead(wb)]
    for name, count in results:
        print(f"{name}: {count} 行")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
