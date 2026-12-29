#!/usr/bin/env python3
"""月度报表聚合引擎：财务报表 / 经营情况 / 项目经营 / 销售提成绩效 / 工资表。

数据源全部来自 data/staging 下已导入的真实工作表（只读），
不读取草稿状态、不回写源文件。金额统一去除千分位逗号后计算。
"""
from __future__ import annotations

import csv
import json
import re
from collections import defaultdict
from pathlib import Path

from engine import report_proposal_engine as proposal_engine
from engine.attendance_engine import calculate as calc_attendance
from engine.attendance_override import apply as apply_attendance_override
from engine.commission_engine import outdoor_commission
from engine.employee_filter import active_rows, employee_status
from engine.posting_engine import combined_rows, derived_count
from engine.rules_loader import load_rules
from engine.salary_engine import daily_wage, recalculate as recalc_salary

ROOT = Path(__file__).resolve().parent.parent
STAGING = ROOT / "data" / "staging"
RULES = load_rules()

# P0 改口径：2026-10-01 起三张报表由 CRM + 钉钉自动生成，经会计确认后作为最终结果
PROPOSAL_CUTOVER = proposal_engine.CUTOVER
CONVERTED_REPORTS = ("project", "commission", "salary")
PROPOSAL_SOURCE = {
    "project": "系统生成（CRM 销售合同/媒体合同/媒体付款/费用/回款计划/回款记录 + 项目主数据）",
    "commission": "系统生成（CRM 项目经营 × config/rules.json 提成规则 + 签字表并行对照）",
    "salary": "系统生成（钉钉考勤 + 薪资基准 + CRM 提成试算 + 签字表并行对照）",
}

REPORTS = {
    "financial": {
        "title": "财务报表",
        "source": "内账经营情况表（ledger.csv）+ 系统录入已过账流水",
        "period_basis": "流水日期前 7 位",
        "note": "按公司 / 科目分类 / 科目汇总当月收入、支出与净额；含合计行；系统录入单据批准即并入。",
    },
    "operation": {
        "title": "经营情况",
        "source": "合同大表（合同项目明细表 + AI 明细表框架）",
        "period_basis": "合同所属年份=2026 且合同收到月份按「合同X月回」解析；AI 另限核算类型=框架；应收应付取原合同表两列余额，与执行月份无关",
        "note": "合同数量按 2026-12-04 定稿口径：户外取「合同项目明细表」，AI 取「合同项目明细表 (AI)」且核算类型=框架；不再按项目完成月份统计，也不再补录线上业务汇总。收入=合同额、支出=合同成本、经营净额=毛利；应收/应付直接汇总原合同表「未回款」「未付款」两列时点余额（2026-12-08 口径），与执行月份无关。",
    },
    "project": {
        "title": "项目经营",
        "source": "合同大表（含线上业务汇总补录）+ 执行台账（AI / 户外 / 线上）+ 系统录入已过账数据",
        "period_basis": "合同完成月份前 7 位；线上补录按合同日期归集",
        "note": "按项目列示合同额、回款、应收、成本、毛利与执行完成状态；线上合同从《艾迪亚2026年业务情况汇总》线上 sheet 补入，按合同日期归集。",
    },
    "commission": {
        "title": "销售提成绩效",
        "source": "三业务线 1–9 月签字确认表 + 户外 10 月阶梯明细表",
        "period_basis": "源表文件名中的年月",
        "note": "1–9 月按签字确认表实际绩效/提成列示；10 月户外阶梯表保留 6%+2% 规则试算对账。",
    },
    "salary": {
        "title": "结合考勤的工资表",
        "source": "工资表（签字）+ 考勤汇总 + 系统录入已过账数据",
        "period_basis": "源表文件名中的年月",
        "note": "按原表列口径复算应发 / 申报 / 实发，保留原列不重新映射；仅影子口径，非正式发薪依据。",
    },
}


def _load(name: str) -> list[dict]:
    """原始导入数据 + 系统录入已过账数据（同键覆盖，避免重复计数）。"""
    return combined_rows(name)


def _raw(name: str) -> list[dict]:
    """只读原始 staging CSV，不合并已过账派生数据。"""
    path = STAGING / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _online_contract_rows() -> list[dict]:
    """《艾迪亚2026年业务情况汇总.xlsx》线上 sheet 补录的合同，按合同日期归集。"""
    return _raw("contract_online_summary.csv")


def _received_contract_rows() -> list[dict]:
    """按 2026-12-04 新规则导入的合同：合同所属年份 + 合同收到月份 + AI 框架限定。"""
    return _raw("contract_received.csv")


def _num(v) -> float:
    try:
        return float(str(v or "").replace(",", "").replace("¥", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0


def _money(v) -> float:
    return round(v + 1e-9, 2)


def _source_month(ref: str, row: dict | None = None) -> str:
    """优先取派生行的 period 字段，否则从源文件名提取 2026-10。"""
    period = str((row or {}).get("period") or "")[:7]
    if re.match(r"^\d{4}-\d{2}$", period):
        return period
    m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月", ref or "")
    return f"{m.group(1)}-{int(m.group(2)):02d}" if m else ""


def available_periods() -> list[str]:
    months: set[str] = set()
    for r in _load("ledger.csv"):
        p = (r.get("period") or "")[:7]
        if re.match(r"^\d{4}-\d{2}$", p):
            months.add(p)
    for r in _load("contract.csv"):
        p = (r.get("completed_month") or "")[:7]
        if re.match(r"^\d{4}-\d{2}$", p):
            months.add(p)
    for name in ("salary_legacy.csv", "commission_legacy.csv"):
        for r in _load(name):
            p = _source_month(r.get("source_ref") or "", r)
            if p:
                months.add(p)
    for item in proposal_engine.status_summary():
        months.add(item["period"])
    return sorted(months)


def proposal_periods() -> list[str]:
    return [i["period"] for i in proposal_engine.status_summary()]


def payroll_periods() -> list[str]:
    """人员工资可选期间：覆盖所有有数据的月份，一直到最新月份。"""
    return available_periods()


def _empty(name: str, period: str, reason: str) -> dict:
    meta = REPORTS[name]
    return {"name": name, "title": meta["title"], "period": period,
            "columns": [], "rows": [], "total": 0, "source": meta["source"],
            "note": meta["note"], "warnings": [reason]}


def _financial(period: str) -> dict:
    agg: dict[tuple[str, str, str], dict] = defaultdict(
        lambda: {"income": 0.0, "expense": 0.0, "count": 0})
    matched = 0
    for r in _load("ledger.csv"):
        if (r.get("period") or "")[:7] != period:
            continue
        matched += 1
        key = ((r.get("company") or "未标注").strip(),
               (r.get("dept_category") or "未标注").strip(),
               (r.get("subject") or "未标注").strip())
        b = agg[key]
        b["income"] += _num(r.get("income"))
        b["expense"] += _num(r.get("expense"))
        b["count"] += 1

    rows = []
    for (company, category, subject), b in sorted(agg.items()):
        rows.append([company, category, subject, _money(b["income"]), _money(b["expense"]),
                     _money(b["income"] - b["expense"]), b["count"]])
    rows.sort(key=lambda x: (-x[3] - x[4], x[0], x[1], x[2]))
    income = _money(sum(b["income"] for b in agg.values()))
    expense = _money(sum(b["expense"] for b in agg.values()))
    rows.append(["合计", "—", "—", income, expense, _money(income - expense), matched])

    warnings = []
    if matched == 0:
        warnings.append(f"{period} 无内账流水记录；请先在 CRM / 内账中确认该期间数据已同步")
    posted = derived_count("ledger.csv")
    if posted:
        warnings.append(f"含系统录入已过账流水 {posted} 行（审批通过即入账，原始导入文件未改动）")
    warnings.append("银行流水银行账户、公司、交易对方字段尚未补录，科目分类为现有导出字段")
    return {"columns": ["公司", "科目分类", "科目", "收入", "支出", "净额", "笔数"],
            "rows": rows, "total": len(rows), "warnings": warnings}


def _operation(period: str) -> dict:
    year = period[:4]
    # 2026-12-04 用户拍板：合同数量按「合同所属年份 + 合同收到月份」筛选。
    # 户外 = 合同项目明细表；AI = 合同项目明细表 (AI) 且核算类型=框架。
    # 不再使用「项目完成月份」，也不再补录线上业务汇总（线上合同已含在合同项目明细表）。
    # 收入=合同额、支出=合同成本、净额=毛利；应收应付仍按原口径取未回款/未付款列。
    monthly: dict[str, dict] = defaultdict(
        lambda: {"income": 0.0, "expense": 0.0, "net": 0.0,
                 "count": 0, "party_b": 0, "amount": 0.0})
    for r in _received_contract_rows():
        p = (r.get("contract_received_month") or "")[:7]
        if not p.startswith(year + "-"):
            continue
        if any(w in (r.get("project_status") or "") for w in ("已取消", "已拒绝", "终止")):
            continue
        amount = _num(r.get("total_amount"))
        cost = _num(r.get("cost_total"))
        gross_raw = r.get("gross_profit")
        gross = _num(gross_raw)
        net = gross if str(gross_raw or "").strip() and abs(gross) > 1e-9 else amount - cost
        b = monthly[p]
        b["income"] += amount
        b["expense"] += cost
        b["net"] += net
        b["count"] += 1
        b["amount"] += amount
        # 乙方合同：同一批合同中存在供应商成本合同的行（成本方有效或成本金额>0）
        vendor = str(r.get("cost_vendor") or "").strip()
        if cost > 0 or (vendor and vendor != "-"):
            b["party_b"] += 1

    def totals(months: list[str]) -> dict:
        inc = sum(monthly[m]["income"] for m in months)
        exp = sum(monthly[m]["expense"] for m in months)
        net = sum(monthly[m]["net"] for m in months)
        cnt = sum(monthly[m]["count"] for m in months)
        party_b = sum(monthly[m]["party_b"] for m in months)
        amt = sum(monthly[m]["amount"] for m in months)
        return {"income": _money(inc), "expense": _money(exp), "net": _money(net),
                "count": cnt, "party_b": party_b, "amount": _money(amt)}

    # 应收/应付：2026-12-08 用户拍板，直接汇总原合同表「未回款」「未付款」两列时点余额，
    # 与执行月份无关，不再拆分当月/累计，也不叠加年份、坏账、AI sheet 等过滤。
    from engine.dashboard_engine import raw_arap_totals
    arap_raw = raw_arap_totals()

    cur = totals([period]) if period in monthly else None
    ytd = totals(sorted(m for m in monthly if m <= period))
    rows = []
    if cur:
        rows.append(["当月", period, cur["income"], cur["expense"], cur["net"],
                     arap_raw["ar"], arap_raw["ap"],
                     cur["count"], cur["party_b"], cur["amount"],
                     "合同所属年份+合同收到月份；应收应付取原合同表两列余额，与执行月份无关"])
    rows.append(["年度累计", f"{year}-01..{period}", ytd["income"], ytd["expense"], ytd["net"],
                 arap_raw["ar"], arap_raw["ap"],
                 ytd["count"], ytd["party_b"], ytd["amount"],
                 "本年合同收到月份累计；应收应付为原合同表两列余额，与执行月份无关"])
    warnings = []
    warnings.append("本表仅取合同大表原始文件，不含内账经营情况表流水及系统录入单据")
    warnings.append("合同数量口径（2026-12-04 定稿）：合同所属年份="
                    f"{year}、合同收到月份按「合同X月回」解析；户外取「合同项目明细表」，"
                    "AI 取「合同项目明细表 (AI)」且核算类型=框架；不再按项目完成月份统计")
    warnings.append("线上业务汇总不再补录：线上合同已包含在合同项目明细表，避免重复计数")
    warnings.append("合同数量自 2026-12-04 拆为甲方合同数（客户收入合同笔数）与乙方合同数（同一批合同中有成本方或成本金额的笔数）")
    warnings.append("收入=合同额、支出=合同成本、经营净额=毛利（原表毛利为空时按合同额−成本计算）")
    if not cur:
        warnings.append(f"{period} 无合同收到月份落在该月的合同")
    warnings.append(f"应收/应付直接取合同大表「未回款」「未付款」两列时点余额："
                    f"应收 ¥{arap_raw['ar']:,.2f}（{arap_raw['ar_count']} 笔）、"
                    f"应付 ¥{arap_raw['ap']:,.2f}（{arap_raw['ap_count']} 笔）；"
                    "与执行月份无关，不按当月/累计拆分，也不做年份、坏账、AI sheet 等过滤，与原始表对平")
    return {"columns": ["范围", "期间", "收入", "支出", "经营净额", "应收（未回款）", "应付（未付款）",
                        "甲方合同数", "乙方合同数", "合同金额", "备注"],
            "rows": rows, "total": len(rows), "warnings": warnings}


def load_project_rule() -> dict:
    """项目经营汇总与补充协议归并规则。"""
    path = ROOT / "config" / "project_report_rule.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"merge_suffixes": ["补充协议"]}


def canonical_project_name(name: str, rule: dict | None = None) -> str:
    """把「XX补充协议」归并为「XX」，保留原始项目名用于源定位。"""
    rule = rule if rule is not None else load_project_rule()
    raw = (name or "").strip()
    for suffix in rule.get("merge_suffixes") or []:
        s = str(suffix).strip()
        if s and raw.endswith(s):
            merged = raw[:-len(s)].strip(" -—－")
            return merged or raw
    return raw


def _project(period: str) -> dict:
    project_rule = load_project_rule()
    exec_status: dict[str, str] = {}
    files = {"AI": "exec_ai.csv", "户外": "exec_outdoor.csv", "线上": "exec_online.csv"}
    for biz, filename in files.items():
        for r in _load(filename):
            key = (r.get("CRM确认单项目名称") or r.get("项目") or "").strip()
            if not key:
                continue
            state = (r.get("是否完成") or r.get("发布情况") or "").strip()
            if state:
                exec_status.setdefault(key, f"{biz}：{state}")

    rows = []
    matched = 0
    # 2026-12-04 修正：原表同一项目会拆成「收入行」和「成本行」，逐行显示会让收入行成本为 0。
    # 项目经营按项目汇总，把合同额、回款、应收、未收和成本归集到同一项目后再显示。
    groups: dict[tuple, dict] = {}
    for r in _load("contract.csv") + _online_contract_rows():
        if (r.get("completed_month") or "")[:7] != period:
            continue
        matched += 1
        raw_name = (r.get("project_name") or "").strip()
        name = canonical_project_name(raw_name, project_rule)
        sales = (r.get("sales") or "未标注").strip()
        region = (r.get("region") or "").strip()
        gkey = (name, sales, region)
        ref = r.get("source_ref") or ""
        locator = ref.split("::")[-1] if "::" in ref else ref
        g = groups.get(gkey)
        if g is None:
            g = {
                "locator": locator, "name": name, "sales": sales,
                "contract_type": (r.get("contract_type") or "").strip(),
                "project_status": (r.get("project_status") or "").strip(),
                "total": 0.0, "received": 0.0, "receivable": 0.0,
                "unpaid": 0.0, "cost": 0.0, "n": 0, "supplements": [],
            }
            groups[gkey] = g
        if raw_name != name and raw_name not in g["supplements"]:
            g["supplements"].append(raw_name)
        g["n"] += 1
        g["total"] += _num(r.get("total_amount"))
        g["cost"] += _num(r.get("cost_total"))
        g["received"] += _num(r.get("received"))
        g["receivable"] += _num(r.get("receivable"))
        g["unpaid"] += _num(r.get("unpaid"))
        if not g["contract_type"] and r.get("contract_type"):
            g["contract_type"] = str(r.get("contract_type")).strip()
    for g in groups.values():
        name = g["name"]
        key = next((v for k, v in exec_status.items() if k and (k in name or name in k)), "")
        total, cost = g["total"], g["cost"]
        gp = total - cost
        locator = g["locator"] + (f" 等{g['n']}行" if g["n"] > 1 else "")
        if g["supplements"]:
            locator += "（含" + "、".join(g["supplements"]) + "）"
        rows.append([
            locator, name, g["sales"], g["contract_type"], g["project_status"],
            _money(total), _money(g["received"]), _money(g["receivable"]),
            _money(g["unpaid"]), _money(cost), _money(gp),
            f"{(gp / total * 100):.2f}%" if total else "—", key or "未匹配执行台账",
        ])
    rows.sort(key=lambda x: -x[5])
    warnings = []
    posted = derived_count("contract.csv") + sum(derived_count(f"exec_{b}.csv") for b in ("ai", "outdoor", "online"))
    if posted:
        warnings.append(f"含系统录入已过账合同/执行记录 {posted} 行")
    if matched == 0:
        warnings.append(f"{period} 无完成月份落在该月的合同；项目经营表为空")
    online_count = sum(1 for r in _online_contract_rows()
                       if (r.get("completed_month") or "")[:7] == period)
    if online_count:
        warnings.append(f"含线上业务汇总补录合同 {online_count} 笔（按合同日期归集）")
    warnings.append("同一项目的收入行与成本行已按项目名+销售+项目区域汇总，避免收入行成本显示为 0")
    merged = [s for g in groups.values() for s in g["supplements"]]
    if merged:
        warnings.append("补充协议已归并为同一主项目：" + "、".join(sorted(set(merged)))
                        + "；成本仍按原始行逐行累加一次，不重复计算")
    warnings.append("线上执行台账仅 1 条，未匹配项目需人工核对；执行状态按项目名包含关系匹配")
    return {"columns": ["来源定位", "项目名称", "销售", "合同类型", "状态", "合同额", "已回款",
                        "应收", "未收", "成本", "毛利", "毛利率", "执行状态"],
            "rows": rows, "total": len(rows), "warnings": warnings}


def _commission(period: str) -> dict:
    """销售提成绩效：1–9 月按签字确认表实际数列示；10 月户外阶梯表做规则对账。"""
    cols = ["业务线", "销售", "期间", "合同额", "成本", "毛利", "绩效工资",
            "签字确认提成", "基础6%", "加计2%", "旧表M列", "系统试算", "差额",
            "规则模式", "在职状态"]
    rows = []
    matched = 0
    for r in active_rows(_load("commission_legacy.csv"), period):
        if _source_month(r.get("source_ref") or "", r) != period:
            continue
        matched += 1
        status = "离职" if employee_status(r, period) == "last_month" else "在职"
        mode = str(r.get("rule_mode") or "").strip()
        base = r.get("biz_line") or "—"
        sales = (r.get("sales") or "").strip()
        gp = _num(r.get("gross_profit"))
        perf = _num(r.get("perf_pay"))
        actual = _num(r.get("comm_actual"))
        if "阶梯" in mode:
            calc = outdoor_commission(gp, RULES)
            legacy_base = _num(r.get("base_commission"))
            legacy_add = _num(r.get("tier2_commission"))
            legacy_final = _num(r.get("final_commission"))
            sys_val = calc["total_commission"]
            rows.append([base, sales, period, _money(_num(r.get("contract_amount"))),
                         _money(_num(r.get("cost_amount"))), _money(gp), "",
                         _money(legacy_base + legacy_add), _money(legacy_base),
                         _money(legacy_add), _money(legacy_final), _money(sys_val),
                         _money(sys_val - legacy_base - legacy_add), mode, status])
        else:
            # 确认表实际数：不做阶梯公式推算，差额列留空，避免误导
            rows.append([base, sales, period, _money(_num(r.get("contract_amount"))),
                         _money(_num(r.get("cost_amount"))), _money(gp), _money(perf),
                         _money(actual), "", "", "", "", "", mode or "确认表实际数", status])
    # 同业务线、同期间按提成金额降序
    rows.sort(key=lambda x: (-_num(x[7]), x[0]))
    warnings = []
    if matched == 0:
        warnings.append(f"{period} 无对应提成确认表")
    if any("阶梯" in str(r[13]) for r in rows):
        warnings.append("10 月户外阶梯表：旧表 M 列只显示加计部分；系统合计 = 基础 6% + 加计 2% + 超 200 万部分 10%")
    else:
        warnings.append(f"{period} 为签字确认表实际数，直接列示绩效工资与实发提成，不做阶梯公式推算")
    return {"columns": cols, "rows": rows, "total": len(rows), "warnings": warnings}


def _salary(period: str) -> dict:
    rows = []
    matched = 0
    gate = RULES.get("unconfirmed_parameters", {})
    pending = [i for i in gate.get("items", []) if i.get("status") == "pending"]
    all_salary = _load("salary_legacy.csv")
    salary_rows = active_rows(all_salary, period)
    excluded_names = sorted({str(r.get("name") or "").strip() for r in all_salary
                             if employee_status(r, period) == "inactive"})
    last_month_names = sorted({str(r.get("name") or "").strip() for r in salary_rows
                               if employee_status(r, period) == "last_month"})
    for r in salary_rows:
        if _source_month(r.get("source_ref") or "", r) != period:
            continue
        matched += 1
        s = recalc_salary(r, RULES)
        from_entry = r.get("source_kind") == "工资表"
        if from_entry:
            # 方案 A：系统录入的工资按申报/实发数直接采用，考勤与提成仅作核对提示
            for key, src, diff_key, legacy in (
                ("expected_gross", "gross_pay", "gross_diff", "legacy_gross"),
                ("declared_wage", "declared_wage", "declared_diff", "legacy_declared"),
                ("net_pay", "net_pay", "net_diff", "legacy_net"),
            ):
                s[key] = _num(r.get(src))
                s[diff_key] = round(s[key] - s[legacy], 2)
        rows.append([
            s["name"], s["company"], s["monthly_wage"], s["daily_wage"],
            s["expected_gross"], s["legacy_gross"], s["gross_diff"],
            s["declared_wage"], s["legacy_declared"], s["declared_diff"],
            s["net_pay"], s["legacy_net"], s["net_diff"],
            "系统录入：按申报/实发数直接采用（方案A）" if from_entry else
            ("原表列口径保持原样，未重新映射" if abs(s["gross_diff"]) > 0.01 else "复算一致"),
            "离职" if employee_status(r, period) == "last_month" else "在职",
        ])
    warnings = []
    posted = derived_count("salary_legacy.csv")
    if excluded_names:
        warnings.append("已超过最后在职月份、不再计入工资表：" + "、".join(excluded_names))
    if last_month_names:
        warnings.append("离职当月人员仍计入工资核算并标红：" + "、".join(last_month_names))
    if posted:
        warnings.append(f"含系统录入已过账工资记录 {posted} 行（按姓名覆盖同月签字表）")
    if matched == 0:
        warnings.append(f"{period} 无对应工资表；当前仅导入 2026-10 签字工资表")
    if pending:
        warnings.append("病假最低工资等参数尚未确认，本表仅作影子试算，不得作为正式发薪依据："
                        + "；".join(i.get("impact", "") for i in pending))
    warnings.append("应发合计 = 当月工资 + 全勤奖 − 缺勤 − 病假 − 迟到 + 补助；个税采用原表实际数，系统不自算")
    return {"columns": ["姓名", "公司", "当月工资", "日薪", "系统应发", "工资表应发", "应发差额",
                        "系统申报工资", "工资表申报工资", "申报差额", "系统实发", "工资表实发",
                        "实发差额", "备注", "在职状态"],
            "rows": rows, "total": len(rows), "warnings": warnings}


def payroll_detail(period: str) -> dict:
    """人员工资独立页：工资复算 + 考勤扣款 + 提成，三项同源同期一次返回。

    工资口径：已确认期间显示会计确认的最终工资；未确认期间显示系统计算的工资（待确认）；
    切换点前或无系统试算单的期间沿用线下签字工资表。
    """
    if not re.match(r"^\d{4}-\d{2}$", period or ""):
        return {"error": "期间格式应为 YYYY-MM，例如 2026-12", "period": period or ""}
    prop = proposal_engine.get(period)
    rec = ((prop.get("reports") or {}).get("salary") if prop else None) or {}
    if rec.get("rows") and rec.get("columns"):
        salary_columns = rec["columns"]
        salary_rows = [list(r) for r in rec["rows"]]
        salary_warnings = list(rec.get("warnings") or [])
        if rec.get("status") == "confirmed":
            salary_status = "confirmed"
            salary_label = "最终工资（会计已确认）"
            salary_note = (f"会计 {rec.get('confirmed_by') or ''} 于 {rec.get('confirmed_at') or ''} "
                           "确认的最终工资；由 CRM + 钉钉按定稿规则生成，人工兜底值已应用")
        else:
            salary_status = "pending"
            salary_label = "系统计算工资（待确认）"
            salary_note = "系统按 CRM + 钉钉自动计算的工资，尚未经会计确认，不得作为正式发薪依据"
        salary_confirmed_by = rec.get("confirmed_by") or ""
        salary_confirmed_at = rec.get("confirmed_at") or ""
    else:
        salary = _salary(period)
        salary_columns = salary["columns"]
        salary_rows = salary["rows"]
        salary_warnings = list(salary.get("warnings") or [])
        salary_status = "legacy"
        salary_label = "签字工资表（线下源）"
        salary_note = "该期间尚无系统试算单，显示签字工资表复算结果"
        salary_confirmed_by = ""
        salary_confirmed_at = ""
    attendance_rows = []
    salary_by_name = {r.get("name", "").strip(): r
                      for r in active_rows(_load("salary_legacy.csv"), period)}
    month_no = period.split("-")[-1].lstrip("0")
    for p in apply_attendance_override(active_rows(_load("att_signed.csv"), period), period):
        ref = p.get("source_ref") or ""
        if month_no and f"{int(month_no)}月份" not in ref:
            continue
        sal = salary_by_name.get((p.get("name") or "").strip())
        dw = daily_wage(sal.get("monthly_wage"), RULES) if sal else 0.0
        perf = _num(sal.get("finance_performance")) if sal else 0.0
        r = calc_attendance(p, RULES, daily_salary=dw, monthly_performance=perf)
        legacy = (sum(_num(sal.get(k)) for k in
                      ("absent_deduction", "sick_deduction", "late_hour_deduction")) if sal else 0.0)
        attendance_rows.append([
            r["name"], r["required_days"], r["actual_days"], r["late_times"],
            r["sick_leave"], r["personal_leave"], r["absent_days"], r["missing_times"],
            r["deduction_days"], r["deduction_amount"], round(legacy, 2),
            round(r["deduction_amount"] - legacy, 2),
            "是" if r["is_full_attendance"] else "否", r["late_note"], r["notes"] or "-",
            "离职" if employee_status(p, period) == "last_month" else "在职",
            p.get("_override_tag") or "-",
        ])

    commission = _commission(period)
    gate = RULES.get("unconfirmed_parameters", {})
    pending = [i for i in gate.get("items", []) if i.get("status") == "pending"]
    return {
        "name": "payroll", "title": "人员工资", "period": period,
        "salary": {"columns": salary_columns, "rows": salary_rows,
                   "status": salary_status, "label": salary_label,
                   "note": salary_note, "warnings": salary_warnings,
                   "confirmed_by": salary_confirmed_by,
                   "confirmed_at": salary_confirmed_at},
        "salary_status": salary_status,
        "salary_label": salary_label,
        "salary_note": salary_note,
        "attendance": {
            "columns": ["姓名", "应出勤", "实际出勤", "迟到次数", "病假", "事假", "折算旷工",
                        "缺卡", "扣薪天数", "系统扣薪额", "工资表扣款", "差额", "全勤",
                        "命中规则", "备注", "在职状态", "特殊口径"],
            "rows": attendance_rows,
        },
        "commission": {"columns": commission["columns"], "rows": commission["rows"]},
        "payslip_periods": payroll_periods(),
        "payroll_periods": payroll_periods(),
        "gate": {"block_formal_payroll": bool(pending),
                 "pending": pending, "version": gate.get("version")},
        "note": "工资复算基于签字工资表原列口径；考勤扣款按定稿规则联动绩效；提成为户外阶梯表试算。",
    }


BUILDERS = {
    "financial": _financial, "operation": _operation, "project": _project,
    "commission": _commission, "salary": _salary,
}


def _proposal_view(name: str, period: str, view: str) -> dict | None:
    """返回系统试算单（或已确认最终结果）；无可用试算单时返回 None 回落到线下源。"""
    if name not in CONVERTED_REPORTS or period < PROPOSAL_CUTOVER or view == "legacy":
        return None
    prop = proposal_engine.get(period)
    rec = (prop.get("reports") or {}).get(name)
    if not rec or not rec.get("rows"):
        return None
    status = rec.get("status") or "generated"
    legacy_rows = BUILDERS[name](period).get("rows") or []
    if view == "proposal":
        use = True
    elif view == "final":
        use = status == "confirmed"
    else:  # auto：已确认→最终结果；未确认且线下无数据→先给试算，避免 11/12 月空白
        use = status == "confirmed" or not legacy_rows
    if not use:
        return None
    meta = REPORTS[name]
    warnings = list(rec.get("warnings") or [])
    if status == "confirmed":
        note = (f"会计 {rec.get('confirmed_by')} 于 {rec.get('confirmed_at')} 确认的最终结果；"
                "由 CRM + 钉钉按 config/rules.json 规则生成，覆盖值已应用")
        label = "最终结果（会计已确认）"
    else:
        note = "系统按 CRM + 钉钉自动生成的试算单，尚未经会计确认，不得直接作为正式发薪/结算依据"
        label = "系统试算（待会计确认）"
        warnings.insert(0, f"本表为{label}，请会计核对「待补字段」与并行差额后确认")
    return {
        "name": name, "title": meta["title"], "period": period,
        "columns": rec["columns"], "rows": [list(r) for r in rec["rows"]],
        "total": len(rec["rows"]), "warnings": warnings,
        "source": PROPOSAL_SOURCE[name], "note": note,
        "view": "final" if status == "confirmed" else "proposal",
        "proposal_status": status, "proposal_label": label,
        "proposal_generated_at": rec.get("generated_at"),
        "confirmed_by": rec.get("confirmed_by"), "confirmed_at": rec.get("confirmed_at"),
        "overrides_applied": rec.get("overrides_applied"),
        "is_converted_period": True,
    }


def build(name: str, period: str, view: str = "auto") -> dict:
    """返回完整报表数据；rows 为二维表，首行不是表头（表头在 columns）。"""
    if name not in REPORTS:
        raise KeyError(f"未知报表：{name}")
    if not re.match(r"^\d{4}-\d{2}$", period or ""):
        return _empty(name, period or "", "期间格式应为 YYYY-MM，例如 2026-10")
    meta = REPORTS[name]
    prop = _proposal_view(name, period, view)
    if prop is not None:
        return prop
    result = BUILDERS[name](period)
    result.update({"name": name, "title": meta["title"], "period": period,
                   "source": meta["source"], "note": meta["note"],
                   "view": "legacy", "is_converted_period": period >= PROPOSAL_CUTOVER and name in CONVERTED_REPORTS})
    if name in CONVERTED_REPORTS and period >= PROPOSAL_CUTOVER and view == "final":
        result["warnings"].append("该期间最终结果尚未由会计确认，当前显示线下源数据")
    return result
