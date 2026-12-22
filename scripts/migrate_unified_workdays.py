#!/usr/bin/env python3
"""本地迁移：把考勤 CSV 的 attendance_days 拆成统一应出勤 + 个人排班参考值。

背景：原 attendance_days 混用了两种口径——签字版是全公司统一的法定工作日，
钉钉 API 是按人排班的应出勤天数。按新口径：
  - attendance_days      = 全公司统一的当月法定工作日（从 config/dingtalk.json 取）
  - person_required_days = 原来的按人排班值（仅参考，不参与算薪）
  - actual_days          = 实际到岗打卡天数（保持不变）

不联网，只用本地已有 CSV。可重复执行（幂等：若已存在 person_required_days 则跳过重写列）。
"""
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGING = ROOT / "data" / "staging"
CONFIG = ROOT / "config" / "dingtalk.json"

OLD_HEADER = ["source_ref", "name", "dept", "emp_no", "dingtalk_userid", "attendance_days",
              "actual_days", "late_times", "late_minutes", "severe_late_times", "early_leave_times",
              "missing_morning", "missing_evening", "absent_days", "personal_leave",
              "sick_leave", "annual_leave", "overtime_workday", "overtime_weekend",
              "overtime_holiday"]
NEW_HEADER = ["source_ref", "name", "dept", "emp_no", "dingtalk_userid", "attendance_days",
              "person_required_days", "actual_days", "late_times", "late_minutes", "severe_late_times",
              "early_leave_times", "missing_morning", "missing_evening", "absent_days", "personal_leave",
              "sick_leave", "annual_leave", "overtime_workday", "overtime_weekend",
              "overtime_holiday"]


def unified_for(period: str, months: dict):
    return months.get(period)


def period_from_name(path: Path) -> str | None:
    m = re.search(r"(\d{4}-\d{2})", path.name)
    return m.group(1) if m else None


def period_from_source_ref(ref: str) -> str | None:
    m = re.search(r"(\d{4}-\d{2})", ref or "")
    return m.group(1) if m else None


def migrate(path: Path, default_period: str | None, months: dict, api_mode: bool) -> dict:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        return {"path": path.name, "rows": 0, "skipped": "空文件"}

    already = "person_required_days" in (rows[0].keys() if rows else [])
    changed = 0
    missing_period = 0
    for r in rows:
        # 期间：历史月表用文件名；10月正式/待确认表用 api.period 兜底
        period = period_from_name(path) or period_from_source_ref(r.get("source_ref", "")) or default_period
        unified = unified_for(period, months) if period else None
        if unified is None:
            missing_period += 1
            unified = r.get("attendance_days", "")  # 兜底保留原值，不猜测
        if not already:
            r["person_required_days"] = r.get("attendance_days", "")
        r["attendance_days"] = unified
        changed += 1

    # 统一写成新表头
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=NEW_HEADER)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in NEW_HEADER})
    return {"path": path.name, "rows": changed, "already": already, "missing_period": missing_period}


def main() -> int:
    cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    months = cfg["required_workdays"]["months"]
    default_period = cfg["modes"]["api"].get("period")

    targets: list[tuple[Path, str | None, bool]] = []
    for p in sorted(STAGING.glob("dingtalk_api_2026-*.csv")):
        targets.append((p, None, True))            # 历史月表：期间取文件名
    for name in ("att_dingtalk.csv", "att_dingtalk_api.csv"):
        p = STAGING / name
        if p.exists():
            targets.append((p, default_period, False))  # 10月正式/待确认：期间取配置兜底

    results = [migrate(p, dp, months, api) for p, dp, api in targets]
    for r in results:
        print(json.dumps(r, ensure_ascii=False))
    print(f"\n已迁移 {len(results)} 个文件。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
