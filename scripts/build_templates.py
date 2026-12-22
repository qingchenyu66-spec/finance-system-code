#!/usr/bin/env python3
"""按字段字典重建 9 类标准模板（中文列名 / 必填红底 / 字段说明页）。

用法：python3 scripts/build_templates.py
修改 templates/templates_manifest.json 后运行本脚本即可同步所有 Excel 模板。
"""
from __future__ import annotations

import json
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

ROOT = Path(__file__).resolve().parent.parent
TEMPLATES = ROOT / "templates"
MANIFEST = TEMPLATES / "templates_manifest.json"

HEAD_FILL = PatternFill("solid", fgColor="DDEBF7")
REQ_FILL = PatternFill("solid", fgColor="FFC7CE")
REQ_FONT = Font(color="9C0006", bold=True)
HEAD_FONT = Font(bold=True)


def build(kind: str, spec: dict) -> Path:
    wb = Workbook()
    ws = wb.active
    ws.title = "录入模板"
    note = wb.create_sheet("字段说明")

    for idx, col in enumerate(spec["columns"], 1):
        cell = ws.cell(1, idx, f"{col['cn']} *" if col["required"] else col["cn"])
        cell.font = REQ_FONT if col["required"] else HEAD_FONT
        cell.fill = REQ_FILL if col["required"] else HEAD_FILL
        cell.alignment = Alignment(horizontal="center", vertical="center")
        ws.column_dimensions[get_column_letter(idx)].width = max(14, min(26, len(col["cn"]) * 2 + 6))
    ws.freeze_panes = "A2"
    ws.row_dimensions[1].height = 24

    headers = ["列名", "字段名", "类型", "必填", "说明/示例"]
    for idx, name in enumerate(headers, 1):
        cell = note.cell(1, idx, name)
        cell.font = HEAD_FONT
        cell.fill = HEAD_FILL
    for row, col in enumerate(spec["columns"], 2):
        note.cell(row, 1, col["cn"])
        note.cell(row, 2, col["key"])
        note.cell(row, 3, col["type"])
        note.cell(row, 4, "是" if col["required"] else "否")
        note.cell(row, 5, col.get("desc", ""))
    for idx, width in enumerate((22, 22, 10, 10, 58), 1):
        note.column_dimensions[get_column_letter(idx)].width = width
    note.freeze_panes = "A2"

    path = TEMPLATES / spec["file"]
    wb.save(path)
    return path


def main() -> None:
    manifest = json.loads(MANIFEST.read_text(encoding="utf-8"))
    for kind, spec in manifest.items():
        path = build(kind, spec)
        print(f"{kind}: {path.name}（{len(spec['columns'])} 列）")


if __name__ == "__main__":
    main()
