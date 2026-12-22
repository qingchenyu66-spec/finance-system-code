#!/usr/bin/env python3
"""把已导入 staging 的历史数据转换成新标准模板格式（中文列名）。

用途：需要把历史数据通过「数据录入 → 上传 Excel」重新走一遍时使用。
本脚本只生成文件到 converted/，不写 entries.json、不自动导入、不改动 staging 原始文件。

用法：python3 scripts/convert_legacy_to_templates.py
"""
from __future__ import annotations

import csv
import json
import re
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
STAGING = ROOT / "data" / "staging"
MANIFEST = ROOT / "templates" / "templates_manifest.json"
OUT = ROOT / "converted"

REQ_FILL = PatternFill("solid", fgColor="FFC7CE")
REQ_FONT = Font(color="9C0006", bold=True)
HEAD_FILL = PatternFill("solid", fgColor="DDEBF7")
HEAD_FONT = Font(bold=True)


def read(name: str) -> list[dict]:
    path = STAGING / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def val(row: dict, *keys: str) -> str:
    for key in keys:
        if row.get(key) not in (None, ""):
            return str(row[key]).strip()
    return ""


def source_month(ref: str) -> str:
    m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月", ref or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}" if m else ""


def map_ledger() -> list[dict]:
    out = []
    for r in read("ledger.csv"):
        period = val(r, "period")
        out.append({
            "date": period[:10], "bank_account": val(r, "bank"),
            "company": val(r, "company"), "summary": val(r, "summary"),
            "counterparty": val(r, "counterparty"), "income": val(r, "income"),
            "expense": val(r, "expense"), "subject": val(r, "subject"),
            "dept_category": val(r, "dept_category"), "note": val(r, "note"),
        })
    return out


def map_salary() -> list[dict]:
    out = []
    for r in read("salary_legacy.csv"):
        out.append({
            "period": source_month(r.get("source_ref")), "name": val(r, "name"),
            "company": val(r, "company"), "monthly_wage": val(r, "monthly_wage"),
            "actual_days": val(r, "actual_days"), "performance": val(r, "finance_performance"),
            "commission": val(r, "commission"), "bonus": val(r, "performance_bonus"),
            "other_deduction": val(r, "other_deduction"),
            "social_insurance": val(r, "social_insurance"),
            "housing_fund": val(r, "housing_fund"), "individual_tax": val(r, "individual_tax"),
            "net_pay": val(r, "net_pay"), "note": "历史签字工资表原列口径，未重新映射",
        })
    return out


def map_exec() -> list[dict]:
    sources = [("exec_ai.csv", "AI", "优化词语", "实际服务时间", "是否完成"),
               ("exec_outdoor.csv", "户外", "媒体形式", "实际发布时间", "发布情况"),
               ("exec_online.csv", "线上", "", "执行时间", "")]
    out = []
    for filename, biz, form_col, time_col, status_col in sources:
        for r in read(filename):
            out.append({
                "biz_line": biz, "crm_project": val(r, "CRM确认单项目名称"),
                "project": val(r, "项目"), "sales": val(r, "销售"),
                "status": val(r, status_col) if status_col else "",
                "media_form": val(r, form_col) if form_col else "",
                "actual_time": val(r, time_col),
                "note": f"由历史执行台账 {filename} 转换",
            })
    return out


def write_template(kind: str, spec: dict, rows: list[dict], suffix: str) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "录入模板"
    note = wb.create_sheet("字段说明")
    cols = spec["columns"]

    for idx, col in enumerate(cols, 1):
        cell = ws.cell(1, idx, f"{col['cn']} *" if col["required"] else col["cn"])
        cell.font = REQ_FONT if col["required"] else HEAD_FONT
        cell.fill = REQ_FILL if col["required"] else HEAD_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(idx)].width = max(14, min(26, len(col["cn"]) * 2 + 6))
    for ridx, row in enumerate(rows, 2):
        for cidx, col in enumerate(cols, 1):
            ws.cell(ridx, cidx, row.get(col["key"], ""))
    ws.freeze_panes = "A2"

    for idx, name in enumerate(["列名", "字段名", "类型", "必填", "说明/示例"], 1):
        cell = note.cell(1, idx, name)
        cell.font = HEAD_FONT
        cell.fill = HEAD_FILL
    for ridx, col in enumerate(cols, 2):
        note.cell(ridx, 1, col["cn"])
        note.cell(ridx, 2, col["key"])
        note.cell(ridx, 3, col["type"])
        note.cell(ridx, 4, "是" if col["required"] else "否")
        note.cell(ridx, 5, col.get("desc", ""))
    for idx, width in enumerate((22, 22, 10, 10, 58), 1):
        note.column_dimensions[get_column_letter(idx)].width = width

    path = OUT / f"{kind}_历史{suffix}.xlsx"
    wb.save(path)
    return path


def main() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [("银行流水", map_ledger, "2026全年"),
            ("工资表", map_salary, "2026-10"),
            ("项目执行台账", map_exec, "执行台账")]
    for kind, mapper, suffix in jobs:
        rows = mapper()
        path = write_template(kind, manifest[kind], rows, suffix)
        print(f"{kind}: {len(rows)} 行 -> {path.name}")
    print("说明：仅生成文件，未导入系统、未写 entries.json；如需导入请在「数据录入」页上传。")


if __name__ == "__main__":
    main()
