#!/usr/bin/env python3
"""P0 主数据前置诊断（只读）：系统从 CRM 能生成什么 vs 线下合同大表记了什么。

产出三份东西，全部只读、不写任何业务数据：
  1. outputs/P0差异_行级明细.csv  —— 逐行标注「双边匹配 / 仅线下 / 仅系统」
  2. outputs/P0差异_列级填充率.csv —— 合同大表 28 列，系统生成行 vs 线下行的填值率
  3. 终端摘要 —— 给方案定标用

用法：
  python3 scripts/build_p0_gap_report.py --since 2026-10-01
"""
from __future__ import annotations

import argparse
import csv
import re
import sys
import unicodedata
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

STAGING = ROOT / "data" / "staging"
OUTPUTS = ROOT / "outputs"

# 合同大表 28 列（与 posting_engine.CONTRACT_HEADER 对齐）
COLUMNS = [
    ("project_status", "项目情况"), ("completed_month", "项目完成月份"),
    ("accounting_type", "合同所属核算类型"), ("contract_year", "合同所属年份（收到）"),
    ("exec_month", "执行月份"), ("received_month", "合同收到月份"),
    ("company", "签约公司"), ("project_name", "项目名称"),
    ("contract_type", "合同类型"), ("client_type", "客户类型"),
    ("biz_line", "项目类型"), ("sales", "销售"), ("media", "媒介"),
    ("payee", "收入-公司名称"), ("total_amount", "全款金额"),
    ("receivable", "应收金额"), ("receivable_due", "应收日期"),
    ("received", "实收金额"), ("received_date", "收款月份"), ("unpaid", "未回款"),
    ("cost_vendor", "成本-公司名称"), ("cost_amount", "成本全款金额"),
    ("cost_due", "应付金额"), ("cost_due_date", "应付日期"),
    ("cost_paid", "实付金额"), ("cost_paid_date", "实付日期"),
    ("unpaid_pay", "未付款"), ("gross_profit", "利润"),
]


def clean(v) -> str:
    return "" if v is None else str(v).strip()


def norm_name(v: str) -> str:
    """项目名归一口径：全半角统一、去「|uuid」、去空白和常见括注差异。"""
    s = clean(v).split("|")[0]
    s = unicodedata.normalize("NFKC", s)
    s = s.lower()
    s = re.sub(r"[\s\u3000]+", "", s)
    s = s.replace("（", "(").replace("）", ")")
    s = re.sub(r"[\(\)\[\]【】]", "", s)
    s = re.sub(r"[，,。.、·\-—_/]+", "", s)
    return s


def ym(s: str) -> str:
    s = clean(s)
    m = re.match(r"^(\d{4})[-./年](\d{1,2})", s)
    if m:
        return f"{m.group(1)}-{int(m.group(2)):02d}"
    return ""


DATE_COLS = ("completed_month", "exec_month", "received_month",
             "receivable_due", "cost_due", "cost_paid_date")


def line_touches(line: dict, since: str) -> bool:
    return any((ym(line.get(c, "")) or "") >= since for c in DATE_COLS)


def crm_rows(since: str, until: str) -> list[dict]:
    """复用正式导入脚本的映射，保证诊断与将来上线同口径。"""
    import import_crm_contracts as imp

    rows, _skipped = imp.collect(since, until)
    for r in rows:
        m = re.search(r"CRM合同号:([^\s；]+)", r.get("note", ""))
        r["_crm_no"] = m.group(1) if m else ""
        r["_side"] = "收入" if clean(r.get("payee")) else "成本"
    return rows


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--since", default="2026-10-01")
    ap.add_argument("--until", default="2026-12-31")
    args = ap.parse_args()

    offline_all = list(csv.DictReader((STAGING / "contract.csv").open(encoding="utf-8-sig", newline="")))
    offline = [r for r in offline_all if line_touches(r, args.since)]
    system = crm_rows(args.since, args.until)

    # ---- 行级匹配：项目名归一后同名即算一对（线下大表没有 CRM 合同号，只能靠名对）
    off_by_name: dict[str, list[dict]] = {}
    for r in offline:
        off_by_name.setdefault(norm_name(r.get("project_name", "")), []).append(r)
    sys_by_name: dict[str, list[dict]] = {}
    for r in system:
        sys_by_name.setdefault(norm_name(r.get("project_name", "")), []).append(r)

    only_offline = [k for k in off_by_name if k not in sys_by_name]
    only_system = [k for k in sys_by_name if k not in off_by_name]
    both = [k for k in sys_by_name if k in off_by_name]

    detail_path = OUTPUTS / "P0差异_行级明细.csv"
    with detail_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["匹配状态", "项目名归一后", "线下行数", "系统行数",
                    "线下项目名样例", "系统项目名样例", "线下收入合计", "系统收入合计"])
        def amt(rows, key):
            tot = 0.0
            for r in rows:
                try:
                    tot += float(clean(r.get(key)).replace(",", "") or 0)
                except ValueError:
                    pass
            return round(tot, 2)
        for k in sorted(both):
            o, s = off_by_name[k], sys_by_name[k]
            w.writerow(["双边匹配", k, len(o), len(s), o[0].get("project_name", ""),
                        s[0].get("project_name", ""), amt(o, "receivable"), amt(s, "total_amount")])
        for k in sorted(only_offline):
            o = off_by_name[k]
            w.writerow(["仅线下", k, len(o), 0, o[0].get("project_name", ""), "", amt(o, "receivable"), 0])
        for k in sorted(only_system):
            s = sys_by_name[k]
            w.writerow(["仅系统", k, 0, len(s), "", s[0].get("project_name", ""), 0, amt(s, "total_amount")])

    # ---- 列级填充率
    def fill_rate(rows: list[dict], key: str) -> float:
        if not rows:
            return 0.0
        hit = sum(1 for r in rows if clean(r.get(key)))
        return hit / len(rows)

    col_path = OUTPUTS / "P0差异_列级填充率.csv"
    with col_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["列", "中文名", "系统生成填值率", "线下大表填值率", "差值", "判定"])
        for key, cn in COLUMNS:
            a = fill_rate(system, key)
            b = fill_rate(offline, key)
            gap = a - b
            if b >= 0.8 and a < 0.2:
                verdict = "系统缺，须手工补"
            elif gap <= -0.5:
                verdict = "系统明显低于线下"
            elif a >= b:
                verdict = "系统覆盖"
            else:
                verdict = "略有差距"
            w.writerow([key, cn, f"{a:.0%}", f"{b:.0%}", f"{gap:+.0%}", verdict])

    # ---- 终端摘要
    print(f"窗口 {args.since} ~ {args.until}")
    print(f"线下合同大表：全表 {len(offline_all)} 行，其中窗口内 {len(offline)} 行")
    print(f"CRM 系统生成：{len(system)} 行（收入 {sum(1 for r in system if r['_side']=='收入')}，"
          f"成本 {sum(1 for r in system if r['_side']=='成本')}）")
    print(f"项目名归一口径：线下 {len(off_by_name)} 个、系统 {len(sys_by_name)} 个")
    print(f"  双边匹配 {len(both)} 个 / 仅线下 {len(only_offline)} 个 / 仅系统 {len(only_system)} 个")
    print(f"  系统覆盖率（按项目名）：{len(both)/max(1,len(off_by_name)):.0%}")
    print()
    print("列级填值率（系统 vs 线下）：")
    for key, cn in COLUMNS:
        a, b = fill_rate(system, key), fill_rate(offline, key)
        flag = "  <== 系统缺" if b >= 0.8 and a < 0.2 else ""
        print(f"  {cn:<18} {a:>6.0%}  vs {b:>6.0%}{flag}")
    print()
    print(f"明细：{detail_path.relative_to(ROOT)}")
    print(f"列级：{col_path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()
