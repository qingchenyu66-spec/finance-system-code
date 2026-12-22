#!/usr/bin/env python3
"""出纳发票明细 / 汇总报表引擎（CRM 发票数据）。

数据源：
  - data/staging/crm_invoice.csv        CRM 发票实体
  - data/staging/crm_sales_contract.csv CRM 销售合同（发票 orderId → 合同 crm_id）

取数范围：2026-12-01 起（config/data_range.json 的 invoice_report.start，独立于系统
2026-01 起始范围；仅本报表生效，原发票草稿页与其他 CRM 抓取保持不变）。

数据源补充：
  - data/staging/crm_invoice_detail.csv CRM 开票明细子表 e__kpmx（按 c__InvoiceId 关联发票）

字段映射（用户 2026-12-09 最终拍板）：
  财务实际开票日期 = c__caiwushijikaipiaoriqi（财务实际开票日期，不是申请日期 invoiceDate）
  开票公司         = c__qianyuegongsi（开票公司（新）），回退 c__kpgs
  客户开票公司     = c__kehukaipiaogongsi（客户开票公司全称，不是 accountId 客户名称简称）
  开票类型         = invoiceType
  开票内容         = 开票明细子表 c__kpnr（广告发布费/技术服务费等），回退主表 c__kaipiaoneirong
  发票号           = invoiceNumber
  销售金额         = c__caiwukaipiaojine（财务开票金额）
  价税合计         = invoiceMoney
  税额             = 价税合计 − 销售金额
  领票销售名称     = createdBy 前半段（姓名）

汇总表按开票公司汇总所选期间的金额，并给出 2026-12 起全年三项合计。

2026-12-10 同号多行规则（用户拍板）：
  - 发票号不是唯一键，明细行用 CRM 记录 ID / 手工记录 ID 区分；
  - 同一发票号允许多行，明细与汇总全部按行计入，不再按发票号合并；
  - 手工补录的「关联CRM记录」只覆盖对应那一条 CRM 记录，其他同号行不受影响；
  - 同一发票号合计税额与「价税合计−销售金额」有分币尾差时，尾差归入该号最后一行。

本引擎只读，不修改任何源文件。
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
STAGING = ROOT / "data" / "staging"
CONFIG = ROOT / "config" / "data_range.json"

DETAIL_COLUMNS = ["财务实际开票日期", "开票公司", "客户开票公司", "开票类型", "开票内容",
                  "发票号", "销售金额", "税额", "价税合计", "领票销售名称"]
SUMMARY_COLUMNS = ["开票公司", "销售金额", "税额", "价税合计",
                   "全年销售金额", "全年税额", "全年价税合计"]


def _load(name: str) -> list[dict]:
    path = STAGING / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        import csv
        return list(csv.DictReader(fh))


def _num(v) -> float:
    s = str(v or "").strip().replace(",", "")
    try:
        return float(s)
    except ValueError:
        return 0.0


def _round(v: float) -> float:
    return round(v + 1e-9, 2)


def _head(v) -> str:
    """CRM 关联字段格式「名称|id」，取前半段名称。"""
    return str(v or "").split("|")[0].strip()


def _tail(v) -> str:
    """CRM 关联字段格式「名称|id」，取后半段 id。"""
    s = str(v or "")
    return s.split("|")[1].strip() if "|" in s else ""


def report_start() -> str:
    """本报表起始日期，默认 2026-12-01。"""
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cfg = {}
    return str((cfg.get("invoice_report") or {}).get("start") or "2026-12-01")


def _manual_rows() -> list[dict]:
    """手工补录发票列表；文件不存在或读取失败时返回空列表。"""
    try:
        from engine.invoice_manual_engine import list_manual
        return list_manual()
    except Exception:
        return []


def _detail_map() -> dict[str, list[dict]]:
    """CRM 开票明细子表 c__InvoiceId（发票 crm_id）→ 明细行列表。"""
    out: dict[str, list[dict]] = defaultdict(list)
    for d in _load("crm_invoice_detail.csv"):
        invoice_id = _tail(d.get("c__InvoiceId"))
        if not invoice_id:
            continue
        out[invoice_id].append({
            "content": str(d.get("c__kpnr") or "").strip(),
            "amount": _num(d.get("c__kaipiaojine")),
        })
    return out


def _apply_invoice_tail(rows: list[dict]) -> None:
    """同一发票号合计税额对平「价税合计−销售金额」，分币尾差归入最后一行。

    仅在存在分币差异时调整，正常行不动；调整金额记在 _tail_adjust 便于核对。
    """
    groups: dict[str, list[dict]] = defaultdict(list)
    for r in rows:
        if r.get("发票号"):
            groups[str(r["发票号"])].append(r)
    for group in groups.values():
        gross = _round(sum(r["价税合计"] for r in group))
        sale = _round(sum(r["销售金额"] for r in group))
        target = _round(gross - sale)
        current = _round(sum(r["税额"] for r in group))
        diff = _round(target - current)
        if abs(diff) < 0.005:
            continue
        last = max(group, key=lambda r: (r["财务实际开票日期"], r.get("_key", "")))
        last["税额"] = _round(last["税额"] + diff)
        last["_tail_adjust"] = diff


def detail_rows() -> list[dict]:
    """2026-12 起的发票明细，按财务实际开票日期升序。

    2026-12-09 字段口径：
      - 日期用「财务实际开票日期」c__caiwushijikaipiaoriqi，不是开票申请日期；
      - 客户开票公司用 c__kehukaipiaogongsi 全称，不是 accountId（客户名称简称）；
      - 开票公司用 c__qianyuegongsi「开票公司（新）」，不是销售合同所属公司；
      - 开票内容从开票明细子表 e__kpmx 的 c__kpnr 取（广告发布费/技术服务费等）。

    2026-12-10 同号多行：发票号不是唯一键，CRM 行按 crm_id、手工行按记录ID 区分；
    同一发票号允许多行，不再按发票号合并。
    """
    details = _detail_map()
    start = report_start()
    out = []
    for r in _load("crm_invoice.csv"):
        # 财务实际开票日期优先；缺失时不再用申请日期代替，避免漏抓/错位
        d = str(r.get("c__caiwushijikaipiaoriqi") or "")[:10]
        if not d or d < start:
            continue
        crm_id = str(r.get("crm_id") or "").strip()
        sale = _num(r.get("c__caiwukaipiaojine"))
        gross = _num(r.get("invoiceMoney"))
        inv_detail = details.get(crm_id, [])
        # 开票内容：子表多条时用「/」连接去重；子表为空时回退到主表 c__kaipiaoneirong
        contents = []
        for x in inv_detail:
            if x["content"] and x["content"] not in contents:
                contents.append(x["content"])
        if not contents and str(r.get("c__kaipiaoneirong") or "").strip():
            contents = [str(r.get("c__kaipiaoneirong") or "").strip()]
        out.append({
            "财务实际开票日期": d,
            "开票公司": str(r.get("c__qianyuegongsi") or r.get("c__kpgs") or "").strip(),
            "客户开票公司": str(r.get("c__kehukaipiaogongsi") or "").strip(),
            "开票类型": str(r.get("invoiceType") or ""),
            "开票内容": "/".join(contents),
            "发票号": str(r.get("invoiceNumber") or ""),
            "销售金额": _round(sale),
            "税额": _round(gross - sale),
            "价税合计": _round(gross),
            "领票销售名称": _head(r.get("createdBy")),
            "_key": "crm:" + crm_id if crm_id else "crm:" + str(len(out)),
            "_source": "crm",
            "_crm_id": crm_id,
            "_record_id": "",
            "_target": "",
        })

    # 手工补录：按记录ID区分；有关联CRM记录时只覆盖对应那一条 CRM 行
    overrides: dict[str, dict] = {}
    extras: list[dict] = []
    for m in _manual_rows():
        if not m.get("发票号"):
            continue
        row = {k: m.get(k, "") for k in DETAIL_COLUMNS}
        row["财务实际开票日期"] = str(row.get("财务实际开票日期") or "")[:10]
        row["销售金额"] = _num(row["销售金额"])
        row["税额"] = _num(row["税额"])
        row["价税合计"] = _num(row["价税合计"])
        if not row["财务实际开票日期"] or row["财务实际开票日期"] < start:
            continue
        record_id = str(m.get("记录ID") or "").strip()
        target = str(m.get("关联CRM记录") or "").strip()
        row.update({
            "_key": "manual:" + (record_id or row["发票号"]),
            "_source": "manual",
            "_crm_id": target,
            "_record_id": record_id,
            "_target": target,
        })
        if target:
            overrides[target] = row
        else:
            extras.append(row)

    final = []
    for row in out:
        crm_id = row.get("_crm_id") or ""
        if crm_id and crm_id in overrides:
            replaced = overrides.pop(crm_id)
            replaced["_crm_id"] = crm_id
            final.append(replaced)
        else:
            final.append(row)
    # CRM 已不存在但手工覆盖仍保留的记录，也按手工行追加，避免数据丢失
    final.extend(overrides.values())
    final.extend(extras)

    _apply_invoice_tail(final)
    final.sort(key=lambda x: (x["财务实际开票日期"], x["发票号"], x.get("_key", "")))
    return final


def build(start: str | None = None, end: str | None = None,
          year: str | None = None, month: str | None = None) -> dict:
    """按日期条件生成明细与汇总。

    start/end 为 YYYY-MM-DD；year/month 用于年/月筛选（month 可为 1-12）。
    汇总表的「全年」列始终取 2026-12 起的全部数据，不受筛选影响。
    """
    rows = detail_rows()
    start = str(start or "")[:10]
    end = str(end or "")[:10]
    if year:
        start = f"{int(year):04d}-01-01"
        end = f"{int(year):04d}-12-31"
    if month:
        m = int(month)
        if year:
            y = int(year)
        elif len(start) >= 4:
            y = int(start[:4])
        else:
            y = int(report_start()[:4])
        start = f"{y:04d}-{m:02d}-01"
        # 计算该月最后一天
        mm = m
        if mm == 12:
            next_d = date(y + 1, 1, 1)
        else:
            next_d = date(y, mm + 1, 1)
        from datetime import timedelta
        end = (next_d - timedelta(days=1)).isoformat()
    if start or end:
        rows = [r for r in rows if (not start or r["财务实际开票日期"] >= start)
                and (not end or r["财务实际开票日期"] <= end)]
    # 筛选后按同发票号重新对平尾差，保证当前视图内该号合计也对
    _apply_invoice_tail(rows)

    # 全年合计（2026-12 起全部）
    all_rows = detail_rows()
    year_by_company = defaultdict(lambda: {"sale": 0.0, "tax": 0.0, "gross": 0.0})
    for r in all_rows:
        c = year_by_company[r["开票公司"]]
        c["sale"] += r["销售金额"]
        c["tax"] += r["税额"]
        c["gross"] += r["价税合计"]

    period_by_company = defaultdict(lambda: {"sale": 0.0, "tax": 0.0, "gross": 0.0})
    for r in rows:
        c = period_by_company[r["开票公司"]]
        c["sale"] += r["销售金额"]
        c["tax"] += r["税额"]
        c["gross"] += r["价税合计"]

    summary = []
    for company in sorted(set(period_by_company) | set(year_by_company)):
        p = period_by_company.get(company, {"sale": 0.0, "tax": 0.0, "gross": 0.0})
        y = year_by_company.get(company, {"sale": 0.0, "tax": 0.0, "gross": 0.0})
        summary.append({
            "开票公司": company,
            "销售金额": _round(p["sale"]), "税额": _round(p["tax"]), "价税合计": _round(p["gross"]),
            "全年销售金额": _round(y["sale"]), "全年税额": _round(y["tax"]),
            "全年价税合计": _round(y["gross"]),
        })
    summary.sort(key=lambda x: (-x["销售金额"], x["开票公司"]))

    return {
        "start": report_start(),
        "filter": {"start": start, "end": end, "year": year, "month": month},
        "detail_columns": DETAIL_COLUMNS,
        "detail_rows": rows,
        "summary_columns": SUMMARY_COLUMNS,
        "summary_rows": summary,
        "total": {
            "sale": _round(sum(r["销售金额"] for r in rows)),
            "tax": _round(sum(r["税额"] for r in rows)),
            "gross": _round(sum(r["价税合计"] for r in rows)),
        },
        "manual_rows": _manual_rows(),
        "tail_adjusted": sum(1 for r in rows if r.get("_tail_adjust")),
        "source": "CRM Invoice（crm_invoice.csv）+ 开票明细子表（e__kpmx）+ 手工补录",
        "note": f"仅取 {report_start()} 起财务实际开票日期的 CRM 发票；客户开票公司取全称、开票公司取「开票公司（新）」、开票内容取开票明细子表；税额=价税合计−销售金额。同一发票号允许多行、全部按行计入；同号分币尾差归入该号最后一行。",
    }
