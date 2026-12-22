#!/usr/bin/env python3
"""提成确认表统一读取口径。

2026-12-04 修正：2026-10 户外表误取「2026年全年业绩及阶梯提成计算」全年累计，
导致销售提成绩效报表合同额/成本/毛利/提成全部错误。统一改取：
  - 户外 / AI：「员工提成绩效确认表」提成区块 H–K 列
    （合同金额、成本金额、毛利润、实发提成），绩效工资取 G 列。
  - 线上：「汇总」sheet（绩效、提成、奖金、合计）。
"""
from __future__ import annotations

from pathlib import Path

from openpyxl import load_workbook

COMM_FIELDS = ["source_ref", "period", "biz_line", "sales", "contract_amount", "cost_amount",
               "gross_profit", "perf_pay", "comm_actual", "bonus", "total", "tier1_threshold",
               "base_rate", "base_commission", "tier2_threshold", "tier2_add_rate",
               "tier2_commission", "tier3_threshold", "tier3_rate", "final_commission", "rule_mode"]


def clean(v):
    if v is None:
        return ""
    if isinstance(v, float):
        return round(v, 6)
    return str(v).strip()


def num(v):
    if v in (None, ""):
        return ""
    try:
        f = float(v)
        return int(f) if f.is_integer() else round(f, 6)
    except (TypeError, ValueError):
        return ""


def blank_row(source_ref: str, period: str, biz: str, sales: str, mode: str) -> dict:
    r = {k: "" for k in COMM_FIELDS}
    r.update({"source_ref": source_ref, "period": period, "biz_line": biz,
              "sales": sales, "rule_mode": mode})
    return r


def read_person_confirm(path: Path, biz: str, period: str) -> list[dict]:
    """读取户外/AI 当月「员工提成绩效确认表」的提成区块。"""
    wb = load_workbook(path, read_only=True, data_only=True)
    sheet = next((s for s in wb.sheetnames if "员工提成绩效确认" in s), None)
    if not sheet:
        wb.close()
        return []
    ws = wb[sheet]
    out = []
    for r in range(4, min(ws.max_row, 30) + 1):
        vals = list(next(ws.iter_rows(min_row=r, max_row=r, max_col=11, values_only=True)))
        name = clean(vals[0])
        if name == "合计":
            break
        if not name or name in ("销售姓名", "明细", "月份："):
            continue
        item = blank_row(f"{path.name}::{sheet}!A{r}:K{r}", period, biz, name, "确认表实际数")
        item.update({
            "contract_amount": num(vals[7]), "cost_amount": num(vals[8]),
            "gross_profit": num(vals[9]), "perf_pay": num(vals[6]),
            "comm_actual": num(vals[10]),
        })
        out.append(item)
    wb.close()
    return out


def read_online_summary(path: Path, period: str) -> list[dict]:
    """读取线上「汇总」sheet。"""
    wb = load_workbook(path, read_only=True, data_only=True)
    if "汇总" not in wb.sheetnames:
        wb.close()
        return []
    ws = wb["汇总"]
    out = []
    for r in range(3, min(ws.max_row, 20) + 1):
        vals = list(next(ws.iter_rows(min_row=r, max_row=r, max_col=5, values_only=True)))
        name = clean(vals[0])
        if name == "合计":
            break
        if not name or name == "姓名":
            continue
        item = blank_row(f"{path.name}::汇总!A{r}:E{r}", period, "线上", name, "确认表汇总")
        item.update({"perf_pay": num(vals[1]), "comm_actual": num(vals[2]),
                     "bonus": num(vals[3]), "total": num(vals[4])})
        out.append(item)
    wb.close()
    return out


def read_confirmation(base: Path, period: str, files: dict[str, str]) -> list[dict]:
    """按业务线读取一组当月确认表；文件缺失时跳过，返回全部行。"""
    out = []
    for biz in ("户外", "AI"):
        name = files.get(biz)
        if not name or not (base / name).exists():
            continue
        out.extend(read_person_confirm(base / name, biz, period))
    online = files.get("线上")
    if online and (base / online).exists():
        out.extend(read_online_summary(base / online, period))
    return out
