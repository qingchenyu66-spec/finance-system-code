"""出纳账户余额与费用/往来报表引擎（只统计已入账单据）。"""
from __future__ import annotations

import csv
from collections import defaultdict
from pathlib import Path

from engine import entry_engine

ROOT = Path(__file__).resolve().parent.parent
LEDGER_CSV = ROOT / "data" / "staging" / "ledger.csv"

# 日记账「所属公司」列里不代表公司主体的取值
_NON_COMPANY_LABELS = {"", "往来", "AI产品事业部"}


def num(value) -> float:
    try:
        return float(str(value or 0).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0


def _date_of(values: dict) -> str:
    return str(values.get("date") or values.get("opening_date") or "")


def _approved(kind: str | None = None, start: str = "", end: str = "") -> list[tuple[dict, dict, str]]:
    out = []
    for e in entry_engine.load_entries().get("entries", []):
        if e.get("status") != "approved":
            continue
        if kind and e.get("kind") != kind:
            continue
        values = e.get("values") or {}
        d = _date_of(values)
        if start and d and d < start:
            continue
        if end and d and d > end:
            continue
        out.append((e, values, d))
    return out


def _company_of(account: str) -> str:
    for a in entry_engine.load_cashier_options().get("accounts", []):
        if a.get("name") == account:
            return entry_engine.canonical_company(a.get("company"))
    return ""


def _cash_account_name() -> str:
    for a in entry_engine.load_cashier_options().get("accounts", []):
        if a.get("name") == "现金" or a.get("company") == "现金":
            return str(a.get("name") or "现金")
    return "现金"


_ledger_company_cache: dict[str, object] = {"key": None, "data": {}}


def _ledger_company_counts() -> dict[str, dict[str, int]]:
    """日记账按账户名统计公司归属笔数，company 去「名称：」前缀并按别名归一。"""
    try:
        stat = LEDGER_CSV.stat()
        key = f"{LEDGER_CSV}:{stat.st_mtime_ns}:{stat.st_size}"
    except OSError:
        return {}
    if _ledger_company_cache.get("key") == key:
        return _ledger_company_cache["data"]  # type: ignore[return-value]
    out: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    try:
        with LEDGER_CSV.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                bank = str(row.get("bank") or "").strip()
                if not bank:
                    continue
                raw = str(row.get("company") or "").strip()
                label = raw[3:] if raw.startswith("名称：") else raw
                label = label.strip()
                if label in _NON_COMPANY_LABELS:
                    continue
                company = entry_engine.canonical_company(label) or label
                out[bank][company] += 1
    except OSError:
        return {}
    data = {k: dict(v) for k, v in out.items()}
    _ledger_company_cache.update({"key": key, "data": data})
    return data


def _expected_company(account: str, keywords: dict) -> str:
    """按账户名关键词推断应为哪家公司（长关键词优先，避免子串误配）。"""
    for kw in sorted(keywords, key=len, reverse=True):
        if kw and kw in account:
            return entry_engine.canonical_company(keywords[kw]) or str(keywords[kw])
    return ""


def account_company_check() -> dict:
    """账户-公司一致性自检。

    两层判定：①账户名关键词推出的主体与配置公司不一致 → warn（这是真正的映射错）；
    ②主体一致但该账户历史流水零命中 → hint（多为代收代付/旧口径记账，仅提示）。
    用户已拍板的口径写入 confirmed_mismatch，降级为 confirmed。仅提示，不阻断保存。
    """
    opts = entry_engine.load_cashier_options()
    ledger = _ledger_company_counts()
    alias_map = opts.get("account_ledger_aliases") or {}
    keywords = opts.get("account_company_keywords") or {}
    confirmed = opts.get("confirmed_mismatch") or {}
    rows = []
    for a in opts.get("accounts", []):
        name = str(a.get("name") or "")
        if not name:
            continue
        company = entry_engine.canonical_company(a.get("company")) or str(a.get("company") or "")
        expected = _expected_company(name, keywords)
        banks = [str(b) for b in (alias_map.get(name) or [name])]
        dist: dict[str, int] = {}
        for b in banks:
            for comp, cnt in (ledger.get(b) or {}).items():
                dist[comp] = dist.get(comp, 0) + int(cnt)
        total = sum(dist.values())
        matched = dist.get(company, 0)
        if expected and expected != company:
            level = "warn"
        elif total == 0:
            level = "nodata"
        elif name in confirmed:
            level = "confirmed"
        elif matched == 0:
            level = "hint"
        else:
            level = "ok"
        top = sorted(dist.items(), key=lambda kv: -kv[1])
        rows.append({
            "account": name,
            "company": company,
            "expected": expected,
            "level": level,
            "ledger_banks": banks,
            "ledger_rows": total,
            "matched_rows": matched,
            "distribution": [{"company": k, "count": v} for k, v in top[:4]],
            "note": str(confirmed.get(name) or ""),
        })
    summary = defaultdict(int)
    for r in rows:
        summary[r["level"]] += 1
    warn = [r["account"] for r in rows if r["level"] == "warn"]
    claimed = set()
    for r in rows:
        claimed.update(r["ledger_banks"])
    retired_cfg = opts.get("retired_ledger_accounts") or {}
    ledger_only = []
    retired_accounts = []
    for bank, dist in sorted(ledger.items()):
        total = sum(dist.values())
        if not total or bank in claimed:
            continue
        item = {
            "bank": bank,
            "rows": total,
            "distribution": [{"company": k, "count": v}
                             for k, v in sorted(dist.items(), key=lambda kv: -kv[1])[:3]],
        }
        if bank in retired_cfg:
            item["note"] = str(retired_cfg[bank])
            retired_accounts.append(item)
        else:
            ledger_only.append(item)
    ledger_only.sort(key=lambda x: -x["rows"])
    retired_accounts.sort(key=lambda x: -x["rows"])
    return {
        "version": opts.get("version", ""),
        "rows": rows,
        "summary": {k: summary.get(k, 0) for k in ("ok", "warn", "hint", "confirmed", "nodata")},
        "warn_accounts": warn,
        "ledger_only": ledger_only,
        "retired_accounts": retired_accounts,
        "basis": (
            "①按账户名关键词推断应归属公司，与配置公司不一致即判为映射错误（warn）；"
            "②主体一致的账户再比对日记账「所属公司」分布（剔除「往来」「AI产品事业部」），"
            "配置公司零命中仅作提示（hint），多为代收代付或旧记账口径；用户已确认的口径记为 confirmed；"
            "③日记账有流水但录入下拉无对应账户的，列入 ledger_only 待补；主体已注销的列入 retired_accounts，不补。"
        ),
    }


def _flows_between(start: str, end: str) -> dict[str, dict[str, float]]:
    """统计区间内各账户的流水收付（银行流水 + 现金收支）。"""
    flows: dict[str, dict[str, float]] = defaultdict(
        lambda: {"income": 0.0, "expense": 0.0, "count": 0})
    for _, values, _d in _approved("银行流水", start, end):
        account = str(values.get("bank_account") or "").strip() or "未指定账户"
        flows[account]["income"] += num(values.get("income"))
        flows[account]["expense"] += num(values.get("expense"))
        flows[account]["count"] += 1
    cash_account = _cash_account_name()
    for _, values, _d in _approved("现金收支", start, end):
        amount = num(values.get("amount"))
        if str(values.get("direction") or "").strip() == "收":
            flows[cash_account]["income"] += amount
        elif str(values.get("direction") or "").strip() == "支":
            flows[cash_account]["expense"] += amount
        flows[cash_account]["count"] += 1
    return flows


def balances(start: str, end: str) -> dict:
    """按账户计算筛选期期初、收入、支出、期末余额及汇总。"""
    openings: dict[str, tuple[str, float]] = {}
    # 期初日期晚于查询起点的，先记下最早一笔，稍后按期初日余额倒推查询起点余额
    pending: dict[str, tuple[str, float]] = {}
    for _, values, d in _approved("账户期初余额"):
        account = str(values.get("bank_account") or "").strip()
        if not account or not d:
            continue
        bal = num(values.get("opening_balance"))
        if d <= start:
            if account not in openings or openings[account][0] < d:
                openings[account] = (d, bal)
        elif account not in pending or pending[account][0] > d:
            pending[account] = (d, bal)

    flows = _flows_between(start, end)

    # 倒推：期初日余额 − 查询起点至期初日之间的净流水 = 查询起点余额。
    # 只对没有 ≤ 查询起点期初记录的账户生效，避免重复计入（2026-12-11 修正）。
    backfilled: dict[str, str] = {}
    for account, (d, bal) in pending.items():
        if account in openings:
            continue
        pre = _flows_between(start, d)
        net = pre[account]["income"] - pre[account]["expense"] if account in pre else 0.0
        openings[account] = (d, round(bal - net, 2))
        backfilled[account] = d

    fixed = [a["name"] for a in entry_engine.load_cashier_options().get("accounts", [])]
    names = sorted(set(fixed) | set(openings) | set(flows))
    check = {r["account"]: r for r in account_company_check()["rows"]}
    rows = []
    for account in names:
        opening = openings.get(account, ("", 0.0))[1]
        income = flows[account]["income"]
        expense = flows[account]["expense"]
        chk = check.get(account) or {}
        rows.append({
            "account": account,
            "company": _company_of(account),
            "company_flag": chk.get("level", ""),
            "company_note": chk.get("note", ""),
            "company_distribution": chk.get("distribution", []),
            "opening": round(opening, 2),
            "income": round(income, 2),
            "expense": round(expense, 2),
            "closing": round(opening + income - expense, 2),
            "flow_count": flows[account]["count"],
            "opening_backfill": backfilled.get(account, ""),
        })
    totals = {
        "opening": round(sum(r["opening"] for r in rows), 2),
        "income": round(sum(r["income"] for r in rows), 2),
        "expense": round(sum(r["expense"] for r in rows), 2),
        "closing": round(sum(r["closing"] for r in rows), 2),
        "flow_count": sum(r["flow_count"] for r in rows),
    }
    cash_account = _cash_account_name()
    return {"start": start, "end": end, "rows": rows, "totals": totals,
            "basis": "只统计已入账的账户期初余额、银行流水与现金收支",
            "alignment": {
                "method": (
                    "期初余额取期初日期不晚于查询开始日的最新一笔；若期初日期晚于查询开始日，"
                    "则用该期初日余额减去两者之间的净流水，倒推查询起点余额并标注「已倒推」。"
                    "银行流水按账户收入加、支出减；现金收支固定归入现金账户，按收加、支减；"
                    "期末余额=期初余额+本期收入-本期支出。"
                    "出纳只录入银行流水与现金收支，不再单独录入付款登记，避免重复计数。"
                ),
                "opening_backfilled": backfilled,
                "cash_account": cash_account,
                "excluded_kinds": ["付款登记"],
            }}


def _subject_of(values: dict) -> str:
    if values.get("subject"):
        return str(values["subject"])
    return "/".join(str(values.get(k) or "") for k in
                    ("subject_level1", "subject_level2", "subject_detail")
                    if values.get(k))


def _is_expense(values: dict) -> bool:
    l1 = str(values.get("subject_level1") or "")
    return l1 == "费用" or (not l1 and _subject_of(values).startswith("费用"))


def _expense_detail(start: str, end: str) -> list[dict]:
    """费用明细：金额按「支出−收入」净额，正数代表费用支出，负数代表费用冲回/收入。"""
    rows = []
    for _, values, d in _approved("银行流水", start, end):
        if not _is_expense(values):
            continue
        expense = round(num(values.get("expense")), 2)
        income = round(num(values.get("income")), 2)
        rows.append({
            "date": d,
            "account": str(values.get("bank_account") or ""),
            "company": entry_engine.canonical_company(values.get("company")) or _company_of(
                str(values.get("bank_account") or "")),
            "counterparty": str(values.get("counterparty") or ""),
            "dept_category": str(values.get("dept_category") or ""),
            "summary": str(values.get("summary") or ""),
            "subject": _subject_of(values),
            "income": income,
            "expense": expense,
            "net": round(expense - income, 2),
            "payment_request_no": str(values.get("payment_request_no") or ""),
        })
    return rows


def annual_expense_matrix(year: int | None = None, start: str | None = None,
                          end: str | None = None) -> dict:
    """生成费用汇总表：科目分组 × 1–12 月 × 合计。

    2026-12-07 用户拍板：金额取「支出−收入」净额，正数代表费用支出，
    负数代表费用冲回/收入冲抵；不再只取支出数。
    年份可选：year 为空时用 start/end 所在期间生成矩阵。
    """
    opts = entry_engine.load_cashier_options()
    subjects = opts.get("subjects", {}).get("费用", {})
    groups = list(opts.get("expense_report_groups", []))
    groups += [g for g in subjects if g not in groups]
    display = opts.get("expense_item_display", {})
    if year:
        label = str(year)
        rows = _expense_detail(f"{year}-01-01", f"{year}-12-31")
        matrix_year = int(year)
    else:
        s = start or end or f"{datetime.now().year}-01-01"
        e = end or start or f"{datetime.now().year}-12-31"
        label = s[:7] if s[:7] == e[:7] else f"{s[:10]} 至 {e[:10]}"
        rows = _expense_detail(s, e)
        matrix_year = int(s[:4]) if s[:4].isdigit() else datetime.now().year
    by_group_item: dict[str, dict[str, list[float]]] = defaultdict(
        lambda: defaultdict(lambda: [0.0] * 12))
    for r in rows:
        parts = r["subject"].split("/")
        group = parts[1] if len(parts) > 1 and parts[1] else "未分类"
        item = parts[2] if len(parts) > 2 and parts[2] else group
        item = str(display.get(item, item))
        mm = int(r["date"][5:7]) if len(r["date"]) >= 7 and r["date"][5:7].isdigit() else 0
        if 1 <= mm <= 12:
            by_group_item[group][item][mm - 1] += r["net"]
    observed = set(by_group_item) - set(groups)
    groups += sorted(observed)
    out_groups = []
    month_totals = [0.0] * 12
    for group in groups:
        items = list(dict.fromkeys(list(subjects.get(group, [])) +
                                   list(by_group_item.get(group, {}))))
        out_items = []
        for item in items:
            vals = by_group_item.get(group, {}).get(item, [0.0] * 12)
            out_items.append({"name": item,
                              "months": [round(v, 2) for v in vals],
                              "total": round(sum(vals), 2)})
            month_totals = [a + b for a, b in zip(month_totals, vals)]
        out_groups.append({"name": group, "items": out_items})
    return {
        "year": matrix_year,
        "title": f"{label} 艾迪亚费用汇总表（净额）",
        "months": [f"{matrix_year}年{m}月" for m in range(1, 13)],
        "groups": out_groups,
        "total_months": [round(v, 2) for v in month_totals],
        "total": round(sum(month_totals), 2),
        "basis": "只统计已入账银行流水中一级科目为费用的记录；金额=支出−收入，正数代表费用支出，负数代表冲回；旧公司名已按别名表统一显示",
    }


def expense_report(start: str, end: str, year: int | None = None,
                   month: int | None = None) -> dict:
    """费用汇总矩阵 + 月度明细 + 其他应收应付所需明细。

    2026-12-07：年份可选（year 为空时按 start/end 过滤）；汇总与合计均用净额
    （支出−收入）；明细同时给出收入、支出、净额三列便于核对。
    """
    rows = _expense_detail(start, end)
    if year and month:
        try:
            prefix = f"{year}-{int(month):02d}"
            rows = [r for r in rows if r["date"].startswith(prefix)]
        except (TypeError, ValueError):
            pass
    by_month_subject: dict[str, dict[str, float]] = defaultdict(lambda: defaultdict(float))
    for r in rows:
        by_month_subject[r["date"][:7]][r["subject"]] += r["net"]
    summary = []
    for m in sorted(by_month_subject):
        for subject in sorted(by_month_subject[m]):
            summary.append({"month": m, "subject": subject,
                            "amount": round(by_month_subject[m][subject], 2)})
    matrix = annual_expense_matrix(year, start, end)
    net_total = round(sum(r["net"] for r in rows), 2)
    return {
        "start": start, "end": end, "year": year, "month": month,
        "summary": summary,
        "annual_matrix": matrix,
        "detail": rows,
        "total": net_total,
        "income_total": round(sum(r["income"] for r in rows), 2),
        "expense_total": round(sum(r["expense"] for r in rows), 2),
        "basis": "只统计已入账银行流水中一级科目为费用的记录；金额=支出−收入，正数代表费用支出；旧公司名已按别名表统一显示",
    }


def receivables_report(start: str, end: str) -> dict:
    """其他应收款/其他应付款按日期筛选统计。"""
    rows = []
    for _, values, d in _approved("银行流水", start, end):
        # 科目层级：其他应收款/其他应付款挂在「往来」下的二级科目，
        # 只比对一级科目会漏掉（2026-12-11 修正）。
        subj = _subject_of(values)
        typ = None
        for name in ("其他应收款", "其他应付款"):
            if name in subj:
                typ = name
                break
        if not typ:
            continue
        rows.append({
            "date": d,
            "type": typ,
            "account": str(values.get("bank_account") or ""),
            "company": entry_engine.canonical_company(values.get("company")) or _company_of(
                str(values.get("bank_account") or "")),
            "counterparty": str(values.get("counterparty") or ""),
            "summary": str(values.get("summary") or ""),
            "subject": subj,
            "income": round(num(values.get("income")), 2),
            "expense": round(num(values.get("expense")), 2),
            "net": round(num(values.get("income")) - num(values.get("expense")), 2),
        })
    by_type = defaultdict(lambda: {"income": 0.0, "expense": 0.0, "net": 0.0, "count": 0})
    for r in rows:
        b = by_type[r["type"]]
        b["income"] += r["income"]
        b["expense"] += r["expense"]
        b["net"] += r["net"]
        b["count"] += 1
    return {
        "start": start, "end": end,
        "detail": rows,
        "by_type": {k: {"income": round(v["income"], 2), "expense": round(v["expense"], 2),
                        "net": round(v["net"], 2), "count": v["count"]} for k, v in by_type.items()},
        "basis": "只统计已入账银行流水中科目含「其他应收款/其他应付款」的记录（往来下的二级科目也计入）",
    }


# ---------------------------------------------------------------------------
# 录入值记忆（模糊联想数据源）
#
# 需求（2026-12-14 出纳提出）：表格化批量录入里，「收付款单位」和「摘要」两列
# 输入关键字（如「传媒」）就带出所有历史输入过、包含该关键字的公司，像 Excel 下拉。
#
# 数据来源（按可信度叠加，同一值只留一次，计数累加）：
#   1. data/staging/ledger.csv   —— 2026 全年日记账 2316 行，是历史主力
#   2. entries.json 已保存单据   —— 系统上线后出纳自己录的，最新优先
# 只读，不改任何数据。
# ---------------------------------------------------------------------------
MEMORY_FIELDS = ("counterparty", "summary")


def value_memory(fields: tuple[str, ...] = MEMORY_FIELDS, limit: int = 2000) -> dict:
    """返回各字段的历史输入值及出现次数，供前端做模糊联想。"""
    wanted = tuple(f for f in fields if f in MEMORY_FIELDS) or MEMORY_FIELDS
    counts: dict[str, dict[str, int]] = {f: defaultdict(int) for f in wanted}
    origin: dict[str, dict[str, int]] = {f: defaultdict(int) for f in wanted}

    # 1) 历史日记账
    if LEDGER_CSV.exists():
        with LEDGER_CSV.open(encoding="utf-8-sig", newline="") as fh:
            for row in csv.DictReader(fh):
                for f in wanted:
                    v = str(row.get(f) or "").strip()
                    if v:
                        counts[f][v] += 1
                        origin[f]["ledger"] += 1

    # 2) 系统已录入单据（银行流水 / 现金收支）
    for e in entry_engine.load_entries().get("entries", []):
        if e.get("kind") not in ("银行流水", "现金收支"):
            continue
        values = e.get("values") or {}
        for f in wanted:
            v = str(values.get(f) or "").strip()
            if v:
                counts[f][v] += 2          # 自己录的权重高一点：新近、已核对
                origin[f]["entries"] += 1

    out: dict[str, list[dict]] = {}
    for f in wanted:
        items = sorted(counts[f].items(), key=lambda kv: (-kv[1], len(kv[0]), kv[0]))
        out[f] = [{"value": v, "count": n} for v, n in items[:limit]]

    return {
        "fields": {f: out[f] for f in wanted},
        "total": {f: len(out[f]) for f in wanted},
        "origin": {f: dict(origin[f]) for f in wanted},
        "basis": "历史日记账 + 系统已录入单据；按出现次数降序，前端输入关键字做包含匹配",
    }
