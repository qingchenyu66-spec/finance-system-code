"""工资引擎：按工资表现有口径复算应发、申报工资与实发。"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP


def D(v) -> Decimal:
    if v in (None, ""):
        return Decimal("0")
    return Decimal(str(v))


def money(v) -> float:
    return float(D(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def daily_wage(monthly_wage, rules: dict) -> float:
    basis = rules["attendance"]["salary_basis"]
    return money(D(monthly_wage) / D(basis["paid_days_per_month"]))


def expected_gross(row: dict) -> float:
    """应发合计 = 当月工资 + 全勤奖 - 缺勤扣款 - 病假扣款 - 迟到小时扣款 + 出差补助。"""
    value = (D(row.get("monthly_wage")) + D(row.get("full_attendance_bonus"))
             - D(row.get("absent_deduction")) - D(row.get("sick_deduction"))
             - D(row.get("late_hour_deduction")) + D(row.get("travel_allowance")))
    return money(value)


def declared_wage(row: dict, gross: float | None = None) -> float:
    """申报工资 = 应发合计 + 财务算绩效 + 提成 + 业绩奖金 - 其他扣款。"""
    g = D(gross if gross is not None else row.get("gross_pay"))
    value = g + D(row.get("finance_performance")) + D(row.get("commission")) + D(row.get("performance_bonus")) - D(row.get("other_deduction"))
    return money(value)


def net_pay(row: dict, declared: float | None = None) -> float:
    """实发 = 申报工资 - 社保 - 公积金 - 个税。"""
    d = D(declared if declared is not None else row.get("declared_wage"))
    value = d - D(row.get("social_insurance")) - D(row.get("housing_fund")) - D(row.get("individual_tax"))
    return money(value)


def recalculate(row: dict, rules: dict) -> dict:
    gross = expected_gross(row)
    declared = declared_wage(row, gross)
    net = net_pay(row, declared)
    return {
        "name": row.get("name", ""),
        "company": row.get("company", ""),
        "monthly_wage": money(D(row.get("monthly_wage"))),
        "daily_wage": daily_wage(row.get("monthly_wage"), rules),
        "expected_gross": gross,
        "legacy_gross": money(D(row.get("gross_pay"))),
        "gross_diff": money(D(gross) - D(row.get("gross_pay"))),
        "declared_wage": declared,
        "legacy_declared": money(D(row.get("declared_wage"))),
        "declared_diff": money(D(declared) - D(row.get("declared_wage"))),
        "net_pay": net,
        "legacy_net": money(D(row.get("net_pay"))),
        "net_diff": money(D(net) - D(row.get("net_pay"))),
    }
