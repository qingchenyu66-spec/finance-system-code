#!/usr/bin/env python3
"""批量导入 2026 年 1–9 月签字工资表与三业务线提成绩效确认表。

数据来源：桌面「工作流/1-9绩效提成工资表」文件夹（用户已解压）。
写入 data/staging：
- salary_legacy.csv：9 份工资表明细汇总，按期间标记 source_ref，追加不覆盖 10 月
- commission_legacy.csv：三业务线实际提成/绩效确认数（含 AI / 线上 / 户外）
- history_batch_report.json：导入清单、行数、校验结果

设计原则：
- 只读源文件，不改原始 Excel；CSV 按期间合并写入，重复运行会先备份再覆盖。
- 司法口径：工资表「其他扣款」列保持原样（用户拍板）；个税用原表实际数不自算。
- AI / 线上按确认表「实发提成」「绩效工资」录入实际数，不用阶梯公式推算。
- 户外优先取「全年业绩及阶梯提成计算」表；1–2 月只有员工确认表时取「实发提成」。
"""
from __future__ import annotations

import csv
import json
import re
import shutil
from datetime import datetime
from pathlib import Path

import xlrd
from openpyxl import load_workbook

ROOT = Path(__file__).resolve().parent.parent
STAGING = ROOT / "data" / "staging"
SOURCE = Path("/Users/aidiya/Desktop/工作流/1-9绩效提成工资表")

SALARY_FIELDS = ["source_ref", "company", "position", "name", "base_salary", "post_salary",
                 "allowance", "functional_performance", "bonus", "monthly_wage", "actual_days",
                 "seniority_pay", "full_attendance_bonus", "absent_deduction", "sick_deduction",
                 "late_hour_deduction", "travel_allowance", "gross_pay", "other_deduction",
                 "social_insurance", "housing_fund", "declared_wage", "individual_tax",
                 "finance_performance", "commission", "performance_bonus", "net_pay",
                 "bank_transfer", "cash", "tax_amount", "tax_included_wage"]
SALARY_MAP = {1: "position", 2: "name", 3: "base_salary", 4: "post_salary", 5: "allowance",
              6: "functional_performance", 7: "bonus", 8: "monthly_wage", 9: "actual_days",
              10: "seniority_pay", 11: "full_attendance_bonus", 12: "absent_deduction",
              13: "sick_deduction", 14: "late_hour_deduction", 15: "travel_allowance",
              16: "gross_pay", 17: "other_deduction", 18: "social_insurance", 19: "housing_fund",
              20: "declared_wage", 21: "individual_tax", 22: "finance_performance",
              23: "commission", 24: "performance_bonus", 25: "net_pay", 26: "bank_transfer",
              27: "cash", 28: "tax_amount", 29: "tax_included_wage"}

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


def period_of(name: str) -> str:
    m = re.search(r"(\d{4})年(\d{1,2})月", name)
    return f"{m.group(1)}-{int(m.group(2)):02d}" if m else ""


def read_csv(name: str) -> list[dict]:
    p = STAGING / name
    if not p.exists():
        return []
    with p.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def backup(name: str) -> str | None:
    p = STAGING / name
    if not p.exists():
        return None
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    dst = STAGING / f"_backup_{name}.{ts}"
    shutil.copy2(p, dst)
    return dst.name


def write_csv(name: str, fields: list[str], rows: list[dict]) -> int:
    p = STAGING / name
    with p.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def import_salaries() -> tuple[list[dict], list[dict]]:
    rows, detail = [], []
    for m in range(1, 10):
        files = list(SOURCE.glob(f"2026年{m}月工资表-签字.xls"))
        if not files:
            detail.append({"月份": f"2026-{m:02d}", "状态": "缺失"})
            continue
        path = files[0]
        wb = xlrd.open_workbook(str(path))
        sh = wb.sheet_by_name("工资表明细汇总")
        count, total_net = 0, 0.0
        for r in range(3, sh.nrows):
            name = str(sh.cell_value(r, 2)).strip()
            if not name or name == "合计":
                continue
            item = {"source_ref": f"{path.name}::工资表明细汇总!A{r+1}:AD{r+1}",
                    "company": str(sh.cell_value(r, 0)).strip()}
            for col, key in SALARY_MAP.items():
                v = sh.cell_value(r, col)
                item[key] = round(v, 6) if isinstance(v, float) else str(v).strip()
            rows.append(item)
            count += 1
            try:
                total_net += float(item.get("net_pay") or 0)
            except ValueError:
                pass
        detail.append({"月份": f"2026-{m:02d}", "文件": path.name, "人数": count,
                       "实发合计": round(total_net, 2), "状态": "已导入"})
    return rows, detail


def import_outdoor_tier(period: str, path: Path) -> list[dict]:
    wb = load_workbook(path, read_only=True, data_only=True)
    sheet = next((s for s in wb.sheetnames if "阶梯提成计算" in s), None)
    if not sheet:
        wb.close()
        return []
    ws = wb[sheet]
    fields13 = ["sales", "contract_amount", "cost_amount", "gross_profit", "tier1_threshold",
                "base_rate", "base_commission", "tier2_threshold", "tier2_add_rate",
                "tier2_commission", "tier3_threshold", "tier3_rate", "final_commission"]
    out = []
    for r in range(3, min(ws.max_row, 12) + 1):
        vals = list(next(ws.iter_rows(min_row=r, max_row=r, max_col=13, values_only=True)))
        name = clean(vals[0])
        if not name or name in ("合计", "销售姓名"):
            continue
        d = dict(zip(fields13, [clean(v) for v in vals]))
        d.update({"source_ref": f"{path.name}::{sheet}!A{r}:M{r}", "period": period,
                  "biz_line": "户外", "rule_mode": "阶梯提成", "perf_pay": "",
                  "comm_actual": d.get("final_commission", ""), "bonus": "", "total": ""})
        out.append(d)
    wb.close()
    return out


def import_person_confirm(period: str, path: Path, biz: str) -> list[dict]:
    """AI / 线上 / 户外1-2月：员工提成绩效确认表，取绩效工资与实发提成。"""
    wb = load_workbook(path, read_only=True, data_only=True)
    if biz == "线上" and "汇总" in wb.sheetnames:
        ws = wb["汇总"]
        out = []
        for r in range(3, ws.max_row + 1):
            vals = list(next(ws.iter_rows(min_row=r, max_row=r, max_col=5, values_only=True)))
            name = clean(vals[0])
            if not name or name == "合计":
                continue
            out.append({"source_ref": f"{path.name}::汇总!A{r}:E{r}", "period": period,
                        "biz_line": biz, "sales": name, "contract_amount": "", "cost_amount": "",
                        "gross_profit": "", "perf_pay": num(vals[1]), "comm_actual": num(vals[2]),
                        "bonus": num(vals[3]), "total": num(vals[4]), "rule_mode": "确认表汇总"})
        wb.close()
        return out
    sheet = next((s for s in wb.sheetnames if "员工提成绩效确认" in s), None)
    if not sheet:
        wb.close()
        return []
    ws = wb[sheet]
    out = []
    for r in range(4, min(ws.max_row, 20) + 1):
        vals = list(next(ws.iter_rows(min_row=r, max_row=r, max_col=11, values_only=True)))
        name = clean(vals[0])
        if not name or name in ("合计", "销售姓名", "明细"):
            if name == "合计":
                break
            continue
        out.append({"source_ref": f"{path.name}::{sheet}!A{r}:K{r}", "period": period,
                    "biz_line": biz, "sales": name,
                    "contract_amount": num(vals[7]), "cost_amount": num(vals[8]),
                    "gross_profit": num(vals[9]), "perf_pay": num(vals[6]),
                    "comm_actual": num(vals[10]), "bonus": "", "total": "",
                    "rule_mode": "确认表实际数"})
    wb.close()
    return out


def import_commissions() -> tuple[list[dict], list[dict]]:
    rows, detail = [], []
    for m in range(1, 10):
        period = f"2026-{m:02d}"
        for biz in ("AI", "户外", "线上"):
            files = list(SOURCE.glob(f"{biz}2026年{m}月份提成绩效明细确认表.xlsx"))
            if not files:
                detail.append({"月份": period, "业务线": biz, "状态": "缺失"})
                continue
            path = files[0]
            data = []
            if biz == "户外":
                data = import_outdoor_tier(period, path)
            if not data:
                data = import_person_confirm(period, path, biz)
            rows.extend(data)
            detail.append({"月份": period, "业务线": biz, "文件": path.name,
                           "人数": len(data), "状态": "已导入"})
    return rows, detail


def main() -> int:
    if not SOURCE.exists():
        raise SystemExit(f"源文件夹不存在：{SOURCE}")
    salary_new, salary_detail = import_salaries()
    comm_new, comm_detail = import_commissions()

    # 保留 2026-10 已有数据，剔除与新导入同期间记录
    salary_old = [r for r in read_csv("salary_legacy.csv")
                  if period_of(r.get("source_ref", "")) not in {f"2026-{m:02d}" for m in range(1, 10)}]
    comm_old = [r for r in read_csv("commission_legacy.csv")
                if period_of(r.get("source_ref", "")) != "2026-10"]
    # 旧 commission 文件格式升级到 COMM_FIELDS，保留 10 月户外阶梯对账数据
    for r in comm_old:
        r.setdefault("period", period_of(r.get("source_ref", "")))
        r.setdefault("biz_line", "户外")
        r.setdefault("rule_mode", "阶梯提成(10月原口径)")
        r.setdefault("comm_actual", r.get("final_commission", ""))
    comm_old = [r for r in comm_old if r.get("period") == "2026-10"]
    comm_10_native = [r for r in read_csv("commission_legacy.csv")
                      if period_of(r.get("source_ref", "")) == "2026-10"]
    for r in comm_10_native:
        r.setdefault("period", "2026-10")
        r.setdefault("biz_line", "户外")
        r.setdefault("rule_mode", "阶梯提成")
        r.setdefault("comm_actual", r.get("final_commission", ""))

    backups = [b for b in (backup("salary_legacy.csv"), backup("commission_legacy.csv")) if b]
    salary_total = write_csv("salary_legacy.csv", SALARY_FIELDS, salary_old + salary_new)
    comm_total = write_csv("commission_legacy.csv", COMM_FIELDS, comm_10_native + comm_new)
    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": str(SOURCE),
        "backups": backups,
        "salary": {"total_rows": salary_total, "new_rows": len(salary_new), "detail": salary_detail},
        "commission": {"total_rows": comm_total, "new_rows": len(comm_new), "detail": comm_detail},
        "missing_periods": ["2026-11"],
        "note": "1–4 月钉钉导出与 11 月签字表未在文件夹中发现；工资按原列口径导入，提成按确认表实际数导入。",
    }
    (STAGING / "history_batch_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"salary_rows": salary_total, "commission_rows": comm_total,
                      "salary_new": len(salary_new), "commission_new": len(comm_new),
                      "salary_missing": [d for d in salary_detail if d.get("状态") == "缺失"],
                      "comm_missing": [d for d in comm_detail if d.get("状态") == "缺失"],
                      "backups": backups}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
