#!/usr/bin/env python3
"""批量抓取钉钉历史月份考勤，生成每月独立 CSV + 财务核对清单。

- 凭证从环境变量 DINGTALK_APP_KEY / DINGTALK_APP_SECRET 读取，不落盘。
- 1-4 月钉钉接口返回 850015「不支持查询更早数据」，脚本会记录为 unavailable，不伪造数据。
- 5-11 月逐月抓取，接口偶发超时(errcode=15)自动重试。
- 输出：data/staging/dingtalk_api_YYYY-MM.csv、dingtalk_history_report.json、
        outputs/钉钉考勤历史月份财务核对清单.xlsx

用法：python3 scripts/sync_dingtalk_history.py [起始月 结束月]，默认 1 11
"""
from __future__ import annotations

import csv
import json
import sys
import time
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import sync_dingtalk as dt  # noqa: E402

from openpyxl import Workbook  # noqa: E402
from openpyxl.styles import Alignment, Font, PatternFill  # noqa: E402
from openpyxl.utils import get_column_letter  # noqa: E402

STAGING = ROOT / "data" / "staging"
OUTPUTS = ROOT.parent / "outputs"
REPORT = STAGING / "dingtalk_history_report.json"
CHECK_XLSX = OUTPUTS / "钉钉考勤历史月份财务核对清单.xlsx"

NUMERIC_FIELDS = ["attendance_days", "person_required_days", "actual_days", "late_times", "late_minutes", "severe_late_times",
                  "early_leave_times", "missing_morning", "missing_evening", "absent_days",
                  "personal_leave", "sick_leave", "annual_leave", "bereavement_leave", "overtime_workday",
                  "overtime_weekend", "overtime_holiday"]
CN = {
    "name": "姓名", "dept": "部门", "emp_no": "工号", "attendance_days": "应出勤天数",
    "person_required_days": "个人排班应出勤(参考)", "actual_days": "实际出勤天数",
    "late_times": "迟到次数", "late_minutes": "迟到分钟", "severe_late_times": "严重迟到次数",
    "early_leave_times": "早退次数", "missing_morning": "上午缺卡", "missing_evening": "下午缺卡",
    "absent_days": "旷工天数", "personal_leave": "事假", "sick_leave": "病假",
    "annual_leave": "年假", "bereavement_leave": "丧假(换休)", "overtime_workday": "工作日加班", "overtime_weekend": "休息日加班",
    "overtime_holiday": "法定节假日加班",
}
HEAD_FIELDS = ["name", "dept", "emp_no"] + NUMERIC_FIELDS


def fetch_month(cfg: dict, period: str, retries: int = 6) -> dict:
    """抓取单月；接口超时自动重试，历史不可查则明确抛错。"""
    last = ""
    for attempt in range(1, retries + 1):
        try:
            # 原始抓取使用完整名单（含离职人员 + 钉钉动态新员工，按入职月过滤），
            # 显示层再按最后在职月份过滤/标红
            return dt.sync_api(cfg, period, dt.read_full_rows(period))
        except RuntimeError as exc:
            last = str(exc)
            if "不支持查询更早数据" in last or "850015" in last:
                raise RuntimeError("钉钉不支持查询该历史月份（850015）") from exc
            if "远程服务调用超时" in last or "errcode=15" in last:
                if attempt < retries:
                    time.sleep(2 * attempt)
                    continue
            raise
    raise RuntimeError(f"重试 {retries} 次仍失败：{last[:200]}")


def row_flags(row: dict) -> list[str]:
    flags: list[str] = []
    if not dt.text(row.get("name")) or not dt.text(row.get("dingtalk_userid")):
        flags.append("缺少姓名或userId")
    for field in NUMERIC_FIELDS:
        v = dt.to_float(row.get(field))
        if v is None:
            continue
        if v < 0:
            flags.append(f"{CN.get(field, field)}为负数")
        if field == "attendance_days" and v > 31:
            flags.append("应出勤天数超过31")
        if field.endswith("_leave") and v > 31:
            flags.append(f"{CN.get(field, field)}超过31天")
    if dt.to_float(row.get("late_minutes")) and not dt.to_float(row.get("late_times")):
        flags.append("有迟到分钟但无迟到次数")
    return flags


def build_check_xlsx(months: dict) -> Path:
    wb = Workbook()
    wb.remove(wb.active)
    head_fill = PatternFill("solid", fgColor="DDEBF7")
    warn_fill = PatternFill("solid", fgColor="FFE5B4")
    head_font = Font(bold=True)
    headers = [CN[f] for f in HEAD_FIELDS] + ["异常标记", "财务核对结论", "核对人", "核对日期"]
    for period, payload in months.items():
        if payload.get("status") != "ok":
            continue
        csv_path = STAGING / f"dingtalk_api_{period}.csv"
        if not csv_path.exists():
            continue
        with csv_path.open(encoding="utf-8-sig", newline="") as fh:
            data_rows = list(csv.DictReader(fh))
        if not data_rows:
            continue
        ws = wb.create_sheet(period)
        for idx, name in enumerate(headers, 1):
            c = ws.cell(1, idx, name)
            c.font = head_font
            c.fill = head_fill
            c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
            ws.column_dimensions[get_column_letter(idx)].width = max(11, min(20, len(name) * 2 + 4))
        for ridx, row in enumerate(data_rows, 2):
            flags = row_flags(row)
            for cidx, field in enumerate(HEAD_FIELDS, 1):
                ws.cell(ridx, cidx, row.get(field, ""))
            fc = ws.cell(ridx, len(HEAD_FIELDS) + 1, "；".join(flags) if flags else "正常")
            if flags:
                fc.fill = warn_fill
        ws.freeze_panes = "A2"
    OUTPUTS.mkdir(parents=True, exist_ok=True)
    wb.save(CHECK_XLSX)
    return CHECK_XLSX


def main() -> int:
    cfg = dt.load_config()
    start = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    end = int(sys.argv[2]) if len(sys.argv) > 2 else 11
    if REPORT.exists():
        report = json.loads(REPORT.read_text(encoding="utf-8"))
    else:
        report = {
            "year": 2026,
            "note": ("钉钉列值接口仅保留近期数据；1-4 月返回 850015 不支持查询更早数据，"
                     "须从钉钉管理后台导出历史考勤表后由财务确认。"),
            "months": {},
        }
    report["generated_at"] = datetime.now().isoformat(timespec="seconds")
    report["range"] = [start, end]
    for month in range(start, end + 1):
        period = f"2026-{month:02d}"
        try:
            result = fetch_month(cfg, period)
            rows = result["rows"]
            out_csv = STAGING / f"dingtalk_api_{period}.csv"
            dt.write_csv(rows, out_csv)
            flags = {r.get("name"): row_flags(r) for r in rows}
            abnormal = {k: v for k, v in flags.items() if v}
            report["months"][period] = {
                "status": "ok", "rows": len(rows), "file": out_csv.name,
                "query_window": result["meta"]["query_window"],
                "api_errors": result["meta"]["api_errors"],
                "leave_warnings": result["meta"]["leave_warnings"],
                "abnormal_rows": abnormal,
                "diff_count_vs_oct_signed": result["meta"]["diff_count"],
                "diff_note": "差异基准为10月签字版，仅10月有意义；其他月份不得据此判定",
            }
            print(f"{period}: 抓取 {len(rows)} 人，异常 {len(abnormal)} 人，"
                  f"请假提示 {len(result['meta']['leave_warnings'])}")
        except Exception as exc:
            report["months"][period] = {"status": "unavailable", "reason": str(exc)[:300]}
            print(f"{period}: 不可用 - {str(exc)[:120]}")

    REPORT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    path = build_check_xlsx(report["months"])
    print(f"汇总报告: {REPORT.relative_to(ROOT)}")
    print(f"财务核对清单: {path.relative_to(ROOT.parent)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
