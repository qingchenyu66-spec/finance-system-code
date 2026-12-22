#!/usr/bin/env python3
"""把 CRM 同步数据映射为财务系统草稿（不直接入账）。

输出 data/drafts/：
  crm_approval.csv        统一审批台账（五类审批）
  contract_draft.csv      合同主表草稿
  ledger_draft.csv        流水草稿（回款 / 媒介付款 / 报销）
  invoice_draft.csv       销售发票草稿
  expense_claim_draft.csv 报销单草稿
  crm_lead_draft.csv      线索草稿
  draft_report.json       数量、金额与数据质量提示
"""
from __future__ import annotations

import csv
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT / "data" / "staging"
OUT = ROOT / "data" / "drafts"

REF_ID = re.compile(r"\|[0-9a-f]{3}-[0-9a-f-]{30,}$", re.I)


def load(key: str) -> list[dict]:
    path = STAGING / f"crm_{key}.json"
    if not path.exists():
        return []
    return json.loads(path.read_text(encoding="utf-8"))


def ref_name(value: str | None) -> str:
    """引用字段形如 '名称|027-uuid'，只取名称。"""
    if not value:
        return ""
    return REF_ID.sub("", str(value)).strip()


def ref_id(value: str | None) -> str:
    if not value:
        return ""
    m = REF_ID.search(str(value))
    return m.group(0)[1:] if m else ""


def amount(value: str | None) -> float:
    if not value:
        return 0.0
    text = str(value).replace(",", "").strip()
    if text.startswith("(") and text.endswith(")"):
        text = "-" + text[1:-1]
    try:
        return round(float(text), 2)
    except ValueError:
        return 0.0


def month(value: str | None) -> str:
    if not value:
        return ""
    m = re.match(r"(\d{4})-(\d{2})", str(value))
    return f"{m.group(1)}-{m.group(2)}-01" if m else ""


def write_csv(name: str, header: list[str], rows: list[dict]) -> None:
    # 每类草稿独立财务状态字段（复核意见第4点）：pending 表示待人工核对，不代表已入账
    if "draft_status" not in header:
        header = header + ["draft_status"]
    for r in rows:
        if "draft_status" not in r:
            r["draft_status"] = "pending"
    with (OUT / name).open("w", encoding="utf-8-sig", newline="") as fh:
        writer = csv.DictWriter(fh, fieldnames=header, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def build_approval(sales, media, payments, expenses, invoices) -> list[dict]:
    rows = []
    for r in sales:
        rows.append({
            "crm_id": r["crm_id"], "approval_type": "sales_contract",
            "applicant": ref_name(r.get("createdBy")),
            "customer_name": ref_name(r.get("accountId.accountName")) or r.get("orderName", ""),
            "project_name": r.get("c__xuqiuquerendanhulianwang.c__xiangmumingcheng", ""),
            "amount": amount(r.get("total")), "paid_amount": amount(r.get("paid")),
            "due_date": r.get("orderDate", ""), "status": r.get("state", ""),
            "approved_at": r.get("latestAuditTime", ""), "draft_status": "pending",
            "source_ref": f"CRM:SalesOrder:{r.get('c__hetongbianhao','')}",
        })
    for r in media:
        rows.append({
            "crm_id": r["crm_id"], "approval_type": "media_contract",
            "applicant": ref_name(r.get("owningUser")),
            "customer_name": ref_name(r.get("c__ziyuanfangmingcheng")),
            "project_name": ref_name(r.get("c__xiangmumingcheng")) or ref_name(r.get("c__hulianwangxiangmumingcheng")),
            "amount": amount(r.get("c__hetongzonge")), "paid_amount": amount(r.get("c__yifujine")),
            "due_date": r.get("c__zuiwanfukuanriqi", ""), "status": r.get("state", ""),
            "approved_at": r.get("createdOn", ""), "draft_status": "pending",
            "source_ref": f"CRM:e__zyht:{r.get('c__hetongbianhao','')}",
        })
    for r in payments:
        rows.append({
            "crm_id": r["crm_id"], "approval_type": "media_payment",
            "applicant": ref_name(r.get("createdBy")),
            "customer_name": ref_name(r.get("c__ziyuanfang")),
            "project_name": ref_name(r.get("c__xiangmumingcheng")) or ref_name(r.get("c__xiangmumingchenghulianwang")),
            "amount": amount(r.get("c__benciyingfujine")),
            "paid_amount": amount(r.get("c__shijifukuanjine")),
            "due_date": r.get("c__shijifukuanriqi", ""),
            "status": r.get("c__fukuanzhuangtai", "") or "待确认",
            "approved_at": r.get("createdOn", ""), "draft_status": "pending",
            "source_ref": f"CRM:e__yfkx:{r['crm_id']}",
        })
    for r in expenses:
        rows.append({
            "crm_id": r["crm_id"], "approval_type": "expense",
            "applicant": ref_name(r.get("createdBy")),
            "customer_name": ref_name(r.get("c__kehu")),
            "project_name": ref_name(r.get("c__xiangmuhuwai")) or ref_name(r.get("c__xiangmuhulianwang")),
            "amount": amount(r.get("c__baoxiaojine")), "paid_amount": 0.0,
            "due_date": "", "status": r.get("state", ""),
            "approved_at": r.get("createdOn", ""), "draft_status": "pending",
            "source_ref": f"CRM:e__grbx:{r['crm_id']}",
        })
    for r in invoices:
        rows.append({
            "crm_id": r["crm_id"], "approval_type": "invoice",
            "applicant": ref_name(r.get("createdBy")),
            "customer_name": ref_name(r.get("accountId")),
            "project_name": ref_name(r.get("orderId")),
            "amount": amount(r.get("invoiceMoney")), "paid_amount": 0.0,
            "due_date": r.get("invoiceDate", ""), "status": r.get("invoiceStatus", ""),
            "approved_at": r.get("invoiceDate", ""), "draft_status": "pending",
            "source_ref": f"CRM:Invoice:{r.get('invoiceNumber') or r['crm_id']}",
        })
    return rows


def build_contracts(sales, media) -> tuple[list[dict], list[dict]]:
    rows, warnings = [], []
    for r in sales:
        gp = amount(r.get("c__xuqiuquerendan.c__shijilirun")) or amount(
            r.get("c__xuqiuquerendanhulianwang.c__maolirun"))
        rows.append({
            "id": r.get("c__hetongbianhao") or r["crm_id"],
            "project_status": r.get("c__shifouquxiao", ""),
            "accounting_type": "销售合同",
            "company": r.get("c__suoshugongsi", ""),
            "project_name": r.get("orderName", "") or ref_name(r.get("accountId.accountName")),
            "contract_type": "销售",
            "is_new_client": "", "region": r.get("accountId.c__toufangchengshi", ""),
            "sales": ref_name(r.get("c__guanlianxiansuo.owningUser")) or ref_name(r.get("createdBy")),
            "media": "", "payee": "",
            "total_amount": amount(r.get("total")),
            "receivable": amount(r.get("unpaid")),
            "receivable_due": "", "received": amount(r.get("paid")), "received_month": "",
            "cost_vendor": "", "cost_total": 0, "cost_paid": 0, "cost_due": "",
            "unsettled": "", "gross_profit": gp, "overdue_flag": "",
            "source_ref": f"CRM:SalesOrder:{r.get('c__hetongbianhao','')}",
        })
        if amount(r.get("total")) < 0:
            warnings.append(f"销售合同负数金额：{r.get('c__hetongbianhao')} {r.get('total')}")
    for r in media:
        rows.append({
            "id": r.get("c__hetongbianhao") or r["crm_id"],
            "project_status": r.get("quxiaozhuangtai", ""),
            "accounting_type": "媒介合同",
            "company": r.get("c__qianyuegongsi", ""),
            "project_name": ref_name(r.get("c__xiangmumingcheng")) or ref_name(r.get("c__hulianwangxiangmumingcheng")),
            "contract_type": "媒介", "is_new_client": "", "region": r.get("c__suoshugongsi", ""),
            "sales": ref_name(r.get("c__xiaoshou")), "media": ref_name(r.get("c__ziyuanfangmingcheng")),
            "payee": ref_name(r.get("c__ziyuanfangmingcheng")),
            "total_amount": amount(r.get("c__hetongzonge")),
            "receivable": 0, "receivable_due": "",
            "received": amount(r.get("c__yifujine")), "received_month": "",
            "cost_vendor": ref_name(r.get("c__ziyuanfangmingcheng")),
            "cost_total": amount(r.get("c__shijihetongjine")) or amount(r.get("c__hetongzonge")),
            "cost_paid": amount(r.get("c__yifujine")), "cost_due": r.get("c__zuiwanfukuanriqi", ""),
            "unsettled": amount(r.get("c__shengyuweifu")), "gross_profit": "", "overdue_flag": "",
            "source_ref": f"CRM:e__zyht:{r.get('c__hetongbianhao','')}",
        })
    return rows, warnings


def build_ledger(payments, expenses, returns, media_invoices) -> list[dict]:
    rows = []
    for r in returns:
        rows.append({"period": month(r.get("receivedDate")), "bank_account": "",
                     "counterparty": ref_name(r.get("accountId")), "summary": "销售回款",
                     "subject": "应收账款", "form": "银行收款", "company": ref_name(r.get("orderId.c__suoshugongsi")),
                     "dept_category": "", "income": amount(r.get("actualAmount")), "expense": 0,
                     "source_ref": f"CRM:ReturnMoneyRecord:{r['crm_id']}"})
    for r in payments:
        if not r.get("c__shijifukuanjine"):
            continue
        rows.append({"period": month(r.get("c__shijifukuanriqi")), "bank_account": "",
                     "counterparty": ref_name(r.get("c__ziyuanfang")), "summary": "媒介付款",
                     "subject": "应付账款", "form": "银行付款", "company": ref_name(r.get("c__qianyuegongsi")),
                     "dept_category": r.get("c__bumenqufen", ""), "income": 0,
                     "expense": amount(r.get("c__shijifukuanjine")),
                     "source_ref": f"CRM:e__yfkx:{r['crm_id']}"})
    # 报销：仅「已同意」进入资金支出草稿；其余状态保留在原始层，不生成支出
    for r in expenses:
        state = (r.get("state") or "").strip()
        if state != "已同意":
            continue
        rows.append({"period": month(r.get("createdOn")), "bank_account": "",
                     "counterparty": ref_name(r.get("c__kaipiaogongsi")) or ref_name(r.get("createdBy")),
                     "summary": (r.get("c__baoxiaoshiyou") or "")[:120], "subject": "报销费用",
                     "form": "报销", "company": "", "dept_category": r.get("c__baoxiaoleixing", ""),
                     "income": 0, "expense": amount(r.get("c__baoxiaojine")),
                     "approval_status": state, "source_ref": f"CRM:e__grbx:{r['crm_id']}"})
    # 媒介收票：票据事件，不能仅凭收票认定银行付款，记入发票台账草稿，expense=0
    for r in media_invoices:
        if not r.get("c__fapiaojine"):
            continue
        rows.append({"period": month(r.get("c__fapiaoriqi")), "bank_account": "",
                     "counterparty": ref_name(r.get("c__ziyuanfang")), "summary": "媒介收票（票据，非付款）",
                     "subject": "成本发票", "form": "收票", "company": ref_name(r.get("c__shoupiaogongsi")),
                     "dept_category": "", "income": 0, "expense": 0,
                     "invoice_amount": amount(r.get("c__fapiaojine")),
                     "tax_amount": amount(r.get("c__fapiaoshuie")),
                     "source_ref": f"CRM:e__cgfp:{r['crm_id']}"})
    return rows


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    sales = load("sales_contract")
    media = load("media_contract")
    payments = load("media_payment")
    expenses = load("expense")
    invoices = load("invoice")
    leads = load("lead")
    returns = load("return_record")
    media_invoices = load("media_invoice")

    approval = build_approval(sales, media, payments, expenses, invoices)
    contracts, warnings = build_contracts(sales, media)
    ledger = build_ledger(payments, expenses, returns, media_invoices)

    invoice_draft = [{
        "company": ref_name(r.get("accountId")), "invoice_type": r.get("invoiceType", ""),
        "content": (r.get("remark") or "")[:200], "amount": amount(r.get("invoiceMoney")),
        "contract_id": ref_name(r.get("orderId")),
        "source_ref": f"CRM:Invoice:{r.get('invoiceNumber') or r['crm_id']}",
    } for r in invoices]
    expense_draft = [{
        "applicant": ref_name(r.get("createdBy")), "amount": amount(r.get("c__baoxiaojine")),
        "voucher_no": r.get("fapiao", r.get("c__fapiaohao", "")),
        "project_name": ref_name(r.get("c__xiangmuhuwai")) or ref_name(r.get("c__xiangmuhulianwang")),
        "cost_vendor": ref_name(r.get("c__kaipiaogongsi")), "status": r.get("state", ""),
        "source_ref": f"CRM:e__grbx:{r['crm_id']}",
    } for r in expenses]
    lead_draft = [{
        "lead_id": r["crm_id"], "source": r.get("c__xinxilaiyuan", ""),
        "owner": ref_name(r.get("owningUser")),
        "status": r.get("c__xiaoshoushifoujieshou", ""),
        "assigned_at": (r.get("lastAssignOn") or "")[:10],
        "source_ref": f"CRM:e__xs:{r['crm_id']}",
    } for r in leads]

    write_csv("crm_approval.csv", ["crm_id", "approval_type", "applicant", "customer_name",
              "project_name", "amount", "paid_amount", "due_date", "status", "approved_at",
              "draft_status", "source_ref"], approval)
    write_csv("contract_draft.csv", list(contracts[0]), contracts)
    write_csv("ledger_draft.csv", list(ledger[0]), ledger)
    write_csv("invoice_draft.csv", list(invoice_draft[0]), invoice_draft)
    write_csv("expense_claim_draft.csv", list(expense_draft[0]), expense_draft)
    write_csv("crm_lead_draft.csv", list(lead_draft[0]), lead_draft)

    report = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "counts": {"approval": len(approval), "contract": len(contracts), "ledger": len(ledger),
                   "invoice": len(invoice_draft), "expense_claim": len(expense_draft), "lead": len(lead_draft)},
        "approval_by_type": dict(Counter(r["approval_type"] for r in approval)),
        "approval_by_status": dict(Counter(f'{r["approval_type"]}:{r["status"]}' for r in approval)),
        "amount_by_type": {t: round(sum(r["amount"] for r in approval if r["approval_type"] == t), 2)
                           for t in sorted({r["approval_type"] for r in approval})},
        "ledger_income": round(sum(r["income"] for r in ledger), 2),
        "ledger_expense": round(sum(r["expense"] for r in ledger), 2),
        "warning_total_count": len(warnings),
        "warning_display_count": min(30, len(warnings)),
        "warnings": warnings,
        "data_quality": {
            "draft_status": "所有草稿已补 draft_status=pending，需人工核对后才入账",
            "date_fields": "period 为会计期间（每月1日），实际交易日期保留在 source_ref 对应源记录",
            "invoice_fields": "收票票据金额与税额单列 invoice_amount/tax_amount，不计入资金支出",
            "source_params": "取数脚本 import_crm.py：pageSize=100、MAX_PAGES=200（线索实际146页）、sortField 为空（CRM 不接受 sortField=id，会报 HTTP 500）、按 crm_id 去重",
            "known_risks": [
                "资金流水 bank_account 全空、合同签约公司部分为空，不满足银行日记账要求",
                "取数时间/账号权限清单/日期范围未留档，不能据此证明线上全量一致"
            ]
        },
        "note": "全部为草稿，需人工核对后入账；CRM 审批状态仅供筛选，不等于财务确认状态。",
    }
    (OUT / "draft_report.json").write_text(
        json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(report, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
