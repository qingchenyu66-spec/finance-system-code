#!/usr/bin/env python3
"""只读解析桌面「工作流」文件夹，输出规范化 CSV 暂存数据。不修改任何源文件。"""
from __future__ import annotations

import csv
import json
import os
import sys
from datetime import datetime
from pathlib import Path

import openpyxl

from commission_source import COMM_FIELDS, read_confirmation

DEFAULT_SOURCE = os.path.expanduser("~/Desktop/工作流")
DEFAULT_OUT = Path(__file__).resolve().parents[1] / "data" / "staging"


def clean(v):
    if v is None:
        return ""
    if isinstance(v, datetime):
        return v.strftime("%Y-%m-%d")
    if isinstance(v, float):
        return round(v, 6)
    return str(v).strip()


def write_csv(path: Path, fields: list[str], rows: list[dict]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    return len(rows)


def load(path: Path, data_only=True):
    return openpyxl.load_workbook(path, read_only=True, data_only=data_only)


def pick(row, idx):
    return {key: clean(row[col - 1] if col - 1 < len(row) else None) for key, col in idx.items()}


def import_contract(base: Path, out: Path) -> int:
    wb = load(base / "1、合同登记-2026年OK.xlsx")
    ws = wb["合同项目明细表"]
    idx = {
        "project_status": 1, "accounting_type": 5, "completed_month": 3, "exec_month": 9,
        "contract_year": 6, "received_month": 10,
        "company": 11, "project_name": 12, "contract_type": 13, "is_new_client": 14,
        "region": 15, "sales": 16, "media": 17, "payee": 18, "total_amount": 19,
        "receivable": 20, "receivable_due": 21, "received": 22, "received_month": 23,
        "unpaid": 24, "cost_vendor": 25, "cost_total": 26, "cost_paid": 27,
        "cost_due": 29, "unpaid_pay": 32, "gross_profit": 33,
        "overdue_recv": 34, "overdue_pay": 35,
    }
    # 2026-12-02 核查补列：
    #   unpaid(第24列)=未回款，原已导入但此前被误判为"几乎全空"；
    #   unpaid_pay(第32列)=未付款金额，此前完全漏导（cost_due 第29列是"应付款日期"，不是金额）；
    #   两者是财务应收/应付的权威取数，不再用 应收额-已收、成本额-已付 自行推算。
    fields = ["source_ref"] + list(idx)
    rows = []
    for r, row in enumerate(ws.iter_rows(min_row=3, values_only=True), 3):
        if len(row) < 12 or not row[11]:
            continue
        item = {"source_ref": f"1、合同登记-2026年OK.xlsx::合同项目明细表!A{r}:AI{r}"}
        item.update(pick(row, idx))
        rows.append(item)
    wb.close()
    return write_csv(out / "contract.csv", fields, rows)


def import_ledger(base: Path, out: Path) -> int:
    wb = load(base / "2、2026年全年日记账.xlsx")
    ws = wb["明细账"]
    fields = ["source_ref", "bank", "period", "counterparty", "summary", "subject", "form",
              "company", "dept_category", "year", "income", "expense", "note"]
    rows = []
    for r, row in enumerate(ws.iter_rows(min_row=2, max_col=13, values_only=True), 2):
        vals = [clean(v) for v in row]
        if not any(vals):
            continue
        item = dict(zip(fields[1:], vals))
        item["source_ref"] = f"2、2026年全年日记账.xlsx::明细账!A{r}:M{r}"
        rows.append(item)
    wb.close()
    return write_csv(out / "ledger.csv", fields, rows)


def import_attendance(base: Path, out: Path) -> dict:
    wb = load(base / "3、10月份考勤汇总签字版.xlsx")
    raw = wb["钉钉-月度汇总"]
    raw_idx = {"name": 1, "dept": 3, "emp_no": 4, "dingtalk_userid": 6, "attendance_days": 7,
               "late_times": 10, "late_minutes": 11, "severe_late_times": 12,
               "early_leave_times": 15, "missing_morning": 17, "missing_evening": 18,
               "absent_days": 19, "personal_leave": 22, "sick_leave": 23, "annual_leave": 24,
               "overtime_workday": 29, "overtime_weekend": 30, "overtime_holiday": 31}
    raw_rows = []
    for r, row in enumerate(raw.iter_rows(min_row=5, max_col=31, values_only=True), 5):
        if not row[0]:
            continue
        item = {"source_ref": f"3、10月份考勤汇总签字版.xlsx::钉钉-月度汇总!A{r}:BJ{r}"}
        item.update(pick(row, raw_idx))
        raw_rows.append(item)

    signed = wb["考勤表汇总"]
    signed_idx = {"name": 1, "archive_no": 2, "dept": 3, "entry_date": 4, "required_days": 5,
                  "actual_days": 6, "service_years": 7, "is_full": 8, "new_join_deduct": 10,
                  "late_times": 11, "sick_leave": 12, "personal_leave": 13, "absent_days": 14,
                  "missing_times": 15, "annual_leave": 16, "marriage_bereavement": 18, "maternity": 19}
    signed_rows = []
    for r, row in enumerate(signed.iter_rows(min_row=4, max_col=19, values_only=True), 4):
        if not row[0]:
            continue
        item = {"source_ref": f"3、10月份考勤汇总签字版.xlsx::考勤表汇总!A{r}:S{r}"}
        item.update(pick(row, signed_idx))
        signed_rows.append(item)
    wb.close()
    return {
        "att_dingtalk.csv": write_csv(out / "att_dingtalk.csv", ["source_ref"] + list(raw_idx), raw_rows),
        "att_signed.csv": write_csv(out / "att_signed.csv", ["source_ref"] + list(signed_idx), signed_rows),
    }


def import_exec(base: Path, out: Path) -> int:
    wb = load(base / "4、2026年10月执行项目-精简版-王春宇.xlsx")
    total = 0
    for sheet, line in [("户外项目", "outdoor"), ("AI项目", "ai"), ("线上项目", "online")]:
        if sheet not in wb.sheetnames:
            continue
        ws = wb[sheet]
        rows_iter = ws.iter_rows(min_row=1, max_col=10, values_only=True)
        headers = [clean(v) or f"col{i}" for i, v in enumerate(next(rows_iter), 1)]
        fields = ["source_ref", "biz_line"] + headers
        rows = []
        for r, row in enumerate(rows_iter, 2):
            if not any(v is not None for v in row):
                continue
            item = {"source_ref": f"4、2026年10月执行项目-精简版-王春宇.xlsx::{sheet}!A{r}:J{r}", "biz_line": line}
            for i, v in enumerate(row):
                item[headers[i]] = clean(v)
            rows.append(item)
        total += write_csv(out / f"exec_{line}.csv", fields, rows)
    wb.close()
    return total


OCT_COMMISSION_FILES = {
    "户外": "5、户外2026年10月份提成绩效明细确认表.xlsx",
    "AI": "5、AI2026年10月份提成绩效明细确认表 (1).xlsx",
    "线上": "5、线上2026年10月份提成绩效明细确认表 (3).xlsx",
}


def import_commission_legacy(base: Path, out: Path) -> int:
    """导入 2026-10 提成确认表实际数，并保留其它月份已导入数据。

    2026-12-04 修正：不再读取「2026年全年业绩及阶梯提成计算」全年累计数；
    统一走 commission_source.read_confirmation 的当月确认表口径，避免重跑全量导入回退。
    """
    target = out / "commission_legacy.csv"
    existing = []
    if target.exists():
        with target.open(encoding="utf-8-sig", newline="") as f:
            existing = list(csv.DictReader(f))
    incoming = read_confirmation(base, "2026-10", OCT_COMMISSION_FILES)
    if not incoming:
        print("警告：未读到 2026-10 提成确认表，保留现有 10 月数据不变")
        incoming = [r for r in existing if r.get("period") == "2026-10"
                    or "2026年10月" in r.get("source_ref", "")]
    kept = [r for r in existing if r.get("period") != "2026-10"
            and "2026年10月" not in r.get("source_ref", "")]
    final = kept + incoming
    return write_csv(target, COMM_FIELDS, final)


def import_salary(base: Path, out: Path) -> int:
    """读取老式 xls 工资表；只取工资字段，不导入身份证号/银行卡号等敏感信息。"""
    try:
        import xlrd
    except ImportError:
        print("警告：未安装 xlrd，跳过工资表导入")
        return 0
    wb = xlrd.open_workbook(str(base / "7、2026年10月工资表-签字.xls"))
    sh = wb.sheet_by_name("工资表明细汇总")
    mapping = {1: "position", 2: "name", 3: "base_salary", 4: "post_salary", 5: "allowance",
               6: "functional_performance", 7: "bonus", 8: "monthly_wage", 9: "actual_days",
               10: "seniority_pay", 11: "full_attendance_bonus", 12: "absent_deduction",
               13: "sick_deduction", 14: "late_hour_deduction", 15: "travel_allowance",
               16: "gross_pay", 17: "other_deduction", 18: "social_insurance", 19: "housing_fund",
               20: "declared_wage", 21: "individual_tax", 22: "finance_performance", 23: "commission",
               24: "performance_bonus", 25: "net_pay", 26: "bank_transfer", 27: "cash",
               28: "tax_amount", 29: "tax_included_wage"}
    fields = ["source_ref", "company", "position", "name", "base_salary", "post_salary",
              "allowance", "functional_performance", "bonus", "monthly_wage", "actual_days",
              "seniority_pay", "full_attendance_bonus", "absent_deduction", "sick_deduction",
              "late_hour_deduction", "travel_allowance", "gross_pay", "other_deduction",
              "social_insurance", "housing_fund", "declared_wage", "individual_tax",
              "finance_performance", "commission", "performance_bonus", "net_pay",
              "bank_transfer", "cash", "tax_amount", "tax_included_wage"]
    rows = []
    for r in range(3, sh.nrows):
        name = str(sh.cell_value(r, 2)).strip()
        if not name or name == "合计":
            continue
        item = {"source_ref": f"7、2026年10月工资表-签字.xls::工资表明细汇总!A{r+1}:AD{r+1}",
                "company": str(sh.cell_value(r, 0)).strip()}
        for col, key in mapping.items():
            v = sh.cell_value(r, col)
            item[key] = round(v, 6) if isinstance(v, float) else str(v).strip()
        rows.append(item)
    return write_csv(out / "salary_legacy.csv", fields, rows)


def main() -> int:
    base = Path(sys.argv[1]).expanduser() if len(sys.argv) > 1 else Path(DEFAULT_SOURCE)
    out = Path(sys.argv[2]).expanduser() if len(sys.argv) > 2 else DEFAULT_OUT
    out.mkdir(parents=True, exist_ok=True)
    report = {"source": str(base), "out": str(out),
              "generated_at": datetime.now().isoformat(timespec="seconds"), "counts": {}}
    report["counts"]["contract.csv"] = import_contract(base, out)
    report["counts"]["ledger.csv"] = import_ledger(base, out)
    report["counts"].update(import_attendance(base, out))
    report["counts"]["exec_total"] = import_exec(base, out)
    report["counts"]["commission_legacy.csv"] = import_commission_legacy(base, out)
    report["counts"]["salary_legacy.csv"] = import_salary(base, out)
    (out / "import_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
