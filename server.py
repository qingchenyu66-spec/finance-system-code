#!/usr/bin/env python3
"""财务经营系统本地服务（Python 标准库实现，无需第三方依赖）。

启动：python3 server.py [端口]，默认 8765。
默认监听 0.0.0.0 供局域网访问；部署到内网服务器时前置 Nginx + HTTPS。

账号：config/users.json（密码 salt + PBKDF2-SHA256 哈希，不存明文）
角色权限：config/roles.json（tabs 决定可见页面，permissions 决定可执行操作）
"""
from __future__ import annotations

import csv
import hashlib
import hmac
import io
import json
import os
import re
import secrets
import sys
import threading
from collections import defaultdict
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlparse

from engine import dashboard_engine, report_engine, report_proposal_engine, entry_engine, posting_engine, employee_filter, ledger_engine, attendance_override, data_range, cashier_engine, contract_expiry_engine, invoice_report_engine, invoice_manual_engine

ROOT = Path(__file__).resolve().parent
WEB = ROOT / "web"
DRAFTS = ROOT / "data" / "drafts"
STAGING = ROOT / "data" / "staging"
STATE = ROOT / "data" / "state.json"
USERS_FILE = ROOT / "config" / "users.json"
ROLES_FILE = ROOT / "config" / "roles.json"
RULES = json.loads((ROOT / "config" / "rules.json").read_text(encoding="utf-8"))
PBKDF2_ITERATIONS = 200000
SESSIONS_FILE = ROOT / "data" / "sessions.json"
SESSIONS: dict[str, str] = {}          # token -> username，落盘保存，重启后继续有效
LOCK = threading.Lock()


def load_sessions() -> dict[str, str]:
    try:
        doc = json.loads(SESSIONS_FILE.read_text(encoding="utf-8"))
        return {str(k): str(v) for k, v in (doc.get("sessions") or {}).items()}
    except (OSError, ValueError, AttributeError):
        return {}


def save_sessions() -> None:
    """保存会话；服务重启或崩溃后已登录用户不必重新输入密码。"""
    with LOCK:
        snapshot = dict(list(SESSIONS.items())[-500:])
    try:
        SESSIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
        SESSIONS_FILE.write_text(
            json.dumps({"version": "2026-12-01-01", "sessions": snapshot},
                       ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError as ex:
        print(f"会话保存失败：{ex}", flush=True)


SESSIONS.update(load_sessions())

DRAFT_FILES = {
    "approval": "crm_approval.csv",
    "contract": "contract_draft.csv",
    "ledger": "ledger_draft.csv",
    "invoice": "invoice_draft.csv",
    "expense": "expense_claim_draft.csv",
    "lead": "crm_lead_draft.csv",
}


# ---------- 账号与权限 ----------

def load_users() -> dict:
    return json.loads(USERS_FILE.read_text(encoding="utf-8"))


def save_users(data: dict) -> None:
    USERS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def load_roles() -> dict:
    return json.loads(ROLES_FILE.read_text(encoding="utf-8"))["roles"]


def can_confirm_report_proposal(user: dict) -> bool:
    """config/roles.json 为本地忽略文件；新权限位缺失时按角色给默认兜底，保证全新拉取可用。"""
    perms = user.get("permissions") or {}
    if "confirm_report_proposal" in perms:
        return bool(perms["confirm_report_proposal"])
    return user.get("role") in ("accountant", "admin")


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), PBKDF2_ITERATIONS).hex()


def verify_password(user: dict, password: str) -> bool:
    return hmac.compare_digest(user.get("password_hash", ""), hash_password(password, user.get("salt", "")))


def find_user(username: str) -> dict | None:
    return next((u for u in load_users()["users"] if u["username"] == username), None)


def make_user(username: str, display_name: str, role: str, password: str) -> dict:
    salt = secrets.token_hex(16)
    now = datetime.now().isoformat(timespec="seconds")
    return {
        "username": username,
        "display_name": display_name,
        "role": role,
        "active": True,
        "salt": salt,
        "password_hash": hash_password(password, salt),
        "created_at": now,
        "password_changed_at": now,
    }


def public_user(user: dict) -> dict:
    """对外暴露的用户信息：剔除盐值与密码哈希，附带角色配置的页面与权限。"""
    cfg = load_roles().get(user.get("role"), {})
    return {
        "username": user["username"],
        "display_name": user.get("display_name", ""),
        "role": user.get("role"),
        "role_name": cfg.get("name", user.get("role")),
        "tabs": cfg.get("tabs", []),
        "permissions": cfg.get("permissions", {}),
    }


def add_audit(state: dict, action: str, username: str, detail: str = "") -> None:
    state["audit"].append({
        "at": datetime.now().isoformat(timespec="seconds"),
        "user": username,
        "action": action,
        "detail": detail,
    })


# ---------- 草稿状态与统计 ----------

def load_state() -> dict:
    if STATE.exists():
        return json.loads(STATE.read_text(encoding="utf-8"))
    return {"confirmed": {}, "rejected": {}, "audit": [], "periods": {}}


def save_state(state: dict) -> None:
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def read_csv(name: str, limit: int | None = None) -> tuple[list[str], list[dict]]:
    path = DRAFTS / name
    if not path.exists():
        return [], []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
    # 数据起始期间过滤：原始草稿文件保留，只在读取层隐藏历史数据
    rows = data_range.filter_rows(rows, name)
    if limit is not None:
        rows = rows[:limit]
    return reader.fieldnames or [], rows


def row_key(row: dict) -> str:
    for k in ("crm_id", "id", "lead_id", "source_ref"):
        if row.get(k):
            return f"{k}:{row[k]}"
    return json.dumps(row, ensure_ascii=False, sort_keys=True)[:120]


def with_status(rows: list[dict], state: dict, kind: str) -> list[dict]:
    out = []
    for row in rows:
        key = row_key(row)
        item = dict(row)
        item["_key"] = key
        item["_status"] = ("confirmed" if key in state["confirmed"]
                           else "rejected" if key in state["rejected"] else "pending")
        out.append(item)
    return out


def summary() -> dict:
    state = load_state()
    counts = {}
    for kind, name in DRAFT_FILES.items():
        _, rows = read_csv(name)
        counts[kind] = {
            "total": len(rows),
            "confirmed": sum(1 for r in rows if row_key(r) in state["confirmed"]),
            "rejected": sum(1 for r in rows if row_key(r) in state["rejected"]),
        }
    return {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "rules_version": RULES["version"],
        "counts": counts,
        "policy_effective_from": RULES.get("policy_effective_from"),
    }


def approval_stats() -> dict:
    _, rows = read_csv(DRAFT_FILES["approval"])
    by_type: dict[str, int] = {}
    by_status: dict[str, int] = {}
    amount: dict[str, float] = {}
    for r in rows:
        t = r.get("approval_type", "未知")
        s = r.get("status", "未知") or "空"
        by_type[t] = by_type.get(t, 0) + 1
        by_status[s] = by_status.get(s, 0) + 1
        try:
            amount[t] = round(amount.get(t, 0) + float(r.get("amount") or 0), 2)
        except ValueError:
            pass
    return {"by_type": by_type, "by_status": by_status, "amount_by_type": amount}


def ledger_stats() -> dict:
    _, rows = read_csv(DRAFT_FILES["ledger"])
    rows += posting_engine.derived_rows("ledger_entries.csv")
    income = expense = 0.0
    by_month: dict[str, dict] = {}
    for r in rows:
        inc = float(r.get("income") or 0)
        exp = float(r.get("expense") or 0)
        income += inc
        expense += exp
        m = (r.get("period") or "")[:7] or "未知"
        bucket = by_month.setdefault(m, {"income": 0.0, "expense": 0.0})
        bucket["income"] += inc
        bucket["expense"] += exp
    return {
        "income": round(income, 2), "expense": round(expense, 2),
        "by_month": {k: {a: round(v, 2) for a, v in d.items()} for k, d in by_month.items()},
    }


def quarter_months_from_summary(summary: str) -> list[int]:
    """从摘要解析季度/区间归属月份，用于季度房租摊月。"""
    cn = {"一": 1, "二": 4, "三": 7, "四": 10}
    for word, start in cn.items():
        if f"第{word}季度" in summary or f"{word}季度" in summary:
            return [start, start + 1, start + 2]
    m = re.search(r"(\d{1,2})\s*[-~至]\s*(\d{1,2})\s*月", summary)
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        if 1 <= a <= b <= 12:
            return list(range(a, b + 1))
    return []


def ledger_rent_expenses(year: int | None = None) -> dict:
    """从日记账按「场地固定月租」核算房租（2026-12-02 用户定稿口径）。

    用户明确：房租每个月都是固定数；「房租+电费」混合付款要把电费拆出来；
    按季度交的房租按归属月份平均，得到每月固定房租。
    因此不再使用「全年实付总额 ÷ 12」的粗糙算法。

    场地按往来单位识别：
      - 上海大自鸣钟房地产开发有限公司 -> 上海，月付
      - 深圳微谷空间管理有限公司       -> 深圳，月付
      - 北京裕昌置业股份有限公司       -> 北京701，季度付
    月付场地取金额众数作为固定月租；季度场地取正常季度金额 ÷ 3；
    混合付款中房租部分 = 该场地固定月租，电费 = 实付 − 固定月租，单列不进固定成本。
    排除：内部关联往来对冲、业务项目款、押金/收款、纯电费充值。
    """
    year = year or datetime.now().year
    rows = posting_engine.combined_rows("ledger.csv")

    site_rules = (
        ("beijing701", "北京701", ("裕昌置业",), "quarterly"),
        ("shanghai", "上海大自鸣钟", ("大自鸣钟",), "monthly"),
        ("shenzhen", "深圳微谷", ("微谷",), "monthly"),
    )
    internal_kw = ("康达赛森", "传媒广告")
    biz_kw = ("大虾片", "无限极", "鞍山碧乐城", "换刊", "恒瑞侨香", "博智林泽晖")

    candidates: list[dict] = []
    excluded: dict[str, list[str]] = defaultdict(list)
    for r in rows:
        s = str(r.get("summary") or "")
        cp = str(r.get("counterparty") or "")
        date = (r.get("period") or "")[:10]
        label = date + " " + s  # 保留完整摘要，便于核查清单精确反查原始行
        if not any(k in s + cp for k in ("房租", "租金", "物业")):
            continue
        try:
            exp = float(r.get("expense") or 0)
        except ValueError:
            exp = 0.0
        try:
            inc = float(r.get("income") or 0)
        except ValueError:
            inc = 0.0
        if inc > 0 and exp == 0:
            excluded["押金/收款"].append(label)
            continue
        if any(k in cp for k in internal_kw):
            excluded["内部关联往来(对冲)"].append(label)
            continue
        if any(k in s + cp for k in biz_kw):
            excluded["业务项目款"].append(label)
            continue
        if "房租" not in s:
            excluded["电费/其他"].append(label)
            continue
        site_key = site_label = bill_type = ""
        for key, label2, kws, bill in site_rules:
            if any(k in cp for k in kws):
                site_key, site_label, bill_type = key, label2, bill
                break
        if not site_key:
            excluded["未能归属场地"].append(label)
            continue
        candidates.append({
            "date": date,
            "period": date[:7],
            "summary": s,
            "counterparty": cp,
            "amount": round(exp, 2),
            "site_key": site_key,
            "site_label": site_label,
            "bill_type": bill_type,
            "mixed_power": ("电费" in s),
            "discount_quarter": ("免一个月" in s or "免1个月" in s),
        })

    def _mode(values: list[float]) -> float:
        return max(set(values), key=values.count)

    sites: list[dict] = []
    site_monthly: dict[str, float] = {}
    for key, label, kws, bill_type in site_rules:
        items = [c for c in candidates if c["site_key"] == key]
        if not items:
            continue
        if bill_type == "quarterly":
            # 正常季度金额取众数（「免一个月」优惠季度不作为常态固定月租）
            quarter_amount = _mode([c["amount"] for c in items])
            monthly = round(quarter_amount / 3, 2)
            basis = f"季度房租 ¥{quarter_amount:,.2f} ÷ 3 个月"
        else:
            # 混合电费与异常金额会偏离众数，因此取众数即固定月租
            monthly = round(_mode([c["amount"] for c in items]), 2)
            basis = "月付房租金额众数（剔除混合电费与异常金额）"
        site_monthly[key] = monthly
        sites.append({
            "site": label,
            "key": key,
            "bill_type": bill_type,
            "monthly_rent": monthly,
            "basis": basis,
            "annual": round(monthly * 12, 2),
            "entries": items,
        })

    monthly_fixed_rent = round(sum(site_monthly.values()), 2)

    # 逐笔拆分：混合电费、季度摊月、异常金额偏离
    included: list[dict] = []
    power_split: list[dict] = []
    quarterly: list[dict] = []
    for c in candidates:
        fixed = site_monthly[c["site_key"]]
        if c["bill_type"] == "quarterly":
            months = quarter_months_from_summary(c["summary"])
            per_month = round(c["amount"] / 3, 2)
            quarterly.append({
                "date": c["date"], "summary": c["summary"],
                "amount": c["amount"], "months": months,
                "per_month": per_month,
                "is_normal": abs(per_month - fixed) < 0.01,
                "note": ("优惠季度（免一个月），不作为常态固定月租"
                         if c["discount_quarter"] else "正常季度，按 3 个月摊月"),
            })
            included.append({**c, "rent_amount": c["amount"], "power_amount": 0.0,
                             "monthly_fixed": fixed, "note": "季度付款，按归属月摊月"})
        elif c["mixed_power"]:
            power = round(c["amount"] - fixed, 2)
            power_split.append({
                "date": c["date"], "summary": c["summary"], "site": c["site_label"],
                "paid": c["amount"], "rent": fixed, "power": power,
            })
            included.append({**c, "rent_amount": fixed, "power_amount": power,
                             "monthly_fixed": fixed,
                             "note": f"混合付款拆出电费 ¥{power:,.2f}"})
        else:
            deviation = round(c["amount"] - fixed, 2)
            included.append({**c, "rent_amount": c["amount"], "power_amount": 0.0,
                             "monthly_fixed": fixed,
                             "note": (f"实付偏离固定月租 ¥{deviation:,.2f}，待财务核查"
                                      if abs(deviation) >= 0.01 else "与固定月租一致")})

    total_rent_component = round(sum(x["rent_amount"] for x in included), 2)
    total_power = round(sum(x["power_amount"] for x in included), 2)
    return {
        "year": year,
        "method": "按场地固定月租（月付取众数、混合电费拆分、季度房租摊月）",
        "monthly_fixed_rent": monthly_fixed_rent,
        "monthly_avg": monthly_fixed_rent,  # 兼容旧字段，避免其他调用方报错
        "annual_fixed": round(monthly_fixed_rent * 12, 2),
        "total_paid": total_rent_component,
        "total_power": total_power,
        "sites": sites,
        "included": sorted(included, key=lambda x: x["date"]),
        "included_count": len(included),
        "electricity_split": power_split,
        "quarterly_amortization": quarterly,
        "excluded": dict(excluded),
        "note": "固定成本预估使用 monthly_fixed_rent（常态固定月租），不是全年实付÷12；"
                "实际付款与固定月租的差额、混合电费、季度摊月均在明细中单列",
    }


def annual_forecast(year: int | None = None) -> dict:
    """自然年收入成本预估：年框合同直接预估收入，固定基础成本刚性计入。"""
    year = year or datetime.now().year
    contracts = posting_engine.combined_rows("contract.csv", DRAFTS)
    framework = 0.0
    signed = 0.0
    excluded_cancelled = 0
    for r in contracts:
        # 合同大表 id 前 4 位为签订年份，只统计目标自然年
        if (r.get("id") or "")[:4] != str(year):
            continue
        status = r.get("project_status") or ""
        if any(w in status for w in ("已取消", "已拒绝", "终止")):
            excluded_cancelled += 1
            continue
        # 媒介合同属于采购/成本端，收入只统计销售合同
        typ = (r.get("contract_type") or "") + (r.get("accounting_type") or "")
        if "销售" not in typ:
            continue
        try:
            amount = float(r.get("total_amount") or 0)
        except ValueError:
            continue
        if amount <= 0:
            continue
        text = " ".join((r.get(k) or "") for k in ("accounting_type", "contract_type", "project_name"))
        if "框架" in text:
            framework += amount
        else:
            signed += amount

    # 固定基础成本：以最近一个已导入签字工资表的月份为月度基准，只取该单月，
    # 不能把所有月份累加（salary_legacy 含 1-N 月全部行，累加会把月成本放大 N 倍）。
    salary_rows = posting_engine.combined_rows("salary_legacy.csv")

    def _salary_period(ref: str) -> str:
        m = re.search(r"(20\d{2})年(\d{1,2})月", ref or "")
        return f"{m.group(1)}-{int(m.group(2)):02d}" if m else ""

    periods = {_salary_period(r.get("source_ref", "")) for r in salary_rows}
    periods.discard("")
    base_period = max(periods) if periods else ""
    monthly_labor = 0.0
    headcount = 0
    for row in salary_rows:
        if base_period and _salary_period(row.get("source_ref", "")) != base_period:
            continue
        headcount += 1
        for col in ("base_salary", "post_salary", "allowance"):
            try:
                monthly_labor += float(row.get(col) or 0)
            except ValueError:
                pass
    annual_labor = round(monthly_labor * 12, 2)
    confirmed = round(framework + signed, 2)
    now = datetime.now()

    # 公司承担社保/公积金、房租物业：来自《8、2026年内账经营情况表》导入的明细。
    # 同样取最近有数据的月份单月值，避免多月累加。
    hr_rows = posting_engine.combined_rows("hr_cost_detail.csv")
    oh_rows = posting_engine.combined_rows("overhead_monthly.csv")

    def _sum_month(rows: list[dict], field: str) -> dict[str, float]:
        out: dict[str, float] = defaultdict(float)
        for r in rows:
            p = (r.get("period") or "")[:7]
            if not p:
                continue
            try:
                out[p] += float(r.get(field) or 0)
            except ValueError:
                pass
        return out

    social_by_month = _sum_month(hr_rows, "company_social")
    fund_by_month = _sum_month(hr_rows, "company_housing_fund")
    rent_alloc_by_month = _sum_month(oh_rows, "group_alloc_rent")
    # 工资/社保/公积金统一用工资签字基准月（最近已导入签字工资表的月份），
    # 避免工资取 10 月、社保取 12 月这种口径不一致；房租单列按日记账实际付出全年平均。
    cost_period = base_period
    monthly_social = round(social_by_month.get(cost_period, 0.0), 2)
    monthly_fund = round(fund_by_month.get(cost_period, 0.0), 2)
    monthly_rent_alloc = round(rent_alloc_by_month.get(cost_period, 0.0), 2)

    # 房租：按用户口径取场地固定月租（月付众数、混合电费拆分、季度摊月），不再是实付÷12
    rent_info = ledger_rent_expenses(year)
    monthly_rent = rent_info["monthly_fixed_rent"]
    site_rent = {s["key"]: s["monthly_rent"] for s in rent_info["sites"]}
    bj_quarter = next((q["amount"] for q in rent_info["quarterly_amortization"]
                       if q["is_normal"]), 0.0)

    monthly_fixed_total = round(monthly_labor + monthly_social + monthly_fund + monthly_rent, 2)
    annual_fixed_total = round(monthly_fixed_total * 12, 2)

    # 人员变动驱动的后续月份预估调整：
    # 当月发生入职/离职，从下月起调整预估成本，使预测贴近实际。
    # 离职：从基准月明细中移除该人的工资/公司社保/公积金；
    # 入职：工资取基准月同部门平均固定工资（无同部门取全公司平均），
    #       公司社保/公积金取变动月内账人工明细的实际值（无则取同部门平均）。
    ledger_doc = json.loads((ROOT / "config" / "employee_ledger.json").read_text(encoding="utf-8"))
    aliases = ledger_doc.get("name_aliases") or {}

    def _norm_name(value: str) -> str:
        n = re.sub(r"（(?:已)?离职）$", "", str(value or "").strip())
        return aliases.get(n, n)

    def _next_month(period: str) -> str:
        y, m = int(period[:4]), int(period[5:7])
        return f"{y}-{m + 1:02d}" if m < 12 else f"{y + 1}-01"

    base_salary_by_name: dict[str, float] = {}
    for row in salary_rows:
        if _salary_period(row.get("source_ref", "")) == base_period:
            base_salary_by_name[_norm_name(row.get("name", ""))] = sum(
                float(row.get(c) or 0) for c in ("base_salary", "post_salary", "allowance")
            )
    hr_by_period_name: dict[str, dict[str, tuple[float, float, str]]] = {}
    base_hr_by_name: dict[str, tuple[float, float, str]] = {}
    for r in hr_rows:
        p = (r.get("period") or "")[:7]
        n = _norm_name(r.get("name", ""))
        rec = (float(r.get("company_social") or 0),
               float(r.get("company_housing_fund") or 0),
               str(r.get("department") or ""))
        hr_by_period_name.setdefault(p, {})[n] = rec
        if p == base_period:
            base_hr_by_name[n] = rec
    dept_labor: dict[str, list[float]] = defaultdict(list)
    for n, labor in base_salary_by_name.items():
        d = base_hr_by_name.get(n, (0.0, 0.0, ""))[2]
        if d:
            dept_labor[d].append(labor)
    dept_avg_labor = {d: sum(v) / len(v) for d, v in dept_labor.items()}
    company_avg_labor = (sum(base_salary_by_name.values()) / len(base_salary_by_name)
                         if base_salary_by_name else 0.0)

    changes: list[dict] = []
    for rec in ledger_doc.get("records", []):
        n = _norm_name(rec.get("name"))
        if rec.get("status") == "已离职" and rec.get("last_work_month"):
            from_month = str(rec["last_work_month"])[:7]
            changes.append({"effective_month": _next_month(from_month), "type": "离职",
                            "name": n, "source_month": from_month})
        if rec.get("join_month"):
            from_month = str(rec["join_month"])[:7]
            changes.append({"effective_month": _next_month(from_month), "type": "入职",
                            "name": n, "source_month": from_month})

    active_people: dict[str, dict[str, float]] = {
        n: {"labor": labor,
            "social": base_hr_by_name.get(n, (0.0, 0.0, ""))[0],
            "fund": base_hr_by_name.get(n, (0.0, 0.0, ""))[1]}
        for n, labor in base_salary_by_name.items()
    }
    est_labor = float(monthly_labor)
    est_social = float(monthly_social)
    est_fund = float(monthly_fund)
    estimate_by_month: dict[str, tuple[float, float, float]] = {}
    adjustment_log: list[dict] = []
    for m in range(1, 13):
        key = f"{year}-{m:02d}"
        if year != now.year or key <= base_period:
            estimate_by_month[key] = (float(monthly_labor), float(monthly_social), float(monthly_fund))
            continue
        for ch in sorted(changes, key=lambda c: c["effective_month"]):
            if ch["effective_month"] != key:
                continue
            n = ch["name"]
            if ch["type"] == "离职" and n in active_people:
                p = active_people.pop(n)
                est_labor -= p["labor"]
                est_social -= p["social"]
                est_fund -= p["fund"]
                adjustment_log.append({
                    "effective_month": key, "type": "离职", "name": n,
                    "labor_delta": round(-p["labor"], 2),
                    "social_delta": round(-p["social"], 2),
                    "fund_delta": round(-p["fund"], 2),
                    "note": f"{ch['source_month']}离职，自{key}起不再计入预估",
                })
            elif ch["type"] == "入职" and n not in active_people:
                sc, fu, dept = hr_by_period_name.get(ch["source_month"], {}).get(
                    n, (0.0, 0.0, base_hr_by_name.get(n, (0.0, 0.0, ""))[2]))
                labor = dept_avg_labor.get(dept, company_avg_labor)
                active_people[n] = {"labor": labor, "social": sc, "fund": fu}
                est_labor += labor
                est_social += sc
                est_fund += fu
                adjustment_log.append({
                    "effective_month": key, "type": "入职", "name": n,
                    "labor_delta": round(labor, 2),
                    "social_delta": round(sc, 2),
                    "fund_delta": round(fu, 2),
                    "note": (f"{ch['source_month']}入职，自{key}起计入预估；"
                             f"工资按{dept or '全公司'}基准月平均，社保公积金取变动月内账明细"),
                })
        estimate_by_month[key] = (round(est_labor, 2), round(est_social, 2), round(est_fund, 2))
    annual_estimated_total = round(sum(l + s + f + monthly_rent
                                       for l, s, f in estimate_by_month.values()), 2)

    # 实际成本与预估成本项目组成一致：均为四项刚性固定基础成本。
    # 实际按各月实际发生额归集；房租按场地固定月租平均值逐月确认（权责发生制），
    # 季度付款摊月、混合电费拆分仍只在明细中核查，不改变月度实际成本。
    actual_labor_by_month: dict[str, float] = defaultdict(float)
    labor_months: set[str] = set()
    for row in salary_rows:
        p = _salary_period(row.get("source_ref", ""))
        if not p:
            continue
        labor_months.add(p)
        for col in ("base_salary", "post_salary", "allowance"):
            try:
                actual_labor_by_month[p] += float(row.get(col) or 0)
            except ValueError:
                pass
    actual_social_by_month = social_by_month
    actual_fund_by_month = fund_by_month

    # 日记账全口径经营支出仅保留供核对，不再作为「实际成本」主对比值。
    actual_all: dict[str, float] = defaultdict(float)
    actual_op: dict[str, float] = defaultdict(float)
    for row in posting_engine.combined_rows("ledger.csv"):
        month = (row.get("period") or "")[:7]
        if not month.startswith(f"{year}-"):
            continue
        try:
            exp = float(row.get("expense") or 0)
        except ValueError:
            exp = 0.0
        actual_all[month] += exp
        if (row.get("dept_category") or "").strip() != "往来":
            actual_op[month] += exp
    monthly_cost = []
    for m in range(1, 13):
        key = f"{year}-{m:02d}"
        occurred = (year < now.year) or (year == now.year and m <= now.month)
        # 只有当四项实际数据齐备时才确认实际成本；缺工资/社保/公积金任一项都不显示。
        ready = (occurred and key in labor_months and key in actual_social_by_month
                 and key in actual_fund_by_month and monthly_rent > 0)
        if not occurred:
            actual_status = "未发生"
        elif not ready:
            actual_status = "未确定"
        else:
            actual_status = "已确定"
        a_labor = round(actual_labor_by_month.get(key, 0.0), 2) if ready else 0.0
        a_social = round(actual_social_by_month.get(key, 0.0), 2) if ready else 0.0
        a_fund = round(actual_fund_by_month.get(key, 0.0), 2) if ready else 0.0
        a_rent = monthly_rent if ready else 0.0
        a_total = round(a_labor + a_social + a_fund + a_rent, 2)
        e_labor, e_social, e_fund = estimate_by_month[key]
        e_rent = round(monthly_rent, 2)
        e_total = round(e_labor + e_social + e_fund + e_rent, 2)
        monthly_cost.append({
            "month": key,
            "occurred": occurred,
            "actual_ready": ready,
            "actual_status": actual_status,
            "actual_labor": a_labor,
            "actual_social": a_social,
            "actual_fund": a_fund,
            "actual_rent": a_rent,
            "actual_total": a_total,
            "estimated_labor": e_labor,
            "estimated_social": e_social,
            "estimated_fund": e_fund,
            "estimated_rent": e_rent,
            "estimated_total": e_total,
            # 兼容旧字段：actual/estimated 现指四项固定成本合计，不再是日记账总支出
            "actual": a_total,
            "estimated": e_total,
            "actual_all": round(actual_all.get(key, 0.0), 2),
            "actual_operation": round(actual_op.get(key, 0.0), 2),
            "actual_operation_all": round(actual_all.get(key, 0.0), 2),
        })

    allocation = RULES.get("cost_allocation", {})
    return {
        "year": year,
        "period": f"{year}年1月1日—12月31日",
        "data_scope": "仅统计销售合同，媒介合同为成本端；排除已取消/已拒绝；按签订年份过滤",
        "revenue": {
            "framework_contract": round(framework, 2),
            "other_signed_contract": round(signed, 2),
            "total_confirmed": confirmed,
            "pipeline": "按CRM线索预估金额×成交概率加权，单独标注不确定",
            "note": "年框合同直接按合同金额预估全年收入",
        },
        "fixed_base_cost": {
            "monthly_labor": round(monthly_labor, 2),
            "annual_labor": annual_labor,
            "headcount": headcount,
            "base_period": base_period,
            "monthly_social": monthly_social,
            "monthly_fund": monthly_fund,
            "monthly_rent": monthly_rent,
            "monthly_rent_alloc": monthly_rent_alloc,
            "rent_detail": rent_info,
            "monthly_total": monthly_fixed_total,
            "annual_total": annual_fixed_total,
            "cost_period": cost_period,
            "items": [
                f"人员基本工资（基本+岗位+补助）：¥{monthly_labor:,.2f}/月 × 12 = ¥{annual_labor:,.2f}（{headcount}人，{base_period[:4]+'年'+str(int(base_period[5:7]))+'月' if base_period else '最近签字月'}工资表；取最近已导入签字月的单月固定部分，非多月累加）",
                f"公司承担社保：¥{monthly_social:,.2f}/月 × 12 = ¥{round(monthly_social*12,2):,.2f}（内账经营情况表-人工明细，{cost_period}）",
                f"公司承担公积金：¥{monthly_fund:,.2f}/月 × 12 = ¥{round(monthly_fund*12,2):,.2f}（内账经营情况表-人工明细，{cost_period}）",
                f"房租物业：¥{monthly_rent:,.2f}/月 × 12 = ¥{round(monthly_rent*12,2):,.2f}（按场地固定月租：上海 ¥{site_rent.get('shanghai', 0):,.2f}/月 + "
                f"深圳 ¥{site_rent.get('shenzhen', 0):,.2f}/月 + 北京701 正常季度 ¥{bj_quarter:,.2f}÷3=¥{site_rent.get('beijing701', 0):,.2f}/月；"
                f"房租+电费混合付款已拆出电费 ¥{rent_info['total_power']:,.2f}；全年房租实付 ¥{rent_info['total_paid']:,.2f} 仅作核查参考，不用于摊月）",
                f"刚性固定基础成本合计：¥{monthly_fixed_total:,.2f}/月 × 12 = ¥{annual_fixed_total:,.2f}",
            ],
            "note": "公司即使没有收入也必须支出，按基准月刚性摊入；工资/社保/公积金取最近完整月单月值，房租取场地固定月租（混合电费已拆出、季度房租按归属月摊月）；自下月起按人员变动逐月调整预估",
            "source": "工资表 + 内账经营情况表（人工明细）+ 日记账（按场地拆解固定房租）",
        },
        "coverage_gap": round(confirmed - annual_estimated_total, 2),
        "monthly_cost": monthly_cost,
        "forecast_adjustment": {
            "enabled": True,
            "rule": ("当月人员变动自下月起调整预估成本；离职移除其基准月工资/公司社保/公积金，"
                     "入职工资取基准月同部门平均固定工资（无同部门取全公司平均），"
                     "社保公积金取变动月内账人工明细实际值；房租固定月租不随人员变动。"),
            "base_period": base_period,
            "annual_estimated_total": annual_estimated_total,
            "annual_baseline_total": annual_fixed_total,
            "changes": adjustment_log,
        },
        "monthly_cost_note": ("实际成本与预估成本项目组成一致，均为四项刚性固定基础成本："
                              "人员基本工资（签字表基本+岗位+补助）、公司承担社保、公司承担公积金、房租固定月租。"
                              "实际按各月实际发生额归集，房租按场地固定月租平均值逐月确认（季度付款摊月、混合电费已拆出）；"
                              "预估成本自最近实际月份后按人员变动逐月调整；"
                              "日记账全口径经营支出仅保留在 actual_operation / actual_operation_all 供核对，不再作为实际成本。"
                              "四项数据未齐的月份标记「未确定」，实际成本不显示；未来月份标记「未发生」。"),
        "excluded_cancelled": excluded_cancelled,
        "variable_cost": "媒介采购、推广费等按预估成本率或已签合同计入",
        "allocation": allocation,
        "risk": [
            "全年预估收入不足以覆盖固定基础成本时标红并测算缺口月份",
            "年框合同执行偏差、回款延迟、在谈项目落空、固定成本上调需敏感度提示",
            "固定摊销、基础运营费用尚未接入，固定成本仍可能低估",
            f"{year} 年销售合同中暂无明确年框标识（框架识别金额 ¥{framework:,.2f}）；若存在年框合同，需在合同大表补充标识后才能直接预估全年收入",
        ],
    }


def report_csv_text(report: dict) -> str:
    """把报表渲染为 CSV 文本：先写口径与提示，再写表体。"""
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow([f"{report['title']}（{report['period']}）"])
    writer.writerow(["数据来源", report["source"]])
    writer.writerow(["统计口径", report["note"]])
    for warning in report.get("warnings", []):
        writer.writerow(["提示", warning])
    writer.writerow([])
    writer.writerow(report["columns"])
    writer.writerows(report["rows"])
    return buf.getvalue()


def _read_json(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def _official_rows() -> list[dict]:
    path = STAGING / "att_dingtalk.csv"
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _official_stats(period: str) -> tuple[int, int]:
    """返回（纳入当月核算人数、其中离职当月人数）。"""
    rows = employee_filter.active_rows(_official_rows(), period)
    last_month = sum(1 for r in rows
                     if employee_filter.employee_status(r, period) == "last_month")
    return len(rows), last_month


def _compare_for_period(period: str) -> dict:
    """按期间读取钉钉对比留档：当前文件优先，其次期间快照与历史备份。"""
    current = _read_json(STAGING / "dingtalk_api_compare.json") or {}
    if current.get("period") == period:
        return current
    snapshot = STAGING / f"dingtalk_api_compare_{period}.json"
    if snapshot.exists():
        return _read_json(snapshot) or {}
    for backup in sorted(STAGING.glob("_backup_*/dingtalk_api_compare.json"), reverse=True):
        data = _read_json(backup) or {}
        if data.get("period") == period:
            return data
    return {}


def dingtalk_differences(period: str) -> dict:
    """按月份返回钉钉差异 / 异常清单；离职人员不进入结果。

    2026-10 使用已签认的 12 条差异报告（剔除离职人员）；
    其他可查月份使用历史抓取报告中的质量异常、请假提示与接口错误；
    1–4 月接口不可查，只返回原因，不生成差异。
    """
    if not re.match(r"^\d{4}-\d{2}$", period or ""):
        return {"error": "期间格式应为 YYYY-MM", "period": period or "", "items": []}
    report = _read_json(STAGING / "dingtalk_history_report.json") or {}
    info = (report.get("months") or {}).get(period) or {}
    compare = _compare_for_period(period)
    signoff = _read_json(STAGING / "dingtalk_diff_signoff.json") or {}
    signed = signoff.get("period") == period and bool(signoff.get("signed_at"))
    signed_records = list(signoff.get("records") or []) if signed else []
    headcount, last_month_count = _official_stats(period)
    base = {
        "period": period,
        "status": info.get("status") or ("ok" if compare.get("period") == period else "unknown"),
        "reason": info.get("reason", ""),
        "note": report.get("note", ""),
        "generated_at": "",
        "query_window": info.get("query_window") or compare.get("query_window") or {},
        "users_queried": headcount,
        "last_month_count": last_month_count,
        "items": [],
        "difference_count": 0,
        "anomaly_count": 0,
        "excluded_count": 0,
        "source": "",
    }
    if base["status"] != "ok" and period != compare.get("period"):
        return base
    if signed_records:
        # 已签认月份以签认留档为准：口径统一后消除的应出勤差异与已确认的请假提示不再重复展示。
        for s in signed_records:
            name = str(s.get("name") or "")
            if employee_filter.is_inactive({"name": name}, period):
                base["excluded_count"] += 1
                continue
            signed_value = s.get("signed_value", "")
            note_text = str(s.get("note") or "")
            if "修正" in str(s.get("decision") or "") or "改为" in note_text:
                m = re.search(r"改为\s*([-+]?\d+(?:\.\d+)?)", note_text)
                if m:
                    v = float(m.group(1))
                    signed_value = int(v) if v.is_integer() else v
            base["items"].append({
                "type": "差异",
                "name": name,
                "field": s.get("field", ""),
                "field_cn": s.get("field_cn") or "",
                "signed_value": signed_value,
                "api_value": s.get("api_value", ""),
                "delta": "",
                "note": note_text,
                "decision": s.get("decision", ""),
                "source": "钉钉差异签认留档（已签认）",
                "employee_status": employee_filter.employee_status({"name": name}, period),
            })
        base["difference_count"] = len(base["items"])
        warnings = []
        errors = []
        base["generated_at"] = signoff.get("signed_at", "")
        base["source"] = "data/staging/dingtalk_diff_signoff.json"
    elif period == compare.get("period") and compare.get("generated_at"):
        sign_map = {f"{s.get('name', '')}|{s.get('field', '')}": s
                    for s in (signoff.get("records") or []) if signoff.get("period") == period}
        for d in compare.get("diffs") or []:
            name = str(d.get("name") or "")
            if employee_filter.is_inactive({"name": name}, period):
                base["excluded_count"] += 1
                continue
            s = sign_map.get(f"{name}|{d.get('field', '')}") or {}
            signed_value = s.get("signed_value", d.get("excel", ""))
            # 用户明确指示：韩鑫焱签字版应出勤天数 1 按 0 处理
            note_text = str(s.get("note") or "")
            if "修正" in str(s.get("decision") or "") or "改为" in note_text:
                m = re.search(r"改为\s*([-+]?\d+(?:\.\d+)?)", note_text)
                if m:
                    v = float(m.group(1))
                    signed_value = int(v) if v.is_integer() else v
            base["items"].append({
                "type": "差异",
                "name": name,
                "field": d.get("field", ""),
                "field_cn": d.get("field_cn") or "",
                "signed_value": signed_value,
                "api_value": d.get("api", ""),
                "delta": d.get("delta", ""),
                "note": s.get("note") or d.get("note") or "",
                "decision": s.get("decision", ""),
                "source": "签字版 vs 钉钉API（已签认）",
                "employee_status": employee_filter.employee_status({"name": name}, period),
            })
        base["difference_count"] = len(base["items"])
        warnings = compare.get("leave_warnings") or []
        errors = compare.get("api_errors") or []
        base["generated_at"] = compare.get("generated_at", "")
        base["source"] = "data/staging/dingtalk_api_compare.json"
    else:
        for name, flags in (info.get("abnormal_rows") or {}).items():
            if employee_filter.is_inactive({"name": name}, period):
                base["excluded_count"] += 1
                continue
            base["items"].append({
                "type": "数据异常", "name": name, "field": "quality",
                "field_cn": "数据质量", "signed_value": "", "api_value": "",
                "delta": "", "note": "；".join(flags or []), "decision": "",
                "source": "钉钉历史抓取质量检查",
                "employee_status": employee_filter.employee_status({"name": name}, period),
            })
        warnings = info.get("leave_warnings") or []
        errors = info.get("api_errors") or []
        base["generated_at"] = report.get("generated_at", "")
        base["source"] = "data/staging/dingtalk_history_report.json"

    for w in warnings:
        # 请假提示文本前缀即姓名，按空格切出用于离职过滤
        name = str(w).split(" ")[0] if w else ""
        if employee_filter.is_inactive({"name": name}, period):
            base["excluded_count"] += 1
            continue
        base["items"].append({
            "type": "请假异常", "name": name, "field": "leave_warning",
            "field_cn": "请假异常", "signed_value": "", "api_value": "",
            "delta": "", "note": str(w), "decision": "",
            "source": "钉钉请假接口",
            "employee_status": employee_filter.employee_status({"name": name}, period),
        })
    for e in errors:
        base["items"].append({
            "type": "接口异常", "name": "", "field": "api_error",
            "field_cn": "接口异常", "signed_value": "", "api_value": "",
            "delta": "", "note": e if isinstance(e, str) else json.dumps(e, ensure_ascii=False),
            "decision": "", "source": "钉钉列值接口",
        })
    base["anomaly_count"] = len(base["items"]) - base["difference_count"]
    return base


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):
        print(f"[{datetime.now():%H:%M:%S}] {fmt % args}", flush=True)

    def send_json(self, data: dict, status: int = 200) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        # 接口数据（科目树/模板列等）改配置后必须立刻生效，禁止浏览器缓存
        self.send_header("Cache-Control", "no-store, must-revalidate")
        self.end_headers()
        self.wfile.write(body)

    def send_file(self, path: Path) -> None:
        if not path.exists() or not path.is_file():
            self.send_error(404)
            return
        suffix = path.suffix.lower()
        mime = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
                ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}.get(suffix, "application/octet-stream")
        body = path.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def send_csv(self, report: dict) -> None:
        """CSV 以 UTF-8 BOM 输出，Excel 直接打开不乱码；文件名走 RFC 5987。"""
        raw = ("\ufeff" + report_csv_text(report)).encode("utf-8")
        ascii_name = f"{report['name']}_{report['period']}.csv"
        encoded_name = quote(f"{report['title']}_{report['period']}.csv")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition",
                         f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{encoded_name}")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def token(self) -> str:
        header = self.headers.get("Authorization", "")
        return header[7:].strip() if header.startswith("Bearer ") else ""

    def auth_user(self) -> dict | None:
        token = self.token()
        with LOCK:
            username = SESSIONS.get(token) if token else None
        if not username:
            return None
        found = find_user(username)
        return public_user(found) if found else None

    def do_GET(self):
        parsed = urlparse(self.path)
        path, qs = parsed.path, parse_qs(parsed.query)

        # 公开资源：登录页本身、静态文件、版本号（登录页展示用）
        if path in ("/", "/index.html"):
            return self.send_file(WEB / "index.html")
        if path.startswith("/static/"):
            return self.send_file(WEB / path.lstrip("/"))
        if path == "/api/public":
            return self.send_json({"rules_version": RULES["version"],
                                   "policy_effective_from": RULES.get("policy_effective_from")})

        user = self.auth_user()
        if not user:
            return self.send_json({"error": "未登录或会话已过期"}, 401)
        state = load_state()

        if path == "/api/me":
            return self.send_json(public_user(user))
        if path == "/api/cashier/options":
            return self.send_json(entry_engine.load_cashier_options())
        if path == "/api/cashier/value-memory":
            # 录入值记忆：收付款单位/摘要的历史输入值，供批量录入做模糊联想
            fields = tuple(f for f in qs.get("fields", [""])[0].split(",") if f)
            return self.send_json(cashier_engine.value_memory(fields or ("counterparty", "summary")))
        if path == "/api/cashier/account-check":
            # 账户-公司映射自检：跨主体映射告警，供余额看板与录入表单提示
            return self.send_json(cashier_engine.account_company_check())
        if path == "/api/cashier/balances":
            start = qs.get("start", [""])[0]
            end = qs.get("end", [""])[0]
            return self.send_json(cashier_engine.balances(start, end))
        if path == "/api/cashier/expense-report":
            start = qs.get("start", [""])[0]
            end = qs.get("end", [""])[0]
            year = int(qs["year"][0]) if qs.get("year", [""])[0].isdigit() else None
            month = int(qs["month"][0]) if qs.get("month", [""])[0].isdigit() else None
            return self.send_json({**cashier_engine.expense_report(start, end, year, month),
                                   "receivables": cashier_engine.receivables_report(start, end)})
        if path == "/api/entries/meta":
            # 录入元数据：模板清单、审批级别、当前用户可操作类型
            manifest = entry_engine.load_manifest()
            kinds = {}
            for k, v in manifest.items():
                kinds[k] = {"columns": v["columns"],
                            "approval_level": entry_engine.APPROVAL_LEVEL.get(k, "confirm"),
                            "file": v["file"]}
            return self.send_json({"kinds": kinds})
        if path == "/api/entries":
            kind = qs.get("kind", [None])[0]
            status = qs.get("status", [None])[0]
            mine = qs.get("mine", ["0"])[0] == "1"
            items = entry_engine.list_entries(kind, status, user["username"] if mine else None)
            return self.send_json({"entries": items, "total": len(items)})
        if path == "/api/entries/posted":
            items = [e for e in entry_engine.list_entries() if e.get("posted")]
            return self.send_json({"summary": posting_engine.posted_summary(),
                                   "entries": items, "total": len(items)})
        if path == "/api/entries/template":
            kind = qs.get("kind", [""])[0]
            manifest = entry_engine.load_manifest()
            if kind not in manifest:
                return self.send_json({"error": "未知数据类型"}, 404)
            f = ROOT / "templates" / manifest[kind]["file"]
            if not f.exists():
                return self.send_json({"error": "模板文件不存在"}, 404)
            raw = f.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(manifest[kind]['file'])}")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
            return
        if path == "/api/roles":
            roles = load_roles()
            return self.send_json({"roles": {k: {"name": v.get("name"), "description": v.get("description"),
                                                   "tabs": v.get("tabs", []), "permissions": v.get("permissions", {})}
                                              for k, v in roles.items()}})
        if path == "/api/users":
            if not user["permissions"].get("manage_users"):
                return self.send_json({"error": "无用户管理权限"}, 403)
            users = [{k: u[k] for k in ("username", "display_name", "role", "active", "created_at", "password_changed_at")}
                     for u in load_users()["users"]]
            return self.send_json({"users": users, "total": len(users)})
        if path == "/api/summary":
            return self.send_json(summary())
        if path == "/api/workspace":
            return self.send_json(dashboard_engine.workspace(user["role"], state["confirmed"], state["rejected"]))
        if path == "/api/dashboard/trend":
            return self.send_json({"items": dashboard_engine.monthly_trend()})
        if path == "/api/dashboard/profit-panels":
            # 驾驶舱月度三图：固定成本预计vs实际 / 纯项目毛利 / 经营盈亏
            year = None
            if qs.get("year"):
                try:
                    year = int(qs["year"][0])
                except ValueError:
                    pass
            fc = annual_forecast(year).get("monthly_cost", [])
            return self.send_json(dashboard_engine.monthly_profit_panels(year or 2026, fc))
        if path == "/api/contract-expiry":
            # 合同到期提醒（只读）：仅角色权限中勾选了该页的角色可查看；出纳默认未勾选
            if "contractExpiry" not in (user.get("tabs") or []):
                return self.send_json({"error": "当前角色无合同到期提醒权限"}, 403)
            return self.send_json(contract_expiry_engine.contract_expiry())
        if path == "/api/invoice-report":
            # 出纳发票明细/汇总：仅取 2026-12-01 起的 CRM 发票
            return self.send_json(invoice_report_engine.build(
                start=(qs.get("start") or [None])[0],
                end=(qs.get("end") or [None])[0],
                year=(qs.get("year") or [None])[0],
                month=(qs.get("month") or [None])[0]))
        if path == "/api/invoice-manual":
            # 手工补录列表（仅用于编辑回填；报表接口仍以 detail_rows 的覆盖结果为准）
            return self.send_json({"rows": invoice_manual_engine.list_manual()})
        if path == "/api/dashboard/receivables":
            year = None
            if qs.get("year"):
                try:
                    year = int(qs["year"][0])
                except ValueError:
                    pass
            result = dashboard_engine.receivables_payables(year)
            # 2026-12-08：月度报表/驾驶舱的应收应付改为原合同表两列余额（与执行月份无关）
            result["raw"] = dashboard_engine.raw_arap_totals()
            return self.send_json(result)
        if path == "/api/dashboard/bizline":
            return self.send_json({"items": dashboard_engine.bizline_execution()})
        if path == "/api/dashboard/sales":
            detail = dashboard_engine.performance_detail()
            return self.send_json({"items": detail["items"][:8],
                                   "coverage": detail["coverage"]})
        if path == "/api/dashboard/approval":
            return self.send_json({"items": dashboard_engine.approval_funnel()})
        if path == "/api/dashboard/margin":
            year = None
            if qs.get("year"):
                try:
                    year = int(qs["year"][0])
                except ValueError:
                    pass
            return self.send_json(dashboard_engine.bizline_margin(year))
        if path == "/api/dashboard/project":
            return self.send_json(dashboard_engine.project_detail((qs.get("keyword") or [""])[0]))
        if path == "/api/rules":
            return self.send_json(RULES)
        if path == "/api/gate":
            gate = RULES.get("unconfirmed_parameters", {})
            pending = [i for i in gate.get("items", []) if i.get("status") == "pending"]
            return self.send_json({
                "gate": gate.get("gate", "none"),
                "block_formal_payroll": bool(pending) and gate.get("gate") == "block_formal_payroll_if_any_pending",
                "pending": pending,
                "note": gate.get("note", ""),
            })
        if path == "/api/approval/stats":
            return self.send_json(approval_stats())
        if path == "/api/ledger/stats":
            return self.send_json(ledger_stats())
        if path == "/api/forecast":
            year = None
            if qs.get("year"):
                try:
                    year = int(qs["year"][0])
                except ValueError:
                    pass
            return self.send_json(annual_forecast(year))
        if path == "/api/ledger":
            return self.send_json(ledger_engine.get_ledger())
        if path == "/api/ledger/monthly":
            period = (qs.get("period") or [""])[0].strip()
            if not period:
                period = (ledger_engine.available_months() or [""])[-1]
            return self.send_json(ledger_engine.monthly_active(period))
        if path == "/api/dingtalk/status":
            cfg = json.loads((ROOT / "config" / "dingtalk.json").read_text(encoding="utf-8"))
            log_path = STAGING / "dingtalk_sync_log.json"
            sync_log = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else None
            compare_path = STAGING / "dingtalk_api_compare.json"
            api_compare = (json.loads(compare_path.read_text(encoding="utf-8"))
                           if compare_path.exists() else None)
            signoff_path = STAGING / "dingtalk_diff_signoff.json"
            diff_signoff = (json.loads(signoff_path.read_text(encoding="utf-8"))
                            if signoff_path.exists() else None)
            att_path = STAGING / "att_dingtalk.csv"
            if att_path.exists():
                with att_path.open(encoding="utf-8-sig", newline="") as fh:
                    all_rows = list(csv.DictReader(fh))
            else:
                all_rows = []
            official_period = cfg["modes"]["api"].get("period", "2026-10")
            rows, excluded = employee_filter.split_rows(all_rows, official_period)
            last_month_count = sum(1 for r in rows if employee_filter.employee_status(r, official_period) == "last_month")
            mapped = cfg["field_mapping"]
            missing_fields = [k for k in mapped if not any(r.get(k) not in (None, "") for r in rows)]
            covered = len(mapped) - len(missing_fields)
            return self.send_json({
                "missing_fields": missing_fields,
                "config_version": cfg["version"], "mode": cfg.get("mode"),
                "api_enabled": cfg["modes"]["api"].get("enabled", False),
                "credential_env": cfg["modes"]["api"]["credential_env"],
                "prerequisites": cfg["modes"]["api"]["prerequisites"],
                "row_count": len(rows), "excluded_count": len(excluded),
                "last_month_count": last_month_count,
                "excluded_total": len(employee_filter.configured_excluded_names()),
                "field_total": len(mapped), "field_covered": covered,
                "api_period": cfg["modes"]["api"].get("period", "2026-10"),
                "api_compare": api_compare,
                "diff_signoff": diff_signoff,
                "last_sync": sync_log, "no_write_back": True,
            })
        if path == "/api/dingtalk/months":
            report_path = STAGING / "dingtalk_history_report.json"
            report = (json.loads(report_path.read_text(encoding="utf-8"))
                      if report_path.exists() else {})
            months = []
            for period, info in sorted(report.get("months", {}).items()):
                csv_path = STAGING / f"dingtalk_api_{period}.csv"
                rows = []
                if csv_path.exists():
                    with csv_path.open(encoding="utf-8-sig", newline="") as fh:
                        rows = list(csv.DictReader(fh))
                active, excluded = employee_filter.split_rows(rows, period)
                last_month = sum(1 for r in active if employee_filter.employee_status(r, period) == "last_month")
                months.append({
                    "period": period, "status": info.get("status"),
                    "rows": len(active) if csv_path.exists() else 0,
                    "last_month": last_month,
                    "excluded": len(excluded),
                    "excluded_total": len(employee_filter.configured_excluded_names()),
                    "reason": info.get("reason", ""),
                    "abnormal": len(info.get("abnormal_rows") or {}),
                    "leave_warnings": len(info.get("leave_warnings") or []),
                })
            return self.send_json({"months": months, "note": report.get("note", "")})
        if path == "/api/dingtalk/month":
            period = qs.get("period", [""])[0]
            if not re.match(r"^\d{4}-\d{2}$", period):
                return self.send_json({"error": "期间格式应为 YYYY-MM"}, 400)
            csv_path = STAGING / f"dingtalk_api_{period}.csv"
            if not csv_path.exists():
                return self.send_json({"error": f"{period} 无钉钉抓取数据"}, 404)
            with csv_path.open(encoding="utf-8-sig", newline="") as fh:
                all_rows = list(csv.DictReader(fh))
            rows, excluded = employee_filter.split_rows(all_rows, period)
            rows = attendance_override.apply(rows, period)
            # 当月新入职且未做特殊口径拍板的人员，标记为待会计单独确认
            roster = _read_json(STAGING / "dingtalk_roster.json") or {}
            pending_confirm = []
            for emp in roster.get("employees") or []:
                nm = str(emp.get("name") or "").strip()
                if str(emp.get("join_month") or "") == period and nm \
                        and not attendance_override.find(nm, period):
                    pending_confirm.append({
                        "name": nm,
                        "join_date": str(emp.get("join_date") or ""),
                        "reason": "签字版无对应记录，待会计在系统单独确认后纳入算薪",
                    })
            pending_names = {p["name"] for p in pending_confirm}
            for row in rows:
                if str(row.get("name") or "").strip() in pending_names:
                    row["_pending_confirm"] = True
            rows = employee_filter.annotate_rows(rows, period)
            last_month_count = sum(1 for r in rows if r["_employee_status"] == "last_month")
            overrides = attendance_override.summary(period)
            return self.send_json({
                "period": period, "rows": rows, "total": len(rows),
                "last_month_count": last_month_count,
                "excluded_count": len(excluded),
                "excluded_total": len(employee_filter.configured_excluded_names()),
                "overrides": overrides,
                "pending_confirm": pending_confirm,
                "note": "离职当月人员保留并标红，之后月份不再显示；人数为当月真实在职人数。特殊口径行已按财务拍板覆盖并标注，原始抓取值仍完整保留在 staging 文件，不作为未经确认的钉钉原始数据展示。",
            })
        if path == "/api/dingtalk/differences":
            period = qs.get("period", [""])[0]
            return self.send_json(dingtalk_differences(period))
        if path == "/api/payroll":
            if not user["permissions"].get("view_salary"):
                return self.send_json({"error": "当前角色无权查看人员工资"}, 403)
            period = (qs.get("period") or [""])[0].strip()
            if not period:
                periods = report_engine.payroll_periods()
                period = periods[-1] if periods else "2026-10"
            return self.send_json(report_engine.payroll_detail(period))
        if path == "/api/reports":
            periods = report_engine.available_periods()
            payroll = report_engine.payroll_periods()
            return self.send_json({
                "reports": [{
                    "name": k, "title": v["title"], "source": v["source"],
                    "period_basis": v["period_basis"], "note": v["note"],
                    "allowed": k != "salary" or bool(user["permissions"].get("view_salary")),
                    "converted": k in report_engine.CONVERTED_REPORTS,
                } for k, v in report_engine.REPORTS.items()],
                "periods": periods,
                "payroll_periods": payroll,
                "proposal_periods": report_engine.proposal_periods(),
                "cutover": report_engine.PROPOSAL_CUTOVER,
                "can_confirm_proposal": can_confirm_report_proposal(user),
                "default_period": payroll[-1] if payroll else (periods[-1] if periods else "2026-10"),
            })
        if path == "/api/report-proposals":
            period = (qs.get("period") or [report_engine.PROPOSAL_CUTOVER])[0]
            doc = report_proposal_engine.get(period)
            if not doc:
                return self.send_json({"period": period, "reports": {}, "summary": report_proposal_engine.status_summary()})
            reports = {}
            for kind, rec in (doc.get("reports") or {}).items():
                if kind == "salary" and not user["permissions"].get("view_salary"):
                    continue
                reports[kind] = {
                    "status": rec.get("status"), "columns": rec.get("columns"),
                    "rows": rec.get("rows"), "warnings": rec.get("warnings"),
                    "generated_at": rec.get("generated_at"),
                    "confirmed_by": rec.get("confirmed_by"), "confirmed_at": rec.get("confirmed_at"),
                    "reject_reason": rec.get("reject_reason"),
                    "overrides_applied": rec.get("overrides_applied"),
                    "history": rec.get("history") or [],
                }
            return self.send_json({"period": period, "rules_version": doc.get("rules_version"),
                                   "source_snapshot": doc.get("source_snapshot"),
                                   "reports": reports, "summary": report_proposal_engine.status_summary()})
        if path.startswith("/api/reports/"):
            rest = path[len("/api/reports/"):]
            export = rest.endswith("/export")
            if export:
                rest = rest[:-len("/export")]
            name = rest.strip("/")
            if name not in report_engine.REPORTS:
                return self.send_json({"error": "未知报表"}, 400)
            if name == "salary" and not user["permissions"].get("view_salary"):
                return self.send_json({"error": "当前角色无权查看工资表"}, 403)
            period = (qs.get("period") or ["2026-10"])[0]
            view = (qs.get("view") or ["auto"])[0]
            data = report_engine.build(name, period, view)
            if export:
                add_audit(state, "report_export", user["username"], f"{name}/{period}/{data.get('view')}")
                save_state(state)
                return self.send_csv(data)
            try:
                limit = min(int((qs.get("limit") or ["200"])[0]), 2000)
            except ValueError:
                limit = 200
            total = data["total"]
            data["display_count"] = min(limit, total)
            data["rows"] = data["rows"][:limit]
            return self.send_json(data)
        if path == "/api/audit":
            items = state["audit"]
            action_filter = (qs.get("action") or [""])[0]
            user_filter = (qs.get("user") or [""])[0]
            keyword = (qs.get("keyword") or [""])[0]
            if action_filter:
                items = [a for a in items if action_filter in a.get("action", "")]
            if user_filter:
                items = [a for a in items if a.get("user") == user_filter]
            if keyword:
                items = [a for a in items if keyword in (a.get("detail") or "")]
            total = len(items)
            try:
                limit = min(int((qs.get("limit") or ["200"])[0]), 2000)
            except ValueError:
                limit = 200
            return self.send_json({"items": items[-limit:], "total": total,
                                   "filters": {"action": action_filter, "user": user_filter,
                                               "keyword": keyword}})
        if path == "/api/period":
            config = json.loads(ROLES_FILE.read_text(encoding="utf-8"))
            sod = config.get("segregation_of_duties", {})
            periods = state.get("periods", {})
            available = report_engine.available_periods()
            rows = []
            for p in available:
                info = periods.get(p, {})
                rows.append({"period": p, "status": info.get("status", "open"),
                             "action": info.get("action"), "requested_by": info.get("requested_by"),
                             "requested_at": info.get("requested_at"),
                             "approved_by": info.get("approved_by"),
                             "approved_at": info.get("approved_at")})
            # 已手工登记但不在数据源期间的记录也保留
            for p, info in periods.items():
                if p not in available:
                    rows.append({"period": p, "status": info.get("status", "open"),
                                 "action": info.get("action"), "requested_by": info.get("requested_by"),
                                 "requested_at": info.get("requested_at"),
                                 "approved_by": info.get("approved_by"),
                                 "approved_at": info.get("approved_at")})
            return self.send_json({
                "periods": periods, "items": sorted(rows, key=lambda r: r["period"], reverse=True),
                "sod": sod,
                "permissions": {
                    "initiate": bool(user["permissions"].get("close_period")),
                    "approve_close": bool(user["permissions"].get("approve_close")),
                    "approve_reopen": bool(user["permissions"].get("approve_reopen")),
                },
            })
        if path == "/api/sod":
            config = json.loads(ROLES_FILE.read_text(encoding="utf-8"))
            return self.send_json(config.get("segregation_of_duties", {}))
        if path == "/api/roles/config":
            return self.send_json(json.loads(ROLES_FILE.read_text(encoding="utf-8")))
        if path == "/api/roles/requests":
            return self.send_json({"requests": state.get("role_change_requests", {})})
        if path == "/api/drafts":
            kind = (qs.get("kind") or ["approval"])[0]
            if kind not in DRAFT_FILES:
                return self.send_json({"error": "未知的草稿类型"}, 400)
            limit = min(int((qs.get("limit") or ["200"])[0]), 2000)
            status = (qs.get("status") or ["all"])[0]
            header, rows = read_csv(DRAFT_FILES[kind])
            items = with_status(rows, state, kind)
            # 各状态条数（筛选前统计）：让页面能直接显示「已确认 30」这类进度
            counts = {}
            for r in items:
                st = r.get("_status") or ""
                counts[st] = counts.get(st, 0) + 1
            if status != "all":
                items = [r for r in items if r["_status"] == status]
            total = len(items)
            return self.send_json({"kind": kind, "columns": header, "total": total,
                                   "counts": counts, "rows": items[:limit]})
        self.send_error(404)

    def do_POST(self):
        parsed = urlparse(self.path)
        length = int(self.headers.get("Content-Length") or 0)
        payload = json.loads(self.rfile.read(length).decode("utf-8")) if length else {}

        # 登录接口公开
        if parsed.path == "/api/login":
            username = (payload.get("username") or "").strip()
            password = payload.get("password") or ""
            found = find_user(username)
            if not found or not found.get("active", True) or not verify_password(found, password):
                return self.send_json({"error": "用户名或密码错误"}, 401)
            token = secrets.token_urlsafe(32)
            with LOCK:
                SESSIONS[token] = username
            save_sessions()
            state = load_state()
            add_audit(state, "login", username, "登录成功")
            save_state(state)
            return self.send_json({"token": token, "user": public_user(found)})

        user = self.auth_user()
        if not user:
            return self.send_json({"error": "未登录或会话已过期"}, 401)
        username = user["username"]
        state = load_state()

        # ---------- P0 改口径：系统试算单生成 / 人工兜底 / 会计确认 ----------
        if parsed.path.startswith("/api/report-proposals/"):
            action = parsed.path.rsplit("/", 1)[-1]
            period = str(payload.get("period") or "").strip()
            kind = str(payload.get("kind") or "").strip()
            note = str(payload.get("note") or "").strip()
            if action == "generate":
                if not can_confirm_report_proposal(user) and not user["permissions"].get("sync_data"):
                    return self.send_json({"error": "当前角色无试算单生成权限"}, 403)
                try:
                    doc = report_proposal_engine.generate(
                        period, [kind] if kind else None,
                        force=bool(payload.get("force")))
                except ValueError as ex:
                    return self.send_json({"error": str(ex)}, 400)
                add_audit(state, "report_proposal_generate", username,
                          f"{period} {kind or '全部'} 生成系统试算")
                save_state(state)
                return self.send_json({"ok": True, "period": period,
                                       "statuses": {k: v["status"] for k, v in doc["reports"].items()}})
            if not can_confirm_report_proposal(user):
                return self.send_json({"error": "仅会计或管理员可确认/退回系统试算单"}, 403)
            try:
                if action == "confirm":
                    rec = report_proposal_engine.confirm(period, kind, username, note)
                    add_audit(state, "report_proposal_confirm", username, f"{period}/{kind} {note}")
                elif action == "reject":
                    rec = report_proposal_engine.reject(period, kind, username, note)
                    add_audit(state, "report_proposal_reject", username, f"{period}/{kind} {note}")
                elif action == "override":
                    row_id = str(payload.get("row_id") or "").strip()
                    fields = dict(payload.get("fields") or {})
                    report_proposal_engine.set_override(period, kind, row_id, fields, username)
                    rec = report_proposal_engine.get(period)["reports"][kind]
                    add_audit(state, "report_proposal_override", username,
                              f"{period}/{kind}/{row_id} " + "、".join(f"{k}={v}" for k, v in fields.items()))
                else:
                    return self.send_json({"error": "未知操作"}, 404)
            except ValueError as ex:
                return self.send_json({"error": str(ex)}, 400)
            save_state(state)
            return self.send_json({"ok": True, "status": rec.get("status"),
                                   "confirmed_by": rec.get("confirmed_by"),
                                   "confirmed_at": rec.get("confirmed_at")})

        # ---------- 发票手工补录 / 修改 / 删除 ----------
        if parsed.path == "/api/invoice-manual/save":
            if not user["permissions"].get("create_entry"):
                return self.send_json({"error": "当前角色无录入权限"}, 403)
            values = dict(payload.get("values") or {})
            for key in ("记录ID", "关联CRM记录"):
                if key in payload:
                    values[key] = payload[key]
            ok, msg = invoice_manual_engine.save_manual(values, username)
            if not ok:
                return self.send_json({"error": msg}, 400)
            add_audit(state, "invoice_manual_save", username,
                      f"发票手工补录 {values.get('发票号', '')} 记录{values.get('记录ID', '新增')}")
            save_state(state)
            return self.send_json({"ok": True, "message": msg})
        if parsed.path == "/api/invoice-manual/delete":
            if not user["permissions"].get("create_entry"):
                return self.send_json({"error": "当前角色无录入权限"}, 403)
            record_id = (payload.get("记录ID") or payload.get("id") or "").strip()
            invoice_no = (payload.get("发票号") or "").strip()
            key = record_id or invoice_no
            if not invoice_manual_engine.delete_manual(key, username):
                return self.send_json({"error": "未找到该手工补录记录；同号多行请按记录ID删除"}, 404)
            add_audit(state, "invoice_manual_delete", username,
                      f"删除发票手工补录 记录{record_id or invoice_no}")
            save_state(state)
            return self.send_json({"ok": True})

        # ---------- 人员在职台账 ----------
        if parsed.path == "/api/ledger/confirm":
            if not user["permissions"].get("review_entry"):
                return self.send_json({"error": "当前角色无核对权限"}, 403)
            indices = payload.get("indices") or []
            result = ledger_engine.confirm_draft(indices, username)
            if not result.get("ok"):
                return self.send_json(result, 400)
            add_audit(state, "ledger_confirm", username, f"确认钉钉离职草稿 {result['added']}")
            save_state(state)
            return self.send_json(result)
        if parsed.path == "/api/ledger/dismiss":
            if not user["permissions"].get("review_entry"):
                return self.send_json({"error": "当前角色无核对权限"}, 403)
            result = ledger_engine.dismiss_draft(username)
            if not result.get("ok"):
                return self.send_json(result, 400)
            add_audit(state, "ledger_dismiss", username, "驳回钉钉离职草稿")
            save_state(state)
            return self.send_json(result)
        if parsed.path == "/api/ledger/upsert":
            result = ledger_engine.upsert_record(payload.get("values") or {}, username)
            if not result.get("ok"):
                return self.send_json(result, 400)
            add_audit(state, "ledger_upsert", username, f"维护台账 {result['name']}")
            save_state(state)
            return self.send_json(result)
        if parsed.path == "/api/ledger/delete":
            name = (payload.get("name") or "").strip()
            result = ledger_engine.delete_record(name, username)
            if not result.get("ok"):
                return self.send_json(result, 400)
            add_audit(state, "ledger_delete", username, f"删除台账 {name}")
            save_state(state)
            return self.send_json(result)

        # ---------- 录入单据：新增 / 编辑 / 删除 / 提交 ----------
        if parsed.path == "/api/entries/create":
            if not user["permissions"].get("create_entry"):
                return self.send_json({"error": "当前角色无录入权限"}, 403)
            kind = (payload.get("kind") or "").strip()
            values = payload.get("values") or {}
            entry, errs = entry_engine.create_entry(kind, values, username)
            if errs:
                return self.send_json({"error": "校验未通过", "errors": errs}, 400)
            add_audit(state, "entry_create", username, f"{kind} {entry['id']}")
            posting = None
            if entry["status"] == "approved":
                posting = posting_engine.post_approved_entries()
                add_audit(state, "entry_auto_approved", username,
                          f"{kind} {entry['id']} 出纳日记账自动入账")
            save_state(state)
            return self.send_json({"ok": True, "entry": entry, "posting": posting})
        if parsed.path == "/api/entries/batch":
            # 表格化批量录入：出纳日记账类保存后直接入账，其余类型仍为草稿
            if not user["permissions"].get("create_entry"):
                return self.send_json({"error": "当前角色无录入权限"}, 403)
            kind = (payload.get("kind") or "").strip()
            rows = payload.get("rows") or []
            manifest = entry_engine.load_manifest()
            if kind not in manifest:
                return self.send_json({"error": "未知数据类型"}, 400)
            if not isinstance(rows, list) or not rows:
                return self.send_json({"error": "没有可保存的数据行"}, 400)
            result = entry_engine.import_grid(kind, rows, username)
            posting = None
            if any(e["status"] == "approved" for e in result.get("entries", [])):
                posting = posting_engine.post_approved_entries()
                add_audit(state, "entry_grid_auto_approved", username,
                          f"{kind} 表格录入自动入账{result['created']}条")
            add_audit(state, "entry_grid_import", username,
                      f"{kind} 表格录入{result['created']}条 失败{result['failed']}条")
            save_state(state)
            return self.send_json({"ok": True, "result": result, "posting": posting})
        if parsed.path == "/api/entries/update":
            if not user["permissions"].get("create_entry"):
                return self.send_json({"error": "当前角色无录入权限"}, 403)
            eid = (payload.get("id") or "").strip()
            was_posted = bool((entry_engine.get_entry(eid) or {}).get("posted"))
            entry, errs = entry_engine.update_entry(eid, payload.get("values") or {}, username)
            if errs:
                return self.send_json({"error": "校验未通过", "errors": errs}, 400)
            posting = posting_engine.reindex() if was_posted else None
            add_audit(state, "entry_update", username,
                      f"{entry['kind']} {eid}" + ("，已重算关联数据" if posting else ""))
            save_state(state)
            return self.send_json({"ok": True, "entry": entry, "posting": posting})
        if parsed.path == "/api/entries/delete":
            eid = (payload.get("id") or "").strip()
            was_posted = bool((entry_engine.get_entry(eid) or {}).get("posted"))
            ok, msg = entry_engine.delete_entry(eid, username)
            if not ok:
                return self.send_json({"error": msg}, 400)
            posting = posting_engine.reindex() if was_posted else None
            add_audit(state, "entry_delete", username,
                      eid + ("，已重算关联数据" if posting else ""))
            save_state(state)
            return self.send_json({"ok": True, "posting": posting})
        if parsed.path == "/api/entries/submit":
            eid = (payload.get("id") or "").strip()
            entry, msg = entry_engine.submit_entry(eid, username)
            if not entry:
                return self.send_json({"error": msg}, 400)
            add_audit(state, "entry_submit", username, f"{entry['kind']} {eid}")
            save_state(state)
            return self.send_json({"ok": True, "entry": entry})
        if parsed.path == "/api/entries/upload":
            # 前端读 Excel -> base64 -> 后端 openpyxl 解析
            if not user["permissions"].get("create_entry"):
                return self.send_json({"error": "当前角色无录入权限"}, 403)
            import base64
            from openpyxl import load_workbook
            kind = (payload.get("kind") or "").strip()
            filename = (payload.get("filename") or "upload.xlsx").strip()
            content = payload.get("content_base64") or ""
            manifest = entry_engine.load_manifest()
            if kind not in manifest:
                return self.send_json({"error": "未知数据类型"}, 400)
            try:
                raw = base64.b64decode(content)
                UPLOAD_DIR = ROOT / "data" / "uploads"
                UPLOAD_DIR.mkdir(parents=True, exist_ok=True)
                safe = f"{datetime.now():%Y%m%d%H%M%S}-{kind}-{filename}"
                (UPLOAD_DIR / safe).write_bytes(raw)
                wb = load_workbook(io.BytesIO(raw), data_only=True)
                ws = wb["录入模板"] if "录入模板" in wb.sheetnames else wb.active
                rows = list(ws.iter_rows(values_only=True))
                header = [str(c).replace(" *", "").strip() if c is not None else "" for c in rows[0]]
                data_rows = []
                for r in rows[1:]:
                    if all(v is None or str(v).strip() == "" for v in r):
                        continue
                    data_rows.append({h: v for h, v in zip(header, r) if h})
                result = entry_engine.import_upload(kind, data_rows, username, filename)
            except Exception as ex:
                return self.send_json({"error": f"文件解析失败：{ex}"}, 400)
            posting = None
            if any(e["status"] == "approved" for e in result.get("entries", [])):
                posting = posting_engine.post_approved_entries()
                add_audit(state, "entry_upload_auto_approved", username,
                          f"{kind} 上传自动入账{result['created']}条")
            add_audit(state, "entry_upload", username,
                      f"{kind} 上传{result['created']}条 失败{result['failed']}条")
            save_state(state)
            return self.send_json({"ok": True, "result": result, "posting": posting})

        # ---------- 审批：核对通过/退回 + 独立批准 ----------
        if parsed.path == "/api/entries/review":
            if not user["permissions"].get("review_entry"):
                return self.send_json({"error": "当前角色无核对权限"}, 403)
            eid = (payload.get("id") or "").strip()
            decision = payload.get("decision", "approve")
            entry, msg = entry_engine.confirm_entry(eid, username, decision)
            if not entry:
                return self.send_json({"error": msg}, 400)
            posting = posting_engine.post_approved_entries() if entry["status"] == "approved" else None
            add_audit(state, "entry_review_" + decision, username,
                      f"{entry['kind']} {eid}" + ("，已过账" if posting else ""))
            save_state(state)
            return self.send_json({"ok": True, "entry": entry, "posting": posting})
        if parsed.path == "/api/entries/approve":
            need = "approve_close"  # 独立批准人权限；复核任一敏感批准权限即可
            if not any(user["permissions"].get(k) for k in
                       ("approve_close", "approve_reopen", "approve_rule_change", "approve_payroll")):
                return self.send_json({"error": "当前角色无批准权限"}, 403)
            eid = (payload.get("id") or "").strip()
            decision = payload.get("decision", "approve")
            entry, msg = entry_engine.approve_entry(eid, username, decision)
            if not entry:
                return self.send_json({"error": msg}, 400)
            posting = posting_engine.post_approved_entries() if entry["status"] == "approved" else None
            add_audit(state, "entry_approve_" + decision, username,
                      f"{entry['kind']} {eid}" + ("，已过账" if posting else ""))
            save_state(state)
            return self.send_json({"ok": True, "entry": entry, "posting": posting})

        if parsed.path == "/api/entries/post":
            if not (user["permissions"].get("review_entry") or user["permissions"].get("manage_users")):
                return self.send_json({"error": "当前角色无过账权限"}, 403)
            result = posting_engine.post_approved_entries()
            add_audit(state, "entry_post_to_report", username,
                      f"补跑过账 {result['posted_count']} 笔")
            save_state(state)
            return self.send_json({"ok": True, "result": result})

        if parsed.path == "/api/dingtalk/sync":
            # 2026-12-22：抓数权限独立为 sync_data（管理员 manage_users 仍兼容）。
            # 会计可在钉钉页自行抓取考勤，无需放开"管理用户"这类高权限。
            if not (user["permissions"].get("sync_data") or user["permissions"].get("manage_users")):
                return self.send_json({"error": "当前角色无抓数权限，请联系管理员开通"}, 403)
            import subprocess
            mode = (payload.get("mode") or "excel").strip()
            if mode not in ("excel", "api"):
                return self.send_json({"error": "同步模式仅支持 excel 或 api"}, 400)
            # 2026-12-22：与 CRM 一致，先 source 本地凭据再运行，确保钉钉环境变量可用。
            cred = ROOT / "config" / "sync_env.sh"
            args = [str(ROOT / "scripts" / "sync_dingtalk.py"), mode]
            apply_api = bool(payload.get("apply")) and mode == "api"
            if mode == "api":
                period = (payload.get("period") or "").strip()
                if period:
                    args.append(period)
                if apply_api:
                    args.append("--apply")
            run_args = " ".join('"' + a.replace('"', '') + '"' for a in args)
            cmd = f'set -a; . "{cred}"; set +a; exec "{sys.executable}" {run_args}'
            try:
                proc = subprocess.run(["/bin/bash", "-c", cmd], capture_output=True,
                                      text=True, timeout=180, cwd=str(ROOT))
            except subprocess.TimeoutExpired:
                return self.send_json({"error": "同步超时（180秒），请检查数据源"}, 504)
            log_path = STAGING / "dingtalk_sync_log.json"
            result = json.loads(log_path.read_text(encoding="utf-8")) if log_path.exists() else {}
            add_audit(state, "dingtalk_sync", username,
                      f"模式 {mode}，期间 {result.get('period') or '—'}，"
                      f"应用到正式 {result.get('applied_to_official')}，"
                      f"差异 {result.get('diff_count', 0)}，结果 {result.get('status')}")
            save_state(state)
            return self.send_json({"ok": proc.returncode == 0, "mode": mode,
                                   "result": result,
                                   "stderr": proc.stderr[-500:] if proc.returncode else ""},
                                  200 if proc.returncode == 0 else 500)

        if parsed.path == "/api/crm/sync":
            # 2026-12-22 新增：从 CRM 抓取 10 类实体到 data/staging（草稿区）。
            # 与钉钉同步同一权限位 sync_data；凭据仅从本地 config/sync_env.sh 读取，
            # 通过子进程环境变量传递，不写入代码、不返回前端。
            if not (user["permissions"].get("sync_data") or user["permissions"].get("manage_users")):
                return self.send_json({"error": "当前角色无抓数权限，请联系管理员开通"}, 403)
            import subprocess
            cred = ROOT / "config" / "sync_env.sh"
            script = ROOT / "scripts" / "import_crm.py"
            if not cred.exists():
                return self.send_json({"error": "CRM 凭据未配置（config/sync_env.sh 缺失）"}, 500)
            # source 凭据后运行脚本；shell 中不回显任何环境变量值。
            cmd = (f'set -a; . "{cred}"; set +a; '
                   f'exec "{sys.executable}" "{script}" >/dev/null 2>&1')
            try:
                # CRM 全量抓取约需 7-9 分钟，超时放宽到 10 分钟。
                proc = subprocess.run(["/bin/bash", "-c", cmd], capture_output=True,
                                      text=True, timeout=600, cwd=str(ROOT))
            except subprocess.TimeoutExpired:
                return self.send_json({"error": "同步超时（600秒），请检查 CRM 网络"}, 504)
            # 读取抓取报告，向前端返回各实体行数/错误摘要（不含凭据）。
            report_path = STAGING / "crm_import_report.json"
            report = {}
            if report_path.exists():
                try:
                    report = json.loads(report_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    report = {}
            entities = report.get("entities", {})
            summary = {k: ({"rows": v.get("rows", 0), "error": v.get("error")}
                           if isinstance(v, dict) else {"error": "结果异常"})
                       for k, v in entities.items()}
            add_audit(state, "crm_sync", username,
                      f"CRM 抓数 {len(summary)} 类实体，"
                      f"成功 {sum(1 for v in summary.values() if not v.get('error'))}，"
                      f"失败 {sum(1 for v in summary.values() if v.get('error'))}")
            save_state(state)
            return self.send_json({"ok": proc.returncode == 0, "summary": summary,
                                   "sync_started_at": report.get("sync_started_at"),
                                   "sync_finished_at": report.get("sync_finished_at")},
                                  200 if proc.returncode == 0 else 500)

        if parsed.path == "/api/logout":
            with LOCK:
                SESSIONS.pop(self.token(), None)
            save_sessions()
            add_audit(state, "logout", username, "退出登录")
            save_state(state)
            return self.send_json({"ok": True})

        if parsed.path == "/api/change-password":
            old = payload.get("old_password") or ""
            new = payload.get("new_password") or ""
            if len(new) < 6:
                return self.send_json({"error": "新密码至少 6 位"}, 400)
            raw = find_user(username)
            if not raw or not verify_password(raw, old):
                return self.send_json({"error": "原密码错误"}, 400)
            data = load_users()
            target = next((u for u in data["users"] if u["username"] == username), None)
            if not target:
                return self.send_json({"error": "账号不存在"}, 404)
            target["salt"] = secrets.token_hex(16)
            target["password_hash"] = hash_password(new, target["salt"])
            target["password_changed_at"] = datetime.now().isoformat(timespec="seconds")
            save_users(data)
            add_audit(state, "password_change", username, "修改本人密码")
            save_state(state)
            return self.send_json({"ok": True})

        if parsed.path == "/api/users":
            if not user["permissions"].get("manage_users"):
                return self.send_json({"error": "无用户管理权限"}, 403)
            data = load_users()
            users = data["users"]
            action = payload.get("action")
            target_name = (payload.get("username") or "").strip()
            if action in ("update", "toggle", "reset", "rename"):
                target = next((u for u in users if u["username"] == target_name), None)
                if not target:
                    return self.send_json({"error": "账号不存在"}, 404)
            if action == "create":
                role = payload.get("role")
                if role not in load_roles():
                    return self.send_json({"error": "角色不存在"}, 400)
                if not target_name or any(u["username"] == target_name for u in users):
                    return self.send_json({"error": "用户名缺失或已存在"}, 400)
                if not re.match(r"^[\u4e00-\u9fff\w.-]{2,32}$", target_name):
                    return self.send_json({"error": "登录名支持汉字、字母、数字、下划线、点、横线，长度2-32"}, 400)
                users.append(make_user(target_name, payload.get("display_name") or target_name,
                                       role, payload.get("password") or "Aidiya@2026"))
                detail = f"新建账号 {target_name}，角色 {role}"
            elif action == "update":
                role = payload.get("role")
                if role not in load_roles():
                    return self.send_json({"error": "角色不存在"}, 400)
                target["display_name"] = payload.get("display_name") or target["display_name"]
                target["role"] = role
                detail = f"修改账号 {target_name}，角色 {role}"
            elif action == "toggle":
                target["active"] = not target.get("active", True)
                detail = f"{'启用' if target['active'] else '停用'}账号 {target_name}"
            elif action == "reset":
                target["salt"] = secrets.token_hex(16)
                target["password_hash"] = hash_password(payload.get("password") or "Aidiya@2026", target["salt"])
                target["password_changed_at"] = datetime.now().isoformat(timespec="seconds")
                detail = f"重置账号 {target_name} 密码"
            elif action == "rename":
                new_name = (payload.get("new_username") or "").strip()
                if not new_name:
                    return self.send_json({"error": "新用户名不能为空"}, 400)
                if not re.match(r"^[\u4e00-\u9fff\w.-]{2,32}$", new_name):
                    return self.send_json({"error": "登录名支持汉字、字母、数字、下划线、点、横线，长度2-32"}, 400)
                if any(u["username"] == new_name for u in users):
                    return self.send_json({"error": "新用户名已存在"}, 400)
                if target_name == username:
                    return self.send_json({"error": "不能修改自己当前登录的用户名，请用其他管理员账号操作"}, 400)
                if target_name == "admin":
                    return self.send_json({"error": "禁止重命名内置 admin 账号（避免锁死系统）"}, 400)
                # 同步会话映射：被改名者的在线 token 继续有效
                with LOCK:
                    for tok, who in list(SESSIONS.items()):
                        if who == target_name:
                            SESSIONS[tok] = new_name
                save_sessions()
                target["username"] = new_name
                # 姓名列已取消，显示名始终跟随登录名
                target["display_name"] = new_name
                detail = f"账号 {target_name} 改名为 {new_name}"
            else:
                return self.send_json({"error": "未知的 action"}, 400)
            save_users(data)
            add_audit(state, "user_" + action, username, detail)
            save_state(state)
            return self.send_json({"ok": True, "detail": detail})

        if parsed.path == "/api/drafts/confirm":
            if not user["permissions"].get("confirm_draft"):
                add_audit(state, "denied", username, "只读角色尝试核对草稿")
                save_state(state)
                return self.send_json({"error": "当前角色为只读，不能核对草稿"}, 403)
            key = payload.get("key", "")
            action = payload.get("action", "confirm")
            if not key:
                return self.send_json({"error": "缺少 key"}, 400)
            if action == "confirm":
                state["confirmed"][key] = datetime.now().isoformat(timespec="seconds")
                state["rejected"].pop(key, None)
            elif action == "reject":
                state["rejected"][key] = datetime.now().isoformat(timespec="seconds")
                state["confirmed"].pop(key, None)
            else:
                return self.send_json({"error": "未知的 action"}, 400)
            add_audit(state, "draft_" + action, username, key)
            save_state(state)
            return self.send_json({"ok": True, "key": key, "action": action})

        if parsed.path in ("/api/period/request", "/api/period/approve"):
            period = (payload.get("period") or "").strip()
            action = payload.get("action", "close")  # close / reopen
            if not period:
                return self.send_json({"error": "缺少期间"}, 400)
            periods = state.setdefault("periods", {})
            if parsed.path == "/api/period/request":
                if not user["permissions"].get("close_period"):
                    return self.send_json({"error": "无发起关账权限"}, 403)
                periods[period] = {"status": "pending_approval", "action": action,
                                   "requested_by": username,
                                   "requested_at": datetime.now().isoformat(timespec="seconds")}
                add_audit(state, "period_request", username, f"{period} {action} 待批准")
                save_state(state)
                return self.send_json({"ok": True, "status": "pending_approval"})
            # approve / reject：仅独立批准人
            current = periods.get(period, {})
            if current.get("status") != "pending_approval":
                return self.send_json({"error": "该期间无待批准请求"}, 400)
            if current.get("requested_by") == username:
                return self.send_json({"error": "不可批准自己发起的关账"}, 400)
            # 动作以服务端存储值为准，避免前端篡改 close/reopen
            saved_action = current.get("action") or "close"
            need = "approve_close" if saved_action == "close" else "approve_reopen"
            if not user["permissions"].get(need):
                return self.send_json({"error": "无批准权限，需独立批准人"}, 403)
            decision = payload.get("decision", "approve")
            if decision == "reject":
                periods[period] = {"status": "rejected", "action": saved_action,
                                   "requested_by": current.get("requested_by"),
                                   "requested_at": current.get("requested_at"),
                                   "approved_by": username,
                                   "decided_at": datetime.now().isoformat(timespec="seconds")}
                add_audit(state, "period_rejected", username,
                          f"{period} {saved_action} 被驳回（发起人 {current.get('requested_by')}）")
                save_state(state)
                return self.send_json({"ok": True, "status": "rejected"})
            periods[period] = {"status": "closed" if saved_action == "close" else "open",
                               "action": saved_action, "requested_by": current.get("requested_by"),
                               "requested_at": current.get("requested_at"),
                               "approved_by": username,
                               "approved_at": datetime.now().isoformat(timespec="seconds")}
            add_audit(state, "period_" + ("closed" if saved_action == "close" else "reopened"),
                      username, f"{period} 由 {current.get('requested_by')} 发起")
            save_state(state)
            return self.send_json({"ok": True, "status": periods[period]["status"]})

        if parsed.path in ("/api/roles/config/request", "/api/roles/config/update",
                           "/api/roles/config/approve"):
            # 2026-12-01 用户指示：角色权限由系统管理员直接修改生效，不再经独立批准人
            if not user["permissions"].get("manage_users"):
                return self.send_json({"error": "无用户管理权限"}, 403)
            if parsed.path == "/api/roles/config/approve":
                return self.send_json({"error": "角色权限变更已由管理员直接生效，无需独立批准人"}, 400)
            config = json.loads(ROLES_FILE.read_text(encoding="utf-8"))
            role = (payload.get("role") or "").strip()
            changes = payload.get("changes") or {}
            if role not in config["roles"]:
                return self.send_json({"error": "角色不存在"}, 400)
            if not isinstance(changes, dict) or not changes:
                return self.send_json({"error": "缺少变更内容"}, 400)
            allowed = {"tabs", "permissions"}
            if set(changes) - allowed:
                return self.send_json({"error": "仅可修改 tabs 与 permissions"}, 400)
            if not isinstance(changes.get("tabs", []), list) or not isinstance(changes.get("permissions", {}), dict):
                return self.send_json({"error": "tabs 须为数组、permissions 须为对象"}, 400)
            for key, value in changes.items():
                config["roles"][role][key] = value
            config["version"] = "2026-12-01-admin-" + datetime.now().strftime("%H%M%S")
            ROLES_FILE.write_text(json.dumps(config, ensure_ascii=False, indent=2), encoding="utf-8")
            detail = f"{config['roles'][role]['name']} 权限变更直接生效："
            if "tabs" in changes:
                detail += "可见页面=" + "、".join(changes["tabs"]) + "；"
            if "permissions" in changes:
                detail += "操作权限=" + "、".join(
                    f"{k}={'开' if v else '关'}" for k, v in changes["permissions"].items())
            add_audit(state, "role_change_applied", username, detail)
            save_state(state)
            return self.send_json({"ok": True, "status": "applied", "role": role,
                                   "version": config["version"]})

        if parsed.path == "/api/reset":
            if not user["permissions"].get("manage_users"):
                return self.send_json({"error": "无重置权限"}, 403)
            save_state({"confirmed": {}, "rejected": {}, "audit": [], "periods": {},
                        "role_change_requests": {}})
            return self.send_json({"ok": True})
        self.send_error(404)


def main() -> int:
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8765
    # 默认监听所有网卡，供局域网同事访问；如需仅本机可访问，设 FINANCE_HOST=127.0.0.1
    host = os.environ.get("FINANCE_HOST", "0.0.0.0")
    server = ThreadingHTTPServer((host, port), Handler)
    print(f"财务经营系统已启动：http://{host}:{port}", flush=True)
    if host == "0.0.0.0":
        try:
            import socket
            lan_ip = socket.gethostbyname(socket.gethostname())
            print(f"局域网访问地址：http://{lan_ip}:{port}", flush=True)
        except Exception:
            pass
    print(f"规则包：{RULES['version']}；账号：{USERS_FILE.name}；角色：{ROLES_FILE.name}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\n已停止", flush=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
