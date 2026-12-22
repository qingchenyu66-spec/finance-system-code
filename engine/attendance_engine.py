"""考勤规则引擎：按 config/rules.json 的临时口径计算扣薪天数与金额。"""
from __future__ import annotations

from datetime import date


def num(v, default=0.0) -> float:
    if v in (None, "", "-"):
        return default
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def parse_date(v):
    if not v:
        return None
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError:
        return None


def annual_leave_entitlement(service_years: float, entry_date: str | None, rules: dict) -> float:
    brackets = rules["attendance"]["annual_leave"]["brackets"]
    days = 0.0
    for b in brackets:
        lo = b["min_years"]
        hi = b["max_years"]
        if service_years >= lo and (hi is None or service_years < hi):
            days = float(b["days"])
            break
    entry = parse_date(entry_date)
    if entry is None or entry.year < 2026:
        return days
    period_end = date(2026, 10, 31)
    months = max(0, period_end.month - entry.month + 1)
    return round(days / 12 * months, 2)


def late_conversion(late_times: float, late_minutes: float, rules: dict) -> dict:
    cfg = rules["attendance"]["late"]
    free = cfg["free_within_minutes"]
    tolerance = cfg["tolerance_count_per_month"]
    if late_times <= tolerance and late_minutes <= free:
        return {"absent_days": 0.0, "hour_deductions": 0, "note": "免处理（次数及时长均在阈值内）"}
    if late_minutes <= 60:
        return {"absent_days": 0.0, "hour_deductions": max(1, int(late_times)),
                "note": "≤1小时，按1小时扣薪"}
    if late_minutes <= 180:
        return {"absent_days": float(cfg["over_one_hour_absent_days"]), "hour_deductions": 0,
                "note": ">1小时，按旷工0.5天"}
    return {"absent_days": float(cfg["over_three_hours_absent_days"]), "hour_deductions": 0,
            "note": ">3小时，按旷工1天"}


def calculate(person: dict, rules: dict, daily_salary: float = 0.0,
              monthly_performance: float = 0.0, weekly_penalty: float | None = None) -> dict:
    """person 使用 staging/att_signed.csv 的字段。"""
    late = late_conversion(num(person.get("late_times")), num(person.get("late_minutes")), rules)
    personal = num(person.get("personal_leave"))
    sick = num(person.get("sick_leave"))
    absent = num(person.get("absent_days"))
    missing = num(person.get("missing_times"))

    att = rules["attendance"]
    personal_limit = att["personal_leave"]["annual_limit_days"]
    personal_excess = max(0.0, personal - personal_limit) if att["personal_leave"]["excess_as_absent"] else 0.0

    # 病假：前 over_days 天按日薪 50% 扣薪；超出部分以北京最低工资 80% 的日额为支付下限
    sick_cfg = att["sick_leave"]
    sick_normal_days = min(sick, sick_cfg["over_days"]) * sick_cfg["daily_pay_rate"]
    sick_excess = max(0.0, sick - sick_cfg["over_days"])
    floor_daily = num(sick_cfg.get("sick_pay_floor_daily"))
    if sick_excess and floor_daily > 0 and daily_salary > 0:
        sick_excess_deduct = sick_excess * max(0.0, daily_salary - floor_daily)
        sick_excess_days = round(sick_excess_deduct / daily_salary, 4)
    else:
        # 参数未配置时回退到手册原比例，保持向后兼容
        sick_excess_deduct = sick_excess * daily_salary * sick_cfg["daily_pay_rate"]
        sick_excess_days = sick_excess * sick_cfg["daily_pay_rate"]
    sick_days = round(sick_normal_days + sick_excess_days, 4)
    missing_absent = 0.0
    if missing > att["missing_punch"]["tolerance_count_per_month"]:
        missing_absent = min(1.0, (missing - att["missing_punch"]["tolerance_count_per_month"]) * 0.5)

    total_absent = absent + personal_excess + late["absent_days"] + missing_absent
    deduction_days = round(total_absent + personal + sick_days, 2)
    hourly = daily_salary / att["salary_basis"]["hours_per_day"] if daily_salary else 0.0
    amount = round((total_absent + personal + sick_normal_days) * daily_salary
                   + sick_excess_deduct + late["hour_deductions"] * hourly, 2)

    out_free = att["out_punch"]["free_times_per_month"]
    out_count = num(person.get("out_punch_times"))
    out_penalty = max(0, out_count - out_free) * att["out_punch"]["excess_penalty"]
    weekly = num(weekly_penalty if weekly_penalty is not None else person.get("weekly_penalty", 0))
    # 2026-11-30 定稿：扣减基数取当月应发绩效，并按该员工绩效最高封顶值封顶
    reduction = round(total_absent * att["absent"]["performance_reduction_rate"] * monthly_performance, 2)
    cap = num(person.get("performance_cap"))
    if cap > 0:
        reduction = min(reduction, cap)

    required = num(person.get("required_days"))
    actual = num(person.get("actual_days"))
    data_missing = required <= 0 or (required > 0 and actual <= 0)
    clean = (not data_missing and deduction_days == 0 and late["hour_deductions"] == 0
             and missing <= att["missing_punch"]["full_attendance_makeup_max"])
    bonus = att["missing_punch"]["full_attendance_bonus"] if clean else 0
    notes = (f"病假超{sick_cfg['over_days']:g}天部分按北京最低工资80%下限"
             f"（{floor_daily:.2f}元/日）计算；非北京城市统一按北京口径") if sick_excess else ""
    # 2026-11-30 定稿：事假超10天不按旷工，仅提示人事核对
    if personal > personal_limit:
        notes = (notes + "；" if notes else "") + "事假超10天，不按旷工，提示人事核对"
    if data_missing:
        notes = (notes + "；" if notes else "") + "出勤数据缺失，需人工核对，不参与全勤判定"

    return {
        "name": person.get("name", ""),
        "required_days": num(person.get("required_days")),
        "actual_days": num(person.get("actual_days")),
        "late_times": num(person.get("late_times")),
        "late_minutes": num(person.get("late_minutes")),
        "late_note": late["note"],
        "personal_leave": personal,
        "sick_leave": sick,
        "sick_pay_floor_daily": floor_daily,
        "sick_excess_days": round(sick_excess, 2),
        "sick_excess_deduction": round(sick_excess_deduct, 2),
        "absent_days": round(total_absent, 2),
        "missing_times": missing,
        "deduction_days": deduction_days,
        "hour_deductions": late["hour_deductions"],
        "deduction_amount": round(amount + out_penalty + weekly, 2),
        "performance_reduction": reduction,
        "performance_cap": cap,
        "full_attendance_bonus": bonus,
        "annual_leave_entitlement": annual_leave_entitlement(
            num(person.get("service_years")), person.get("entry_date"), rules),
        "is_full_attendance": clean,
        "notes": notes,
    }
