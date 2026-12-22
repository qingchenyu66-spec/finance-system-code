#!/usr/bin/env python3
"""工作台与经营驾驶舱数据聚合引擎。

所有数据来自本地 staging / drafts CSV，只读、不修改源文件。
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from engine.data_range import filter_rows
from engine.posting_engine import combined_rows, norm_biz

ROOT = Path(__file__).resolve().parent.parent
STAGING = ROOT / "data" / "staging"
DRAFTS = ROOT / "data" / "drafts"

BIZLINE_CN = {"ai": "AI", "outdoor": "户外", "online": "线上"}
APPROVAL_CN = {
    "sales_contract": "销售合同", "media_contract": "媒介合同",
    "media_payment": "媒介付款", "expense": "个人报销", "invoice": "开票",
}


def _load(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    # 数据起始期间过滤：原始草稿保留，只在读取层隐藏历史数据
    return filter_rows(rows, path.name)


def _load_raw(path: Path) -> list[dict]:
    """只读原始 CSV，不做数据范围过滤、不合并已过账派生数据。"""
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def _round(v: float) -> float:
    return round(v, 2)


def monthly_trend() -> list[dict]:
    """年度月度收支趋势（来自内账流水）。

    经营口径剔除「科目=往来」的内部资金调拨（借款、还款、理财、关联公司往来，
    收付成对对冲且虚增收支各约 1,058 万），只保留真实经营收支；
    同时保留全口径 income_all/expense_all 供财务核对。
    注意：不能按 dept_category='往来' 剔除——该列下混有工资、社保、税费等真实成本。
    """
    income: dict[str, float] = defaultdict(float)
    expense: dict[str, float] = defaultdict(float)
    income_all: dict[str, float] = defaultdict(float)
    expense_all: dict[str, float] = defaultdict(float)
    excluded = 0
    for r in combined_rows("ledger.csv"):
        month = (r.get("period") or "")[:7]
        if not month.startswith("2026-"):
            continue
        inc, exp = _num(r.get("income")), _num(r.get("expense"))
        income_all[month] += inc
        expense_all[month] += exp
        if (r.get("subject") or "").strip() == "往来":
            excluded += 1
            continue
        income[month] += inc
        expense[month] += exp
    months = sorted(set(income_all) | set(expense_all))
    out = [
        {"month": m,
         "income": _round(income[m]), "expense": _round(expense[m]),
         "profit": _round(income[m] - expense[m]),
         "income_all": _round(income_all[m]), "expense_all": _round(expense_all[m])}
        for m in months
    ]
    return out


def load_arap_rule() -> dict:
    """加载会计 2026-12-07 拍板的应收应付规则。"""
    path = ROOT / "config" / "arap_rule.json"
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _year_num(v) -> int:
    s = str(v or "").replace("年", "").strip()
    try:
        return int(s)
    except ValueError:
        return 0


def _ai_sheet_arap() -> list[dict]:
    """读取 AI sheet 的未回款行（2026-12-07 拍板并入应收，10 笔 ¥135,387）。"""
    rule = load_arap_rule().get("receive", {}).get("ai_sheet", {})
    if not rule.get("enabled"):
        return []
    path = ROOT / "data" / "staging" / "contract_ai_check.csv"
    if not path.exists():
        return []
    rows = [r for r in _load_raw(path)
            if r.get("来源sheet") == rule.get("sheet", "合同项目明细表 (AI)")]
    out = []
    for r in rows:
        amt = _num(r.get("未回款"))
        if abs(amt) < 0.005:
            continue
        out.append({"name": str(r.get("项目名称") or ""),
                    "amount": amt,
                    "exec_month": str(r.get("执行月份") or ""),
                    "completed_month": str(r.get("完成月份") or ""),
                    "source": r.get("来源sheet", "") + " " + str(r.get("项目名称") or "")})
    return out


def _arap_filter(r: dict, rule: dict) -> tuple[bool, bool]:
    """返回 (保留应收, 保留应付)。"""
    recv = rule.get("receive", {})
    pay = rule.get("pay", {})
    y = _year_num(r.get("contract_year"))

    def keep(side: dict) -> bool:
        min_year = side.get("exclude_year_before")
        if min_year is not None and y and y < int(min_year):
            return False
        if side.get("exclude_not_executed") and "未执行" in str(r.get("exec_month") or ""):
            return False
        for kw in side.get("exclude_vendor_keywords") or []:
            if kw and kw in str(r.get("cost_vendor") or ""):
                return False
        return True

    # 金蝶石家庄白名单：应收侧强制保留
    if any(w.get("project") == r.get("project_name") for w in recv.get("whitelist") or []):
        return True, keep(pay)
    return keep(recv), keep(pay)


def raw_arap_totals() -> dict:
    """应收/应付余额：直接汇总原合同表「未回款」「未付款」两列，与执行月份无关。

    2026-12-08 用户拍板：月度报表与驾驶舱的应收/应付是时点余额，
    不再按执行月份拆分「当月/累计」，也不叠加年份、坏账、AI sheet 等过滤。
    """
    rows = _load_raw(STAGING / "contract.csv")
    ar = sum(_num(r.get("unpaid")) for r in rows)
    ap = sum(_num(r.get("unpaid_pay")) for r in rows)
    return {
        "ar": _round(ar),
        "ap": _round(ap),
        "ar_count": sum(1 for r in rows if abs(_num(r.get("unpaid"))) > 0.005),
        "ap_count": sum(1 for r in rows if abs(_num(r.get("unpaid_pay"))) > 0.005),
        "source": "1、合同登记-2026年OK.xlsx::合同项目明细表（未回款/未付款列）",
        "note": "直接汇总原合同表两列时点余额，与执行月份无关；不做年份/坏账/AI sheet 等过滤。",
    }


def receivables_payables(year: int | None = None, raw_only: bool = False) -> dict:
    """应收 / 应付：直接取原始合同的「未回款」「未付款」列，按执行月份归集。

    2026-12-02 深挖后定稿（用户拍板）：
      - 应收 = contract.csv.unpaid（原始表「未回款」列，40 行 ¥4,519,825.92）；
      - 应付 = contract.csv.unpaid_pay（原始表「未付款」列，85 行 ¥1,907,027.57），
        该列此前导入器漏导，已补入；
      - 不再用 receivable−received、cost_total−cost_paid 自行推算（与财务口径不符）；
      - cost_due 是「应付款日期」不是金额，不可当应付数用；
      - 无完成月份的合同按 exec_month（执行月份）归集，exec_month='未执行' 单列，
        不混入已核算的当月/累计。
    分「当月」与「累计」：累计=往年遗留 + 截至该月各月余额之和（时点余额）。
    raw_only=True 时只读合同大表原始 CSV，不合并系统录入已过账派生合同，
    供月度报表「经营情况」按用户 2026-12-04 要求只采用合同大表数据。
    """
    year = year or datetime.now().year

    def blank() -> dict:
        return {"ar": 0.0, "ap": 0.0, "count": 0}

    legacy = blank()            # 往年（完成/执行月份不在目标年，含无日期）
    not_executed = blank()      # 未执行合同池，单列
    monthly: dict[str, dict] = defaultdict(blank)
    # raw_only=True：月度报表「经营情况」要求只采用合同大表原始文件，
    # 不合并系统录入已过账派生合同；默认仍按原口径合并，供驾驶舱使用。
    all_rows = (_load_raw(STAGING / "contract.csv") if raw_only
                else combined_rows("contract.csv", all_years=True))
    rule = load_arap_rule()
    excluded = {"ar": 0.0, "ap": 0.0, "count": 0, "by_reason": defaultdict(lambda: {"count": 0, "ar": 0.0, "ap": 0.0})}
    kept_ar = kept_ap = 0
    for r in all_rows:
        ar = _num(r.get("unpaid"))
        ap = _num(r.get("unpaid_pay"))
        if abs(ar) < 0.005 and abs(ap) < 0.005:
            continue
        keep_a, keep_p = _arap_filter(r, rule)
        # 被排除的金额单独统计供核对；同一行可能应收保留、应付排除
        if not keep_a or not keep_p:
            excluded["count"] += 1
            reason = "其他"
            if _year_num(r.get("contract_year")) and _year_num(r.get("contract_year")) < int(rule.get("receive", {}).get("exclude_year_before") or 0):
                reason = "年份<2026"
            elif "未执行" in str(r.get("exec_month") or ""):
                reason = "执行月份=未执行"
            elif any(kw in str(r.get("cost_vendor") or "") for kw in rule.get("pay", {}).get("exclude_vendor_keywords") or [] if kw):
                reason = "坏账处理"
            excluded["by_reason"][reason]["count"] += 1
            excluded["by_reason"][reason]["ar"] += (ar if not keep_a else 0)
            excluded["by_reason"][reason]["ap"] += (ap if not keep_p else 0)
            excluded["ar"] += (ar if not keep_a else 0)
            excluded["ap"] += (ap if not keep_p else 0)
        ar = ar if keep_a else 0.0
        ap = ap if keep_p else 0.0
        if abs(ar) < 0.005 and abs(ap) < 0.005:
            continue
        if ar: kept_ar += 1
        if ap: kept_ap += 1
        cm = (r.get("completed_month") or "").strip()
        em = (r.get("exec_month") or "").strip()
        if em == "未执行" and not cm:
            b = not_executed
        else:
            # 优先完成月份，无则按执行月份归集
            month = cm[:7] if cm else (em[:7] if len(em) >= 7 and em[:4].isdigit() else "")
            if month.startswith(str(year) + "-"):
                b = monthly[month]
            else:
                b = legacy
        b["count"] += 1
        b["ar"] += ar
        b["ap"] += ap

    # AI sheet 应收并入（用户拍板 10 笔 ¥135,387 全额并入）
    # 按执行月份归集到对应月份；未执行的归入累计应收（会计口径），不进未执行单列池。
    ai_rows = _ai_sheet_arap()
    for x in ai_rows:
        em = str(x.get("exec_month") or "").strip()
        cm = str(x.get("completed_month") or "").strip()
        month = cm[:7] if cm else (em[:7] if len(em) >= 7 and em[:4].isdigit() else "")
        if month.startswith(str(year) + "-"):
            monthly[month]["ar"] += x["amount"]
            monthly[month]["count"] += 1
        else:
            legacy["ar"] += x["amount"]
            legacy["count"] += 1

    series = []
    running = {"ar": 0.0, "ap": 0.0}
    for m in range(1, 13):
        key = f"{year}-{m:02d}"
        cur = monthly.get(key, blank())
        for k in running:
            running[k] += cur[k]
        series.append({
            "month": key,
            "ar": _round(cur["ar"]), "ap": _round(cur["ap"]), "count": cur["count"],
            "cum_ar": _round(legacy["ar"] + running["ar"]),
            "cum_ap": _round(legacy["ap"] + running["ap"]),
        })

    totals = {k: _round(sum(monthly[m][k] for m in monthly)) for k in ("ar", "ap")}
    totals["count"] = sum(monthly[m]["count"] for m in monthly)
    cumulative = {"ar": _round(legacy["ar"] + running["ar"]),
                  "ap": _round(legacy["ap"] + running["ap"])}
    return {
        "year": year,
        "months": series,
        "totals": totals,                       # 目标年各月合计
        "cumulative": cumulative,               # 截至年末累计（含往年，不含未执行）
        "legacy": {k: _round(legacy[k]) for k in ("ar", "ap")} | {"count": legacy["count"]},
        "not_executed": {k: _round(not_executed[k]) for k in ("ar", "ap")}
                        | {"count": not_executed["count"]},
        "grand_total": {
            "ar": _round(cumulative["ar"] + not_executed["ar"]),
            "ap": _round(cumulative["ap"] + not_executed["ap"]),
        },
        "contract_count": len(all_rows),
        "current_year_count": totals["count"],
        "excluded": {"count": excluded["count"], "ar": _round(excluded["ar"]),
                     "ap": _round(excluded["ap"]),
                     "by_reason": {k: {"count": v["count"], "ar": _round(v["ar"]),
                                       "ap": _round(v["ap"])}
                                   for k, v in excluded["by_reason"].items()}},
        "ai_sheet_included": {"count": len(ai_rows), "ar": _round(sum(x["amount"] for x in ai_rows))},
        "rule_version": rule.get("version", ""),
        "note": ("应收/应付取原始合同表「未回款」「未付款」列（2026-12-07 会计拍板规则："
                 "应收仅排除年份<2026，不按未执行排除；应付同样不按未执行排除，仅排除年份<2026、"
                 "成本方含坏账处理；AI sheet 10笔¥135,387全额并入应收；"
                 "金蝶石家庄2026年¥99,999保留；微盈印力两供应商都计入）；"
                 "无完成月份按执行月份归集；cost_due 为应付款日期不是金额"),
        "source": ("合同登记-2026年OK.xlsx 合同项目明细表（未回款/未付款列）" if raw_only
                   else "合同登记-2026年OK.xlsx 合同项目明细表（未回款/未付款列）+ 系统录入已过账合同"),
    }


def bizline_execution() -> list[dict]:
    """执行台账按业务线统计（王春宇维护）。"""
    files = {"ai": "exec_ai.csv", "outdoor": "exec_outdoor.csv", "online": "exec_online.csv"}
    out = []
    for code, name in BIZLINE_CN.items():
        rows = combined_rows(files[code])
        done_field = "是否完成" if code == "ai" else "发布情况" if code == "outdoor" else ""
        done_kw = ("已服务完毕", "已提前完成") if code == "ai" else ("已完成",) if code == "outdoor" else ()
        done = sum(1 for r in rows if any(k in (r.get(done_field) or "") for k in done_kw)) if done_kw else 0
        out.append({
            "code": code, "name": name, "total": len(rows), "done": done,
            "in_progress": sum(1 for r in rows if any(k in (r.get(done_field) or "") for k in ("正在服务期内", "正常发布流程中"))) if done_kw else 0,
            "need_check": len(rows) - done if done_kw else len(rows),
        })
    return out


def _bizline_of_crm(crm_row: dict) -> str | None:
    """按 CRM 合同行的业务单元 + 媒体形式判定业务线。"""
    unit = crm_row.get("owningBusinessUnit") or ""
    if "AI事业部" in unit:
        return "ai"
    if "户外广告事业部" in unit:
        return "outdoor"
    online = (crm_row.get("c__guanlianxiansuo.c__meitixingshiX") or "").strip()
    offline = (crm_row.get("accountId.c__meitixingshihuwai") or "").strip()
    if online and not offline:
        return "online"
    if offline and not online:
        return "outdoor"
    return None


def bizline_margin(year: int | None = None) -> dict:
    """AI / 户外 / 线上 三条月度毛利率曲线。

    金额口径统一用合同大表：合同额 total_amount、毛利 gross_profit；
    业务线通过合同编号关联 CRM 合同（owningBusinessUnit / 媒体形式）判定；
    月份取合同编号前 6 位（YYYYMM）。剔除毛利为负或超合同额的异常记录，
    并在 skipped 中留痕，避免异常值把曲线拉飞。
    """
    year = year or datetime.now().year
    contracts = combined_rows("contract.csv", DRAFTS)
    crm_path = STAGING / "crm_sales_contract.csv"
    crm_by_no: dict[str, dict] = {}
    if crm_path.exists():
        with crm_path.open(encoding="utf-8-sig", newline="") as fh:
            for r in csv.DictReader(fh):
                no = (r.get("c__hetongbianhao") or "").strip()
                if no:
                    crm_by_no[no] = r

    months: set[str] = set()
    agg: dict[tuple[str, str], list[float]] = defaultdict(lambda: [0.0, 0.0, 0])
    skipped = 0
    unassigned = 0
    for r in contracts:
        cid = (r.get("id") or "").strip()
        # 补录合同编号可能不是 YYYYMM 开头，此时用项目完成月份归集
        month = (cid[:4] + "-" + cid[4:6]) if cid[:6].isdigit() else (r.get("completed_month") or "")[:7]
        if not month.startswith(str(year) + "-"):
            continue
        raw_line = (r.get("biz_line") or "").strip()
        line = None if not raw_line or "总部" in raw_line else norm_biz(raw_line)
        if not line:
            crmr = crm_by_no.get(cid)
            line = _bizline_of_crm(crmr) if crmr else None
        if not line:
            unassigned += 1
            continue
        amount = _num(r.get("total_amount"))
        gross = _num(r.get("gross_profit"))
        if amount <= 0:
            continue
        rate = gross / amount
        if rate < 0 or rate > 1:
            skipped += 1
            continue
        months.add(month)
        slot = agg[(month, line)]
        slot[0] += amount
        slot[1] += gross
        slot[2] += 1

    ordered = sorted(months)
    series = []
    for code, name in BIZLINE_CN.items():
        points = []
        for m in ordered:
            amount, gross, count = agg.get((m, code), [0.0, 0.0, 0])
            if count:
                points.append({"month": m, "rate": round(gross / amount * 100, 2),
                               "amount": _round(amount), "gross": _round(gross), "count": count})
        series.append({"code": code, "name": name, "points": points})
    return {
        "year": year,
        "months": ordered,
        "series": series,
        "skipped": skipped,
        "unassigned": unassigned,
        "note": ("毛利率=毛利额/合同额；业务线由CRM合同业务单元与媒体形式判定；"
                 "剔除毛利为负或超合同额的异常合同，线上业务部分月份无有效合同故无数据点"),
        "source": "合同大表 total_amount/gross_profit + CRM 业务单元 + 系统录入补录合同",
    }


def monthly_profit_panels(year: int = 2026, fixed_cost: list[dict] | None = None) -> dict:
    """驾驶舱月度三图数据（2026-12-11 用户拍板口径）。

    ① 固定成本月度预计 vs 实际：取 /api/forecast 的 monthly_cost（四项刚性成本），
       actual_ready=False 的月份实际值置空，不外露「假 0」。
    ② 月度纯项目利润：合同大表毛利，按「合同收到月份」归集，
       与月度报表-经营情况完全同口径（收入=合同额、支出=合同成本、毛利=原表毛利或合同额−成本）。
    ③ 月度经营情况（实际盈利亏损）：②的项目毛利 − ①的当月固定成本实际；
       固定成本未确定的月份不输出该点，避免用 0 冒充实际。
    """
    from engine.report_engine import _received_contract_rows

    gross: dict[str, float] = defaultdict(float)
    income: dict[str, float] = defaultdict(float)
    cost: dict[str, float] = defaultdict(float)
    count: dict[str, int] = defaultdict(int)
    for r in _received_contract_rows():
        month = (r.get("contract_received_month") or "")[:7]
        if not month.startswith(f"{year}-"):
            continue
        if any(w in (r.get("project_status") or "") for w in ("已取消", "已拒绝", "终止")):
            continue
        amount = _num(r.get("total_amount"))
        expense = _num(r.get("cost_total"))
        raw = r.get("gross_profit")
        value = _num(raw) if str(raw or "").strip() and abs(_num(raw)) > 1e-9 else amount - expense
        income[month] += amount
        cost[month] += expense
        gross[month] += value
        count[month] += 1

    fixed = {r["month"]: r for r in (fixed_cost or []) if r.get("month")}
    months = [f"{year}-{m:02d}" for m in range(1, 13)]
    rows = []
    for m in months:
        f = fixed.get(m) or {}
        ready = bool(f.get("actual_ready"))
        est = _round(_num(f.get("estimated_total"))) if f else None
        act = _round(_num(f.get("actual_total"))) if ready else None
        gc = _round(gross.get(m, 0.0))
        # 该月无合同收到记录时毛利记 0；固定成本未确定则不计算盈亏
        profit = _round(gc - act) if act is not None else None
        rows.append({
            "month": m,
            "project_income": _round(income.get(m, 0.0)),
            "project_cost": _round(cost.get(m, 0.0)),
            "project_gross": gc,
            "project_count": count.get(m, 0),
            "fixed_estimated": est,
            "fixed_actual": act,
            "fixed_status": f.get("actual_status", "未发生"),
            "business_profit": profit,
        })
    return {
        "year": year,
        "months": months,
        "rows": rows,
        "source_fixed": "年度成本预估 /api/forecast monthly_cost（工资+社保+公积金+房租四项）",
        "source_project": "合同大表 contract_received.csv：收入=合同额、支出=合同成本、毛利=原表毛利（空则合同额−成本），按合同收到月份归集；与月度报表-经营情况同口径",
        "note": ("经营盈亏=当月项目毛利−当月固定成本实际；固定成本四项未齐的月份不显示实际与盈亏，"
                 "不把未确定月份当 0 处理。"),
    }


# 业绩口径默认值（2026-12-11 用户拍板）：
#   保留「整体税费 15%」；按要求去掉「策划费及税费 30%」与「客户相关费用」两项。
# 可通过 config/rules.json 的 commission.performance 覆盖，无需改代码。
PERF_TAX_RATE = 0.15
# 「未执行」是未执行合同的成本挂账行（只有成本没有收入），计入会凭空扣减业绩。
PERF_EXCLUDED_ACCOUNTING = {"未执行"}


def perf_config() -> dict:
    """读取 config/rules.json 的 commission.performance 业绩口径配置。"""
    try:
        from engine.rules_loader import load_rules
        cfg = (load_rules().get("commission") or {}).get("performance") or {}
    except Exception:
        cfg = {}
    return {
        "tax_rate": float(cfg.get("overall_tax_rate", PERF_TAX_RATE)),
        "excluded": list(cfg.get("excluded_deductions") or ["策划费及税费30%", "客户相关费用"]),
        "exclude_accounting": set(cfg.get("exclude_accounting_types") or PERF_EXCLUDED_ACCOUNTING),
    }

_CRM_NAME_FIELDS = (
    "c__xiangmumingcheng", "c__hulianwangxiangmumingcheng",
    "c__xuqiuquerendan.c__xiangmumingcheng", "c__xuqiuquerendanhulianwang.c__xiangmumingcheng",
    "orderName", "accountId.accountName",
)


def _norm_name(text) -> str:
    """项目名/客户名归一化，用于和大表项目名对齐（全角括号、空格、大小写差异）。"""
    s = str(text or "").strip().lower()
    for a, b in (("（", "("), ("）", ")"), ("，", ","), ("　", ""),
                 (" ", ""), ("\t", ""), ("\u3000", "")):
        s = s.replace(a, b)
    return s


def crm_contract_index() -> dict[str, dict]:
    """CRM 合同索引：归一化项目名/客户名 → 合同额、毛利、业务线、销售。

    合同大表来自 Excel「合同项目明细表」，按月度与成本拆行、且没有合同编号，
    无法与 CRM 逐单关联，只能按项目名/客户名对齐。这里抽取大表缺的三样数据：
    业务线（owningBusinessUnit / 线索媒体形式）、实际合同额、毛利润，
    供业绩计算补数（2026-12-11 用户要求「数据不完整的从 CRM 抓取」）。
    """
    index: dict[str, dict] = {}
    media = STAGING / "crm_media_contract.csv"
    if media.exists():
        with media.open(encoding="utf-8-sig", newline="") as fh:
            for x in csv.DictReader(fh):
                if (x.get("c__quxiaozhuangtai") or "").strip():
                    continue
                amount = _num(x.get("c__shijihetongjine")) or _num(x.get("c__hetongzonge"))
                dept = (x.get("c__bumenqufen") or "").strip()
                line = ("online" if "互联网" in dept else
                        "outdoor" if "户外" in dept else
                        "ai" if "AI" in dept or "ai" in dept else None)
                rec = {"amount": amount, "gross": 0.0, "line": line,
                       "sales": (x.get("c__xiaoshou") or "").split("|")[0].strip()}
                for k in _CRM_NAME_FIELDS:
                    n = _norm_name(x.get(k))
                    if n and n not in index:
                        index[n] = rec
    sales_contract = STAGING / "crm_sales_contract.csv"
    if sales_contract.exists():
        with sales_contract.open(encoding="utf-8-sig", newline="") as fh:
            for x in csv.DictReader(fh):
                if (x.get("c__shifouquxiao") or "").strip() not in ("", "正常执行"):
                    continue
                amount = _num(x.get("total"))
                gross = (_num(x.get("c__xuqiuquerendanhulianwang.c__maolirun"))
                         or _num(x.get("c__xuqiuquerendan.c__shijilirun")))
                rec = {"amount": amount, "gross": gross,
                       "line": _bizline_of_crm(x),
                       "sales": (x.get("c__guanlianxiansuo.owningUser") or "").split("|")[0].strip()}
                if rec["line"] is None:
                    rec["line"] = _line_from_text(x.get("c__guanlianxiansuo.c__meitixingshiX"),
                                                  x.get("accountId.c__meitixingshihuwai"))
                for k in _CRM_NAME_FIELDS:
                    n = _norm_name(x.get(k))
                    if n and n not in index:
                        index[n] = rec
    return index


def _line_from_text(online_text, offline_text) -> str | None:
    online = (online_text or "").strip()
    offline = (offline_text or "").strip()
    if online and not offline:
        return "online"
    if offline and not online:
        return "outdoor"
    return None


# ── 客户相关费用（AI 业绩口径：合同签约额不含客户相关费用） ──────────────
# 用户 2026-12-11 定义：客户相关费用=关联该项目的差旅费、策划费等费用，来源为 CRM 报销。
_BRAND_PREFIX = ("北京", "上海", "深圳", "广州", "佛山", "杭州", "南京", "成都", "陕西",
                 "浙江", "山东", "河南", "河北", "天津", "重庆", "武汉", "西安", "苏州",
                 "东莞", "宁波", "青岛", "长沙", "合肥", "济南", "厦门", "无锡", "珠海",
                 "中山", "惠州", "安徽", "广东", "江苏", "福建", "四川", "湖北")
_BRAND_SUFFIX = ("有限责任公司", "股份有限公司", "有限公司", "集团", "分公司")
_BRAND_INDUSTRY = ("科技", "实业", "文化传播", "文化", "传媒", "家居", "教育", "网络", "信息",
                   "数字", "企业管理", "生命科学", "医疗", "咨询", "广告", "品牌管理",
                   "信息服务", "数字科技", "教育科技", "家居科技", "文化传媒", "营销",
                   "服务", "发展", "贸易", "商贸", "电子", "智能", "软件", "数据")


def _brand_name(text) -> str:
    """从客户全名提取品牌名，用于匹配 CRM 报销事由里的客户简称。"""
    s = re.sub(r"[（(].*?[)）]", "", str(text or "")).strip().replace("×", "").strip()
    for p in _BRAND_PREFIX:
        if s.startswith(p):
            s = s[len(p):]
    s = s.lstrip("省市")
    for x in _BRAND_SUFFIX:
        if s.endswith(x):
            s = s[:-len(x)]
    changed = True
    while changed:
        changed = False
        for x in _BRAND_INDUSTRY:
            if s.endswith(x) and len(s) > len(x) + 1:
                s = s[:-len(x)]
                changed = True
    return s.strip()


def customer_cost_index() -> dict:
    """CRM 报销里能关联到项目的费用（客户相关费用）。

    CRM 报销的项目关联是「名称|ID」形式，ID 前缀区分实体：059=销售合同、623=户外项目、
    647=互联网项目。因此优先走「客户名→销售合同 crm_id→报销合同字段」的精确链路，
    再退回客户品牌名匹配报销事由（AI 项目在大表里只有客户全名，CRM 项目名常是简称）。
    """
    staging = STAGING
    records: list[tuple[str, float]] = []
    by_contract: dict[str, float] = defaultdict(float)
    path = staging / "crm_expense.csv"
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for x in csv.DictReader(fh):
                if (x.get("state") or "").strip() != "已同意":
                    continue
                amount = _num(x.get("c__baoxiaojine"))
                if not amount:
                    continue
                blob = ((x.get("c__xiangmuhuwai") or "") + (x.get("c__xiangmuhulianwang") or "")
                        + (x.get("c__hetongmingcheng") or "") + (x.get("c__baoxiaoshiyou") or ""))
                records.append((blob, amount))
                for k in ("c__hetongmingcheng", "c__xiangmuhuwai", "c__xiangmuhulianwang"):
                    v = x.get(k) or ""
                    if "|" in v:
                        by_contract[v.split("|")[1].strip()] += amount
    contracts_by_customer: dict[str, list[str]] = defaultdict(list)
    path = staging / "crm_sales_contract.csv"
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as fh:
            for x in csv.DictReader(fh):
                cid = (x.get("crm_id") or "").strip()
                if not cid:
                    continue
                for k in ("orderName", "accountId.accountName"):
                    n = _norm_name(x.get(k))
                    if n:
                        contracts_by_customer[n].append(cid)
    return {"records": records, "by_contract": by_contract,
            "contracts_by_customer": contracts_by_customer}


def customer_cost_for(project_name, index: dict | None = None) -> tuple[float, str]:
    """单个项目的客户相关费用：先精确链路，再品牌名兜底。返回 (金额, 匹配方式)。"""
    idx = index if index is not None else customer_cost_index()
    cids = idx["contracts_by_customer"].get(_norm_name(project_name)) or []
    fee = sum(idx["by_contract"].get(c, 0.0) for c in cids)
    if fee > 0:
        return fee, "合同关联"
    brand = _brand_name(project_name)
    if len(brand) >= 2:
        fee = sum(amt for blob, amt in idx["records"] if brand in blob)
        if fee > 0:
            return fee, "名称匹配"
    return 0.0, ""


def _perf_line_of(row: dict) -> str | None:
    """大表行的业绩业务线：优先合同类型，其次地域标记，最后 CRM 补。"""
    text = (row.get("contract_type") or "") + "|" + (row.get("region") or "")
    if not text.strip("|"):
        return None
    has_ai = "AI" in text
    has_online = "线上" in text
    has_outdoor = "户外" in text
    if has_ai and not has_online and not has_outdoor:
        return "ai"
    if has_online and not has_outdoor and not has_ai:
        return "online"
    if has_outdoor and not has_ai:
        return "outdoor"
    if has_outdoor and has_ai and not has_online:
        return "outdoor"     # 户外+AI 混合项按户外核算
    return None


def performance_detail() -> dict:
    """销售业绩明细：按「销售+项目」合并拆行后逐项目计业绩，再按销售加总。

    口径（2026-12-11 用户拍板，与提成业绩一致但不扣策划费、客户相关费用）：
      - 户外 / 线上：业绩 =（合同额 − 成本）×（1 − 15% 整体税费）
      - AI：业绩 = 合同签约额（政策考核口径：不扣成本，不扣策划费/客户相关费用）
      - 剔除已取消/已拒绝/终止、「未执行」成本挂账行
    数据缺口（业务线、合同额、成本）用 CRM 同名合同补齐并留痕。
    """
    crm = crm_contract_index()
    cost_idx = customer_cost_index()
    cfg = perf_config()
    tax_rate = cfg["tax_rate"]
    projects: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"amount": 0.0, "cost": 0.0, "line": None, "rows": 0})
    skipped_not_executed = 0
    for r in combined_rows("contract.csv", DRAFTS):
        sales = (r.get("sales") or "").strip()
        if not sales:
            continue
        if any(w in (r.get("project_status") or "") for w in ("已取消", "已拒绝", "终止")):
            continue
        if (r.get("accounting_type") or "").strip() in cfg["exclude_accounting"]:
            skipped_not_executed += 1
            continue
        project = (r.get("project_name") or "").strip() or (r.get("source_ref") or "").strip()
        p = projects[(sales, project)]
        p["amount"] += _num(r.get("total_amount"))
        p["cost"] += _num(r.get("cost_total"))
        p["rows"] += 1
        if not p["line"]:
            p["line"] = _perf_line_of(r)

    filled_amount = filled_cost = filled_line = matched = 0
    for (sales, project), p in projects.items():
        rec = crm.get(_norm_name(project))
        if not rec:
            continue
        matched += 1
        if p["amount"] <= 0 < rec.get("amount", 0):
            p["amount"] = rec["amount"]
            filled_amount += 1
        if p["cost"] <= 0 and rec.get("gross") and p["amount"] > 0:
            p["cost"] = max(0.0, p["amount"] - rec["gross"])
            filled_cost += 1
        if not p["line"] and rec.get("line"):
            p["line"] = rec["line"]
            filled_line += 1

    by_sales: dict[str, dict] = defaultdict(
        lambda: {"performance": 0.0, "amount": 0.0, "cost": 0.0, "projects": 0,
                 "by_line": defaultdict(float)})
    unfilled = 0
    ai_cost_total = 0.0
    ai_cost_matched = 0
    ai_projects = 0
    for (sales, project), p in projects.items():
        line = p["line"] or "outdoor"
        if not p["line"]:
            unfilled += 1
        if line == "ai":
            ai_projects += 1
            fee, how = customer_cost_for(project, cost_idx)
            if fee > 0:
                ai_cost_total += fee
                ai_cost_matched += 1
            p["customer_cost"] = fee
            p["customer_cost_method"] = how
            # AI 政策口径：合同签约额 − 客户相关费用（差旅费、策划费等关联该项目的费用）
            perf = p["amount"] - fee
        else:
            perf = (p["amount"] - p["cost"]) * (1 - tax_rate)
        s = by_sales[sales]
        s["performance"] += perf
        s["amount"] += p["amount"]
        s["cost"] += p["cost"]
        s["projects"] += 1
        s["by_line"][line] += perf

    items = []
    for name, s in by_sales.items():
        items.append({
            "sales": name,
            "performance": _round(s["performance"]),
            "amount": _round(s["amount"]),
            "cost": _round(s["cost"]),
            "contracts": s["projects"],
            "by_line": {BIZLINE_CN.get(k, k): _round(v) for k, v in s["by_line"].items()},
        })
    items.sort(key=lambda x: -x["performance"])
    return {
        "items": items,
        "coverage": {
            "projects": len(projects),
            "crm_matched": matched,
            "filled_amount": filled_amount,
            "filled_cost": filled_cost,
            "filled_line": filled_line,
            "line_unassigned": unfilled,
            "skipped_not_executed": skipped_not_executed,
            "tax_rate": tax_rate,
            "excluded_deductions": cfg["excluded"],
            "ai_projects": ai_projects,
            "ai_customer_cost": _round(ai_cost_total),
            "ai_customer_cost_matched": ai_cost_matched,
        },
    }


def sales_ranking(limit: int = 8) -> list[dict]:
    """销售业绩排名（前 N 名），口径见 performance_detail()。"""
    return performance_detail()["items"][:limit]


def project_status() -> list[dict]:
    """合同项目状态分布。"""
    c: Counter = Counter()
    for r in combined_rows("contract.csv", DRAFTS):
        status = (r.get("project_status") or "").strip() or "未标注"
        c[status] += 1
    return [{"name": k, "count": v} for k, v in c.most_common()]


def approval_funnel() -> list[dict]:
    """审批状态分布（驾驶舱视角）。"""
    c: Counter = Counter()
    for r in _load(DRAFTS / "crm_approval.csv"):
        c[(r.get("status") or "").strip() or "空"] += 1
    return [{"name": k, "count": v} for k, v in c.most_common(12)]


def project_detail(keyword: str, limit: int = 20) -> dict:
    """项目经营下钻：按项目名称关键字筛选合同与执行台账。"""
    kw = (keyword or "").strip()
    contracts = []
    for r in combined_rows("contract.csv", DRAFTS):
        if kw and kw not in (r.get("project_name") or ""):
            continue
        contracts.append({
            "id": r.get("id"), "project_name": r.get("project_name"),
            "sales": r.get("sales"), "contract_type": r.get("contract_type"),
            "status": r.get("project_status"), "amount": _round(_num(r.get("total_amount"))),
            "received": _round(_num(r.get("received"))), "gross_profit": _round(_num(r.get("gross_profit"))),
        })
        if len(contracts) >= limit:
            break
    execs = []
    for code, name in BIZLINE_CN.items():
        for r in combined_rows({"ai": "exec_ai.csv", "outdoor": "exec_outdoor.csv", "online": "exec_online.csv"}[code]):
            text = (r.get("CRM确认单项目名称") or "") + (r.get("项目") or "")
            if kw and kw not in text:
                continue
            execs.append({
                "bizline": name, "project": r.get("项目"), "crm_name": r.get("CRM确认单项目名称"),
                "sales": r.get("sales"),
                "status": (r.get("是否完成") or r.get("发布情况") or "").strip(),
            })
            if len(execs) >= limit:
                break
    total_amount = _round(sum(c["amount"] for c in contracts))
    return {
        "keyword": kw, "contracts": contracts, "executions": execs,
        "total_amount": total_amount,
        "contract_count": len(contracts), "exec_count": len(execs),
    }


def workspace(role: str, confirmed: dict, rejected: dict) -> dict:
    """按角色返回工作台待办与快捷入口数据。"""
    def pending(kind: str) -> int:
        rows = _load(DRAFTS / {
            "approval": "crm_approval.csv", "contract": "contract_draft.csv",
            "ledger": "ledger_draft.csv", "invoice": "invoice_draft.csv", "expense": "expense_claim_draft.csv",
        }[kind])
        keys = []
        for r in rows:
            for k in ("crm_id", "id", "lead_id", "source_ref"):
                if r.get(k):
                    keys.append(f"{k}:{r[k]}")
                    break
            else:
                keys.append("")
        return sum(1 for k in keys if k and k not in confirmed and k not in rejected)

    tasks = [
        {"kind": k, "name": {"approval": "审批台账", "contract": "合同草稿", "ledger": "流水草稿",
                              "invoice": "发票草稿", "expense": "报销草稿"}[k], "pending": pending(k)}
        for k in ("approval", "contract", "ledger", "invoice", "expense")
    ]

    result = {"role": role, "tasks": tasks, "total_pending": sum(t["pending"] for t in tasks)}
    if role == "media":
        result["execution"] = bizline_execution()
    if role in ("ceo", "vp", "admin"):
        result["trend"] = monthly_trend()
        result["bizline"] = bizline_execution()
        result["sales"] = sales_ranking()
        result["project_status"] = project_status()
    return result
