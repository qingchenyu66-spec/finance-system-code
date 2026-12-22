#!/usr/bin/env python3
"""从 CRM 抓取指定日期之后的合同，生成「合同大表」录入草稿。

口径（2026-12-11 用户确认）：
  1. 销售合同（收入方）与媒体合同（成本方）都导，各自成行，成本挂在媒体项目名下；
  2. 负数合同（冲红/减项）一并导入，备注标注；
  3. 结果存为草稿（合同大表为两级审批），不直接进报表。

去重：备注内写 CRM合同号，重复执行同一合同号会跳过。

用法：
  python3 scripts/import_crm_contracts.py --since 2026-10-01 --dry-run
  python3 scripts/import_crm_contracts.py --since 2026-10-01
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from engine import entry_engine  # noqa: E402

STAGING = ROOT / "data" / "staging"
OUTPUTS = ROOT / "outputs"

OUTDOOR_KEYS = ("机场", "户外", "高铁", "电梯", "社区", "大牌", "灯箱", "道闸", "地铁", "公交", "刷屏")
# 2026-12-11 会计确认的例外：CRM 字段判不准的项目，按项目名直接定业务线
FORCE_OUTDOOR = ("精神堡垒", "玻璃贴")
FORCE_AI = ("GEO",)


def clean(v) -> str:
    return "" if v is None else str(v).strip()


def name_only(v: str) -> str:
    """CRM 的「名称|uuid」格式只取名称。"""
    return clean(v).split("|")[0].strip()


def num(v) -> str:
    s = clean(v).replace(",", "").replace("¥", "")
    return s


def biz_line_of(*texts: str) -> str:
    joined = " ".join(clean(t) for t in texts)
    # 项目名硬规则优先：CRM 事业部与媒体形式对这两类项目会判反
    if any(k in joined for k in FORCE_OUTDOOR):
        return "户外"
    if any(k in joined.upper() for k in FORCE_AI):
        return "AI"
    if "AI事业部" in joined:
        return "AI"
    if any(k in joined for k in OUTDOOR_KEYS):
        return "户外"
    if "互联网事业部" in joined or "网络推广" in joined:
        return "线上"
    return "户外"


def accounting_of(line: str) -> str:
    return {"户外": "算绩效-常规", "线上": "算绩效-框架执行", "AI": "框架"}.get(line, "算绩效-常规")


def contract_type_of(line: str, project: str) -> str:
    if "公众号" in project:
        return "公众号代运营合同"
    if "视频号" in project:
        return "视频号代运营合同"
    return {"户外": "常规合同-户外", "线上": "常规合同-线上", "AI": "常规合同-AI"}.get(line, "常规合同-户外")


def month_of(date_text: str) -> str:
    d = clean(date_text)[:10]
    return d[:7] if len(d) >= 7 else ""


def year_of(date_text: str) -> str:
    d = clean(date_text)[:4]
    return f"{d}年" if d.isdigit() else ""


def sales_row(r: dict) -> dict:
    date = clean(r.get("orderDate"))
    project = clean(r.get("c__xuqiuquerendanhulianwang.c__xiangmumingcheng")) or clean(r.get("orderName"))
    line = biz_line_of(r.get("owningBusinessUnit", ""), r.get("accountId.c__mtxs", ""),
                       r.get("accountId.c__meitixingshihuwai", ""), project)
    total = num(r.get("total"))
    is_negative = total.startswith("-")
    note = f"CRM合同号:{clean(r.get('c__hetongbianhao'))}"
    if is_negative:
        note += "；CRM 负数合同（冲减）"
    return {
        "project_status": "服务中",
        "completed_month": "",
        "accounting_type": accounting_of(line),
        "contract_year": year_of(date),
        "exec_month": "",
        "received_month": month_of(date),
        "company": clean(r.get("c__suoshugongsi")),
        "project_name": project,
        "contract_type": contract_type_of(line, project),
        "client_type": "直客" if clean(r.get("c__guanlianxiansuo.c__kehuleibie")) else "",
        "biz_line": line,
        "sales": name_only(r.get("c__guanlianxiansuo.owningUser", "")),
        "media": "",
        "payee": clean(r.get("accountId.accountName")) or clean(r.get("orderName")),
        "total_amount": total,
        "receivable": total,
        "receivable_due": "",
        "received": num(r.get("paid")),
        "received_date": "",
        "unpaid": num(r.get("unpaid")),
        "cost_vendor": "",
        "cost_amount": "",
        "cost_due": "",
        "cost_due_date": "",
        "cost_paid": "",
        "cost_paid_date": "",
        "unpaid_pay": "",
        "gross_profit": "",
        "note": note,
    }


def media_row(r: dict) -> dict:
    date = clean(r.get("c__qianyueriqi"))
    project = name_only(r.get("c__xiangmumingcheng")) or name_only(r.get("c__hulianwangxiangmumingcheng"))
    line = biz_line_of(r.get("c__bumenqufen", ""), r.get("c__leixing", ""), project)
    total = num(r.get("c__hetongzonge"))
    company = clean(r.get("c__qianyuegongsi"))
    if company.startswith("其他"):
        company = ""
    return {
        "project_status": "服务中",
        "completed_month": "",
        "accounting_type": accounting_of(line),
        "contract_year": year_of(date),
        "exec_month": "",
        "received_month": month_of(date),
        "company": company,
        "project_name": project or "（媒体项目名未填）",
        "contract_type": contract_type_of(line, project),
        "client_type": "",
        "biz_line": line,
        "sales": name_only(r.get("c__xiaoshou", "")),
        "media": "",
        "payee": "",
        "total_amount": "0",
        "receivable": "",
        "receivable_due": "",
        "received": "",
        "received_date": "",
        "unpaid": "",
        "cost_vendor": name_only(r.get("c__ziyuanfangmingcheng", "")),
        "cost_amount": total,
        "cost_due": total,
        "cost_due_date": clean(r.get("c__zuiwanfukuanriqi"))[:10],
        "cost_paid": num(r.get("c__yifujine")),
        "cost_paid_date": "",
        "unpaid_pay": num(r.get("c__shengyuweifu")),
        "gross_profit": "",
        "note": f"CRM合同号:{clean(r.get('c__hetongbianhao'))}；成本方（媒体合同）",
    }


def load(name: str) -> list[dict]:
    path = STAGING / name
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def collect(since: str, until: str) -> tuple[list[dict], list[str]]:
    rows: list[dict] = []
    skipped: list[str] = []
    for r in load("crm_sales_contract.csv"):
        d = clean(r.get("orderDate"))[:10]
        if not (since <= d <= until):
            continue
        if clean(r.get("state")) != "已同意" or clean(r.get("c__shifouquxiao")) not in ("", "正常执行"):
            skipped.append(f"销售 {clean(r.get('c__hetongbianhao'))} 状态={clean(r.get('state'))}")
            continue
        rows.append(sales_row(r))
    for r in load("crm_media_contract.csv"):
        d = clean(r.get("c__qianyueriqi"))[:10]
        if not (since <= d <= until):
            continue
        if clean(r.get("state")) != "已同意":
            skipped.append(f"媒体 {clean(r.get('c__hetongbianhao'))} 状态={clean(r.get('state'))}")
            continue
        rows.append(media_row(r))
    return rows, skipped


def existing_tags() -> set[str]:
    doc = entry_engine.load_entries()
    tags: set[str] = set()
    for e in doc.get("entries", []):
        if e.get("kind") != "合同大表":
            continue
        note = clean((e.get("values") or {}).get("note"))
        m = re.search(r"CRM合同号:([^\s；]+)", note)
        if m:
            tags.add(m.group(1))
    return tags


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-10-01")
    ap.add_argument("--until", default="2026-12-31")
    ap.add_argument("--dry-run", action="store_true")
    # 提交人用系统标识，避免「不可核对自己提交的单据」把人工核对挡在门外
    ap.add_argument("--user", default="CRM导入")
    args = ap.parse_args()

    rows, skipped = collect(args.since, args.until)
    have = existing_tags()
    fresh = [r for r in rows if re.search(r"CRM合同号:([^\s；]+)", r["note"]).group(1) not in have]

    print(f"窗口 {args.since} ~ {args.until}")
    print(f"CRM 命中 {len(rows)} 条（销售+媒体），已导入 {len(rows) - len(fresh)} 条，待导入 {len(fresh)} 条")
    print(f"状态过滤跳过 {len(skipped)} 条")

    if not OUTPUTS.exists():
        OUTPUTS.mkdir(parents=True, exist_ok=True)
    preview = OUTPUTS / f"CRM合同导入预览_{args.since}_{args.until}.csv"
    with preview.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=list(fresh[0].keys()) if fresh else ["note"])
        w.writeheader()
        for r in fresh:
            w.writerow(r)
    print(f"预览已写出：{preview.relative_to(ROOT)}")

    income = [r for r in fresh if clean(r["payee"])]
    cost = [r for r in fresh if clean(r["cost_vendor"])]
    total_in = sum(float(r["total_amount"] or 0) for r in income)
    total_cost = sum(float(r["cost_amount"] or 0) for r in cost)
    print(f"收入行 {len(income)} 条，合同额合计 {total_in:,.2f}")
    print(f"成本行 {len(cost)} 条，成本合计 {total_cost:,.2f}")

    errs_all: list[tuple[str, list[str]]] = []
    for r in fresh:
        errs = entry_engine.validate("合同大表", r)
        if errs:
            errs_all.append((r["note"], errs))
    print(f"校验不通过 {len(errs_all)} 条")
    for note, errs in errs_all[:8]:
        print("   ", note, errs)

    if args.dry_run:
        print("干跑模式，未写入。")
        return

    created = 0
    for r in fresh:
        if errs_all and any(n == r["note"] for n, _ in errs_all):
            continue
        entry, errs = entry_engine.create_entry("合同大表", r, args.user, source="CRM导入")
        if errs:
            print("   写入失败", r["note"], errs)
            continue
        created += 1
    print(f"已创建草稿 {created} 条")


if __name__ == "__main__":
    main()
