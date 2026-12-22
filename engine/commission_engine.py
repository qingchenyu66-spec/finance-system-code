"""提成与绩效规则引擎：旧表 2% 为加计点，6%+2%=8%，与新政策等价。"""
from __future__ import annotations

from decimal import Decimal, ROUND_HALF_UP


def D(v) -> Decimal:
    if v in (None, ""):
        return Decimal("0")
    return Decimal(str(v))


def money(v) -> float:
    return float(D(v).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def outdoor_commission(gross_profit, rules: dict) -> dict:
    cfg = rules["commission"]["outdoor"]
    gp = D(gross_profit)
    base = gp * D(cfg["base_rate"])
    t2 = max(Decimal("0"), gp - D(cfg["tier2_threshold"])) * D(cfg["tier2_add_rate"])
    t3 = max(Decimal("0"), gp - D(cfg["tier3_threshold"])) * D(cfg["tier3_rate"])
    total = base + t2 + t3
    return {
        "gross_profit": money(gp),
        "base_commission": money(base),
        "tier2_additional": money(t2),
        "tier3_additional": money(t3),
        "total_commission": money(total),
        "effective_rate_on_tier2": float(D(cfg["base_rate"]) + D(cfg["tier2_add_rate"])),
        "note": "基础6%全额计提；100-200万部分加计2%（合计8%）；200万以上部分再加10%",
    }


def ai_commission(calc_amount, client_type: str, channel: str, rules: dict) -> dict:
    cfg = rules["commission"]["ai"]
    table = cfg["self_developed"] if client_type == "self" else cfg["company_assigned"]
    rate = D(table[channel])
    return {
        "calc_amount": money(D(calc_amount)),
        "client_type": client_type,
        "channel": channel,
        "rate": float(rate),
        "commission": money(D(calc_amount) * rate),
        "source": cfg["source"],
    }


def online_commission(gross_profit, client_type: str, rules: dict) -> dict:
    cfg = rules["commission"]["online"]
    rate = D(cfg["self_developed_rate"] if client_type == "self" else cfg["base_rate"])
    return {
        "gross_profit": money(D(gross_profit)),
        "rate": float(rate),
        "commission": money(D(gross_profit) * rate),
    }


def performance_factor(actual, target, rules: dict) -> dict:
    common = rules["commission"]["common"]
    ratio = D(actual) / D(target) if D(target) else Decimal("0")
    threshold = D(common["performance_threshold_rate"])
    cap = D(common["performance_cap_rate"])
    eligible = ratio >= threshold
    factor = min(ratio, cap) if eligible else Decimal("0")
    return {
        "ratio": float(ratio.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)),
        "eligible": eligible,
        "performance_factor": float(factor.quantize(Decimal("0.0001"), rounding=ROUND_HALF_UP)),
        "note": "≥50%目标按比例发放，100%封顶",
    }


def overdue_reduction(commission, months_overdue: int, rules: dict) -> dict:
    common = rules["commission"]["common"]
    rate = D(common["overdue_reduction_rate"]) if months_overdue > common["overdue_months"] else Decimal("0")
    cut = D(commission) * rate
    return {"rate": float(rate), "reduction": money(cut), "net": money(D(commission) - cut)}
