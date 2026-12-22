#!/usr/bin/env python3
"""已审批单据过账引擎：把 entries.json 中 approved 单据写入派生 CSV。

设计原则：
1. 不改动 staging / drafts 下由导入器生成的原始文件，全部写入 data/derived/；
2. 每行带 entry_id 与 source_kind，重复执行不产生重复数据（幂等）；
3. 合同大表、工资表按 id / 姓名覆盖同键原始行（replace=是），其余类型追加；
4. 报表、驾驶舱、年度预估统一通过 combined_rows() 合并读取。

单据 approved -> 自动过账；也可通过 /api/entries/post 手工补跑历史单据。
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

from engine.data_range import filter_rows
from engine.entry_engine import DATA, load_entries, save_entries, now

ROOT = DATA.parent
DERIVED = DATA / "derived"

LEDGER_HEADER = [
    "entry_id", "source_kind", "source_ref", "bank", "period", "counterparty",
    "summary", "subject", "form", "company", "dept_category", "year",
    "income", "expense", "note",
]
CONTRACT_HEADER = [
    "entry_id", "source_kind", "replace", "id", "source_ref", "project_status",
    "accounting_type", "completed_month", "exec_month", "contract_year",
    "company", "project_name", "contract_type", "is_new_client", "region",
    "sales", "media", "payee",
    "total_amount", "receivable", "receivable_due", "received", "received_date",
    "received_month", "unpaid",
    "cost_vendor", "cost_total", "cost_due", "cost_due_date", "cost_paid",
    "cost_paid_date", "unpaid_pay",
    "gross_profit", "biz_line", "client_type", "note",
]
EXEC_HEADERS = {
    "ai": ["entry_id", "source_kind", "source_ref", "biz_line", "CRM确认单项目名称",
           "项目", "销售", "优化词语", "露出信息", "合同服务时间", "实际服务时间",
           "是否完成", "col9", "col10"],
    "outdoor": ["entry_id", "source_kind", "source_ref", "biz_line", "CRM确认单项目名称",
                "项目", "销售", "负责媒介", "签约主体", "发布城市", "媒体形式",
                "合同发布时间", "实际发布时间", "发布情况"],
    "online": ["entry_id", "source_kind", "source_ref", "biz_line", "CRM确认单项目名称",
               "销售", "项目", "crm合同提交时间", "执行时间", "媒体发文成本（元）"],
}
SALARY_HEADER = [
    "entry_id", "source_kind", "replace", "period", "source_ref", "company",
    "position", "name", "base_salary", "post_salary", "allowance",
    "functional_performance", "bonus", "monthly_wage", "actual_days",
    "full_attendance_bonus", "absent_deduction", "sick_deduction",
    "late_hour_deduction", "travel_allowance", "gross_pay", "other_deduction",
    "social_insurance", "housing_fund", "declared_wage", "individual_tax",
    "finance_performance", "commission", "performance_bonus", "net_pay", "note",
]

DERIVED_MAP = {
    "ledger.csv": "ledger_entries.csv",
    "contract.csv": "contract_entries.csv",
    "salary_legacy.csv": "salary_entries.csv",
    "exec_ai.csv": "exec_ai_entries.csv",
    "exec_outdoor.csv": "exec_outdoor_entries.csv",
    "exec_online.csv": "exec_online_entries.csv",
}
REPLACE_KEY = {
    "contract_entries.csv": "id",
    "salary_entries.csv": "name",
}


def num(v) -> float:
    try:
        return float(str(v or "").replace(",", "").replace("¥", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0


def text(v) -> str:
    return "" if v is None else str(v).strip()


def norm_biz(v) -> str:
    """统一业务线编码：中文/英文都归到 ai / outdoor / online。"""
    value = text(v).lower()
    if value in ("线上", "online", "网络"):
        return "online"
    if value in ("ai", "人工智能"):
        return "ai"
    return "outdoor"


def period_of(kind: str, values: dict) -> str:
    keys = {
        "银行流水": ("date",), "现金收支": ("date",), "付款登记": ("pay_date",),
        "合同大表": ("completed_month", "received_month", "exec_month"),
        "项目执行台账": ("completed_month", "exec_month"),
        "线上框架执行": ("month",), "推广费用": ("month",),
        "工资表": ("period",), "成本与分摊": ("period",),
    }.get(kind, ())
    for key in keys:
        value = text(values.get(key))
        if len(value) >= 7 and value[4:5] in ("-", "/"):
            return value[:7].replace("/", "-")
    return ""


def _ledger_row(entry: dict, values: dict, suffix: str = "") -> dict:
    kind = entry["kind"]
    note = text(values.get("note"))
    row = {
        "entry_id": entry["id"] + suffix, "source_kind": kind,
        "source_ref": f"系统录入:{entry['id']}{suffix}", "bank": "", "period": "",
        "counterparty": "", "summary": "", "subject": "", "form": "", "company": "未标注",
        "dept_category": "未标注", "year": "", "income": "", "expense": "", "note": note,
    }
    if kind == "银行流水":
        row.update({
            "bank": text(values.get("bank_account")),
            "period": text(values.get("date")),
            "counterparty": text(values.get("counterparty")),
            "summary": text(values.get("summary")),
            "subject": text(values.get("subject")) or "银行收支",
            "form": "银行", "company": text(values.get("company")) or "未标注",
            "dept_category": text(values.get("dept_category")) or "未标注",
            "year": text(values.get("date")),
            "income": values.get("income") or "", "expense": values.get("expense") or "",
        })
    elif kind == "现金收支":
        direction = text(values.get("direction"))
        row.update({
            "bank": "现金", "period": text(values.get("date")),
            "summary": text(values.get("reason")), "subject": "现金收支", "form": "现金",
            "year": text(values.get("date")),
            "income": values.get("amount") if direction == "收" else "",
            "expense": values.get("amount") if direction == "支" else "",
            "note": f"经办人：{text(values.get('handler'))}；{note}".strip("；"),
        })
    elif kind == "付款登记":
        row.update({
            "bank": text(values.get("bank_account")), "period": text(values.get("pay_date")),
            "counterparty": text(values.get("payee")),
            "summary": f"付款-{text(values.get('project'))}",
            "subject": "付款", "form": "银行付款", "year": text(values.get("pay_date")),
            "expense": values.get("amount") or "",
            "note": f"合同：{text(values.get('contract_id'))}；{note}".strip("；"),
        })
    elif kind == "推广费用":
        month = text(values.get("month"))
        row.update({
            "period": f"{month}-01", "summary": text(values.get("fee_item")),
            "subject": text(values.get("fee_item")), "form": "推广费用",
            "dept_category": text(values.get("biz_line")) or "未标注",
            "year": f"{month}-01", "expense": values.get("amount") or "",
            "note": f"经办人：{text(values.get('handler'))}；{note}".strip("；"),
        })
    elif kind == "线上框架执行":
        month = text(values.get("month"))
        is_cost = suffix == "#2"
        row.update({
            "period": f"{month}-01",
            "summary": text(values.get("cost_item")) if is_cost else text(values.get("project")),
            "subject": text(values.get("cost_item")) if is_cost else "线上框架执行收入",
            "form": "线上框架成本" if is_cost else "线上框架收入",
            "dept_category": "线上", "year": f"{month}-01",
            "expense": values.get("cost_amount") if is_cost else "",
            "income": "" if is_cost else values.get("exec_amount") or "",
            "note": f"供应商：{text(values.get('vendor'))}；{note}".strip("；"),
        })
    elif kind == "成本与分摊":
        month = text(values.get("period"))
        row.update({
            "period": f"{month}-01", "summary": text(values.get("fee_type")),
            "subject": text(values.get("fee_type")), "form": "成本分摊",
            "dept_category": text(values.get("dept")) or "未标注",
            "year": f"{month}-01", "expense": values.get("amount") or "",
            "note": f"分摊方式：{text(values.get('alloc_method'))}；{note}".strip("；"),
        })
    row["source_ref"] += f"::{row['period']}"
    return row


def _contract_row(entry: dict, values: dict) -> dict:
    """合同登记表（新设计版）→ 合同大表行。

    2026-12-11 起录入字段改为「收款方/成本方」两组对称结构，
    这里逐列映射到大表列，未填的派生字段（未回款/未付款/利润）自动计算。
    """
    # 新模板无「合同编号」字段：用「项目名+回款主体+归属月份」拼稳定键，
    # 既便于追溯，也避免 id 为空串波及 combined_rows 的替换逻辑。
    #
    # 2026-12-11 修：这个键**必须带上单据号**。同一个项目同一个月经常有多笔
    # （媒体成本按资源方分批付款，实测「养固健在地化项目」一个月有 70 笔），
    # 只用「项目|收款方|月份」会让这 70 笔共用一个键，过账时按同键替换，
    # 最后只剩 1 行、丢掉 69 笔成本。数据录入是「一单一行」，键就到单据级。
    cid = text(values.get("contract_id"))
    if not cid:
        parts = [text(values.get("project_name")), text(values.get("payee")),
                 text(values.get("received_month")) or text(values.get("completed_month"))
                 or text(values.get("exec_month"))]
        base = "|".join(p for p in parts if p)
        cid = f"{base}::{entry['id']}" if base else text(entry.get("id"))
    total = num(values.get("total_amount"))
    cost = num(values.get("cost_amount"))
    received = num(values.get("received"))
    unpaid = values.get("unpaid")
    unpaid = num(unpaid) if text(unpaid) else round(total - received, 2)
    cost_paid = num(values.get("cost_paid"))
    unpaid_pay = values.get("unpaid_pay")
    unpaid_pay = num(unpaid_pay) if text(unpaid_pay) else round(cost - cost_paid, 2)
    gross = values.get("gross_profit")
    gross = num(gross) if text(gross) else round(total - cost, 2)
    return {
        "entry_id": entry["id"], "source_kind": entry["kind"], "replace": "是",
        "id": cid, "source_ref": f"系统录入:{entry['id']}",
        "project_status": text(values.get("project_status")),
        "accounting_type": text(values.get("accounting_type")),
        "completed_month": text(values.get("completed_month")),
        "exec_month": text(values.get("exec_month")),
        "contract_year": text(values.get("contract_year")),
        "company": text(values.get("company")),
        "project_name": text(values.get("project_name")),
        "contract_type": text(values.get("contract_type")),
        "is_new_client": "", "region": "", "sales": text(values.get("sales")),
        "media": text(values.get("media")),
        "payee": text(values.get("payee")),
        "total_amount": total,
        "receivable": num(values.get("receivable")),
        "receivable_due": text(values.get("receivable_due")),
        "received": received,
        "received_date": text(values.get("received_date")),
        "received_month": text(values.get("received_month")),
        "unpaid": unpaid,
        "cost_vendor": text(values.get("cost_vendor")),
        "cost_total": cost,
        "cost_due": num(values.get("cost_due")),
        "cost_due_date": text(values.get("cost_due_date")),
        "cost_paid": cost_paid,
        "cost_paid_date": text(values.get("cost_paid_date")),
        "unpaid_pay": unpaid_pay,
        "gross_profit": gross,
        "biz_line": text(values.get("biz_line")),
        "client_type": text(values.get("client_type")),
        "note": text(values.get("note")),
    }


def _exec_row(entry: dict, values: dict) -> dict:
    biz = norm_biz(values.get("biz_line"))
    base = {
        "entry_id": entry["id"], "source_kind": entry["kind"],
        "source_ref": f"系统录入:{entry['id']}::{text(values.get('project'))}",
        "biz_line": biz, "CRM确认单项目名称": text(values.get("crm_project")),
        "项目": text(values.get("project")), "销售": text(values.get("sales")),
    }
    if biz == "ai":
        base.update({"优化词语": text(values.get("media_form")), "露出信息": "",
                     "合同服务时间": "", "实际服务时间": text(values.get("actual_time")),
                     "是否完成": text(values.get("status"))})
    elif biz == "outdoor":
        base.update({"负责媒介": "", "签约主体": "", "发布城市": "",
                     "媒体形式": text(values.get("media_form")), "合同发布时间": "",
                     "实际发布时间": text(values.get("actual_time")),
                     "发布情况": text(values.get("status"))})
    else:
        base.update({"crm合同提交时间": "", "执行时间": text(values.get("actual_time")),
                     "媒体发文成本（元）": ""})
    return base


def _salary_row(entry: dict, values: dict) -> dict:
    monthly = num(values.get("monthly_wage"))
    perf = num(values.get("performance"))
    commission = num(values.get("commission"))
    bonus = num(values.get("bonus"))
    other = num(values.get("other_deduction"))
    social = num(values.get("social_insurance"))
    fund = num(values.get("housing_fund"))
    tax = num(values.get("individual_tax"))
    net = num(values.get("net_pay"))
    declared = round(net + social + fund + tax, 2)  # 由实发反推申报，避免实发差额噪音
    gross = monthly
    return {
        "entry_id": entry["id"], "source_kind": entry["kind"], "replace": "是",
        "period": text(values.get("period")),
        "source_ref": f"系统录入:{entry['id']}::{text(values.get('period'))}",
        "company": text(values.get("company")), "position": "", "name": text(values.get("name")),
        "base_salary": "", "post_salary": "", "allowance": "",
        "functional_performance": "", "bonus": bonus, "monthly_wage": monthly,
        "actual_days": values.get("actual_days") or "", "full_attendance_bonus": 0,
        "absent_deduction": 0, "sick_deduction": 0, "late_hour_deduction": 0,
        "travel_allowance": 0, "gross_pay": gross, "other_deduction": other,
        "social_insurance": social, "housing_fund": fund, "declared_wage": declared,
        "individual_tax": tax, "finance_performance": perf, "commission": commission,
        "performance_bonus": bonus, "net_pay": net, "note": text(values.get("note")),
    }


MAPPERS = {
    "银行流水": ("ledger_entries.csv", LEDGER_HEADER, lambda e, v: [_ledger_row(e, v)]),
    "现金收支": ("ledger_entries.csv", LEDGER_HEADER, lambda e, v: [_ledger_row(e, v)]),
    "付款登记": ("ledger_entries.csv", LEDGER_HEADER, lambda e, v: [_ledger_row(e, v)]),
    "推广费用": ("ledger_entries.csv", LEDGER_HEADER, lambda e, v: [_ledger_row(e, v)]),
    "成本与分摊": ("ledger_entries.csv", LEDGER_HEADER, lambda e, v: [_ledger_row(e, v)]),
    "线上框架执行": ("ledger_entries.csv", LEDGER_HEADER,
                 lambda e, v: [_ledger_row(e, v), _ledger_row(e, v, "#2")]),
    "合同大表": ("contract_entries.csv", CONTRACT_HEADER, _contract_row),
    "项目执行台账": (None, None, _exec_row),
    "工资表": ("salary_entries.csv", SALARY_HEADER, _salary_row),
}


def _read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _write_csv(path: Path, header: list[str], rows: list[dict]) -> None:
    DERIVED.mkdir(parents=True, exist_ok=True)
    exists = path.exists() and path.stat().st_size > 0
    with path.open("a", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in header})


def derived_rows(derived_name: str) -> list[dict]:
    """读取单个派生 CSV（供草稿统计等无需合并原始文件的场景使用）。"""
    return _read_csv(DERIVED / derived_name)


def derived_count(staging_name: str) -> int:
    name = DERIVED_MAP.get(staging_name)
    return len(derived_rows(name)) if name else 0


def combined_rows(staging_name: str, base_dir: Path | None = None,
                  all_years: bool = False) -> list[dict]:
    """读取原始 CSV + 已过账派生 CSV；合同/工资按同键替换而非追加。

    base_dir 传 drafts 时自动把 contract.csv 映射到 contract_draft.csv。
    all_years=True 时跳过 2026 起始期间过滤，用于应收/应付累计余额等
    必须纳入往年遗留合同的场景（默认仍过滤，保持其他报表展示范围不变）。
    """
    base = base_dir or ROOT / "data" / "staging"
    primary = staging_name
    if base_dir is not None:
        primary = {"contract.csv": "contract_draft.csv", "ledger.csv": "ledger_draft.csv"}.get(
            staging_name, staging_name)
    rows = _read_csv(base / primary)
    derived_name = DERIVED_MAP.get(staging_name)
    if not derived_name:
        return rows if all_years else filter_rows(rows, staging_name)
    extra = _read_csv(DERIVED / derived_name)
    key = REPLACE_KEY.get(derived_name)
    if key:
        # 空键绝不能进替换集合：原始大表若无该列（如 contract.csv 无 id 列），
        # 每行取值都是空串，一旦空串被当成「要替换」，整张表会被清空。
        replaced = {text(r.get(key)) for r in extra
                    if text(r.get("replace")) in ("是", "1", "true") and text(r.get(key))}
        if replaced:
            rows = [r for r in rows if text(r.get(key)) not in replaced]
    # 数据起始期间过滤：原始文件保留，只在读取层隐藏 2026-01 之前的数据
    return (rows + extra) if all_years else filter_rows(rows + extra, staging_name)


def posted_summary() -> dict:
    doc = load_entries()
    items = [e for e in doc["entries"] if e.get("posted")]
    by_kind: dict[str, int] = {}
    for e in items:
        by_kind[e["kind"]] = by_kind.get(e["kind"], 0) + 1
    return {"total": len(items), "by_kind": by_kind,
            "derived_dir": str(DERIVED.relative_to(ROOT))}


def post_approved_entries() -> dict:
    """把尚未过账的 approved 单据写入派生 CSV，返回本次过账统计。"""
    doc = load_entries()
    posted: list[dict] = []
    skipped: list[dict] = []
    files: dict[str, int] = {}
    changed = False

    for entry in doc["entries"]:
        if entry.get("status") != "approved" or entry.get("posted"):
            continue
        mapper = MAPPERS.get(entry["kind"])
        if not mapper:
            skipped.append({"id": entry["id"], "reason": "该类型暂不参与报表联动"})
            continue
        filename, header, fn = mapper
        values = entry.get("values") or {}
        generated = fn(entry, values)
        if isinstance(generated, dict):
            generated = [generated]
        if filename is None:  # 项目执行台账按业务线分流
            biz = norm_biz(values.get("biz_line"))
            filename = f"exec_{biz}_entries.csv"
            header = EXEC_HEADERS[biz]
        existing = _read_csv(DERIVED / filename)
        seen = {text(r.get("entry_id")) for r in existing}
        fresh = [r for r in generated if text(r.get("entry_id")) not in seen]
        if fresh:
            _write_csv(DERIVED / filename, header, fresh)
            files[filename] = files.get(filename, 0) + len(fresh)
        entry["posted"] = True
        entry["posted_at"] = now()
        entry["period"] = period_of(entry["kind"], values)
        entry["postings"] = [{"file": filename, "rows": len(fresh),
                              "period": entry["period"], "reused": len(generated) - len(fresh)}]
        entry.setdefault("history", []).append({"at": now(), "user": "system", "action": "post_to_report"})
        posted.append({"id": entry["id"], "kind": entry["kind"],
                       "period": entry["period"], "rows": len(fresh)})
        changed = True

    if changed:
        doc["version"] = "2026-12-01-entry-02"
        save_entries(doc)
    return {"posted": posted, "posted_count": len(posted), "skipped": skipped,
            "files": files, "summary": posted_summary()}


def reindex() -> dict:
    """重建所有派生 CSV：用于模板字段升级后重算历史已过账单据。"""
    DERIVED.mkdir(parents=True, exist_ok=True)
    for name in ("ledger_entries.csv", "contract_entries.csv", "salary_entries.csv",
                 "exec_ai_entries.csv", "exec_outdoor_entries.csv", "exec_online_entries.csv"):
        path = DERIVED / name
        if path.exists():
            backup = path.with_suffix(".csv.bak")
            path.replace(backup)
    doc = load_entries()
    for entry in doc["entries"]:
        if entry.get("posted"):
            entry["posted"] = False
            entry.pop("postings", None)
    save_entries(doc)
    return post_approved_entries()
