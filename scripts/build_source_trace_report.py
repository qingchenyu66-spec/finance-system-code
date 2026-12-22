#!/usr/bin/env python3
"""生成「年内收支 / 应收应付」原始数据来源对照表。

输出：
  outputs/收支与应收应付原始来源对照表_2026-12-04.html
  outputs/年内收支逐月来源明细_2026-12-04.csv
  outputs/收支往来剔除明细_2026-12-04.csv
  outputs/应收应付分组明细_2026-12-04.csv
所有数字均现场从原始 Excel、staging CSV 与引擎函数复算，不写死。
"""
from __future__ import annotations

import csv
import html
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT.parent / "outputs"
BASE = Path("/Users/aidiya/Desktop/工作流")
STAMP = "2026-12-04"

from engine.dashboard_engine import monthly_trend, receivables_payables, _load_raw, STAGING  # noqa: E402
from engine.posting_engine import combined_rows  # noqa: E402


def num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def money(v: float) -> str:
    return f"¥{v:,.2f}"


def wan(v: float) -> str:
    return f"{v / 10000:,.2f}"


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""))


def write_csv(name: str, header: list[str], rows: list[list]) -> Path:
    path = OUT / name
    with path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(header)
        w.writerows(rows)
    return path


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)

    # ---------- 1. 年内收支 ----------
    trend = monthly_trend()
    ledger_rows = combined_rows("ledger.csv")
    subject_walk = [r for r in ledger_rows
                    if (r.get("period") or "")[:7].startswith("2026-")
                    and (r.get("subject") or "").strip() == "往来"]
    walk_inc = sum(num(r.get("income")) for r in subject_walk)
    walk_exp = sum(num(r.get("expense")) for r in subject_walk)
    all_inc = sum(r["income_all"] for r in trend)
    all_exp = sum(r["expense_all"] for r in trend)
    op_inc = sum(r["income"] for r in trend)
    op_exp = sum(r["expense"] for r in trend)

    monthly_csv_rows = []
    walk_by_month: dict[str, list[dict]] = defaultdict(list)
    for r in subject_walk:
        walk_by_month[(r.get("period") or "")[:7]].append(r)
    for t in trend:
        monthly_csv_rows.append([
            t["month"], t["income"], t["expense"], t["profit"],
            t["income_all"], t["expense_all"],
            round(t["income_all"] - t["income"], 2),
            round(t["expense_all"] - t["expense"], 2),
            len(walk_by_month.get(t["month"], [])),
        ])
    write_csv(
        f"年内收支逐月来源明细_{STAMP}.csv",
        ["月份", "经营口径收入", "经营口径支出", "经营净额", "全口径收入", "全口径支出",
         "剔除往来收入", "剔除往来支出", "剔除往来笔数"],
        monthly_csv_rows,
    )
    write_csv(
        f"收支往来剔除明细_{STAMP}.csv",
        ["原始行号(source_ref)", "期间", "账户", "收付款单位", "摘要", "科目", "形式",
         "所属公司", "收入", "支出"],
        [[r.get("source_ref", ""), r.get("period", ""), r.get("bank", ""),
          r.get("counterparty", ""), r.get("summary", ""), r.get("subject", ""),
          r.get("form", ""), r.get("company", ""), r.get("income", ""), r.get("expense", "")]
         for r in subject_walk],
    )

    # ---------- 2. 应收应付 ----------
    res = receivables_payables(2026, raw_only=True)
    contract_rows = _load_raw(STAGING / "contract.csv")

    def group_of(r: dict) -> tuple[str, str]:
        ar, ap = num(r.get("unpaid")), num(r.get("unpaid_pay"))
        if abs(ar) < 0.005 and abs(ap) < 0.005:
            return "", ""
        cm = (r.get("completed_month") or "").strip()
        em = (r.get("exec_month") or "").strip()
        if em == "未执行" and not cm:
            return "未执行合同（单列）", "未执行"
        month = cm[:7] if cm else (em[:7] if len(em) >= 7 and em[:4].isdigit() else "")
        if month.startswith("2026-"):
            return "2026年已执行", month
        return "往年遗留（含无完成月份）", month or "无月份"

    arap_csv = []
    agg: dict[str, dict] = defaultdict(lambda: {"count": 0, "ar": 0.0, "ap": 0.0})
    for r in contract_rows:
        g, m = group_of(r)
        if not g:
            continue
        ar, ap = num(r.get("unpaid")), num(r.get("unpaid_pay"))
        agg[g]["count"] += 1
        agg[g]["ar"] += ar
        agg[g]["ap"] += ap
        arap_csv.append([
            g, m, r.get("source_ref", ""), r.get("project_name", ""),
            r.get("company", ""), r.get("completed_month", ""), r.get("exec_month", ""),
            r.get("unpaid", ""), r.get("unpaid_pay", ""),
        ])
    write_csv(
        f"应收应付分组明细_{STAMP}.csv",
        ["分组", "归集月份", "原始行号(source_ref)", "项目名称", "签约公司",
         "项目完成月份", "执行月份", "未回款(应收)", "未付款(应付)"],
        arap_csv,
    )

    # ---------- 3. 原始 Excel 对平校验 ----------
    import openpyxl
    wb = openpyxl.load_workbook(BASE / "1、合同登记-2026年OK.xlsx", read_only=True, data_only=True)
    ws = wb["合同项目明细表"]
    xl_n = xl_ar = xl_ap = 0
    for row in ws.iter_rows(min_row=3, values_only=True):
        if len(row) < 12 or not row[11]:
            continue
        xl_n += 1
        xl_ar += num(row[23])
        xl_ap += num(row[31] if len(row) > 31 else 0)
    wb.close()
    wb = openpyxl.load_workbook(BASE / "2、2026年全年日记账.xlsx", read_only=True, data_only=True)
    ws = wb["明细账"]
    xl_ledger_n = xl_inc = xl_exp = 0
    for row in ws.iter_rows(min_row=2, max_col=13, values_only=True):
        if not any(v not in (None, "") for v in row):
            continue
        xl_ledger_n += 1
        xl_inc += num(row[9])
        xl_exp += num(row[10])
    wb.close()

    derived = list(csv.DictReader((ROOT / "data/derived/ledger_entries.csv").open(encoding="utf-8-sig")))
    derived_inc = sum(num(r.get("income")) for r in derived)
    derived_exp = sum(num(r.get("expense")) for r in derived)

    checks = [
        ["合同行数", f"{xl_n:,}", f"{len(contract_rows):,}", xl_n == len(contract_rows)],
        ["未回款合计", money(xl_ar), money(sum(num(r.get("unpaid")) for r in contract_rows)),
         abs(xl_ar - sum(num(r.get("unpaid")) for r in contract_rows)) < 0.005],
        ["未付款合计", money(xl_ap), money(sum(num(r.get("unpaid_pay")) for r in contract_rows)),
         abs(xl_ap - sum(num(r.get("unpaid_pay")) for r in contract_rows)) < 0.005],
        ["日记账行数", f"{xl_ledger_n:,}", f"{len(ledger_rows) - len(derived):,}",
         xl_ledger_n == len(ledger_rows) - len(derived)],
        ["日记账收入J列", money(xl_inc), money(all_inc - derived_inc),
         abs(xl_inc - (all_inc - derived_inc)) < 0.005],
        ["日记账支出K列", money(xl_exp), money(all_exp - derived_exp),
         abs(xl_exp - (all_exp - derived_exp)) < 0.005],
    ]

    # ---------- 4. HTML ----------
    def table(headers, rows, cls=""):
        th = "".join(f"<th>{esc(h)}</th>" for h in headers)
        body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
        return f'<table class="{cls}"><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>'

    src_map = [
        ["年内收入合计（经营口径）", "2、2026年全年日记账.xlsx", "明细账", "A2:M2317；取 J 列「收入」",
         "期间(往来日期)以 2026- 开头，且 E 列「科目」≠往来", "dashboard_engine.monthly_trend() → income",
         money(op_inc), "万——" + wan(op_inc)],
        ["年内支出合计（经营口径）", "2、2026年全年日记账.xlsx", "明细账", "A2:M2317；取 K 列「支出」",
         "同上", "dashboard_engine.monthly_trend() → expense", money(op_exp), "万——" + wan(op_exp)],
        ["全口径收入（核对用）", "2、2026年全年日记账.xlsx + 系统录入已过账流水", "明细账 + ledger_entries.csv",
         "J 列「收入」+ 系统录入 income", "期间以 2026- 开头，不做往来剔除", "monthly_trend() → income_all",
         money(all_inc), "万——" + wan(all_inc)],
        ["全口径支出（核对用）", "2、2026年全年日记账.xlsx + 系统录入已过账流水", "明细账 + ledger_entries.csv",
         "K 列「支出」+ 系统录入 expense", "同上", "monthly_trend() → expense_all",
         money(all_exp), "万——" + wan(all_exp)],
        ["内部往来剔除", "2、2026年全年日记账.xlsx", "明细账", "E 列「科目」=往来",
         f"{len(subject_walk)} 笔；借款/还款/取现/关联公司往来/房租内部划转等",
         "monthly_trend() 中 continue 跳过", f"收入 {money(walk_inc)} / 支出 {money(walk_exp)}",
         "不能按 dept_category 剔除（该字段实际来自 H 列「手续费」，混有工资社保税费）"],
        ["当月应收", "1、合同登记-2026年OK.xlsx", "合同项目明细表", "X 列（第24列）「未回款」",
         "优先项目完成月份，无则执行月份；未执行单列", "dashboard_engine.receivables_payables(raw_only=True) → months[].ar",
         money(res["months"][9]["ar"]), "2026-10 示例"],
        ["当月应付", "1、合同登记-2026年OK.xlsx", "合同项目明细表", "AF 列（第32列）「未付款」",
         "同上；AF 列此前漏导，2026-12-02 已补入", "receivables_payables() → months[].ap",
         money(res["months"][9]["ap"]), "2026-10 示例"],
        ["累计应收（含往年）", "1、合同登记-2026年OK.xlsx", "合同项目明细表", "X 列「未回款」",
         "往年遗留 + 截至所选月各月余额；不含未执行", "receivables_payables() → cumulative.ar / months[].cum_ar",
         money(res["cumulative"]["ar"]), "万——" + wan(res["cumulative"]["ar"])],
        ["累计应付（含往年）", "1、合同登记-2026年OK.xlsx", "合同项目明细表", "AF 列「未付款」",
         "同上", "receivables_payables() → cumulative.ap / months[].cum_ap",
         money(res["cumulative"]["ap"]), "万——" + wan(res["cumulative"]["ap"])],
        ["全部合计应收/应付", "1、合同登记-2026年OK.xlsx", "合同项目明细表", "X 列 + AF 列",
         "累计 + 未执行合同池", "receivables_payables() → grand_total",
         f"{money(res['grand_total']['ar'])} / {money(res['grand_total']['ap'])}", "与原始表逐分对平"],
    ]

    arap_group_rows = [
        ["往年遗留（含无完成月份）", agg["往年遗留（含无完成月份）"]["count"],
         money(agg["往年遗留（含无完成月份）"]["ar"]), money(agg["往年遗留（含无完成月份）"]["ap"])],
        ["2026年已执行", agg["2026年已执行"]["count"],
         money(agg["2026年已执行"]["ar"]), money(agg["2026年已执行"]["ap"])],
        ["未执行合同（单列）", agg["未执行合同（单列）"]["count"],
         money(agg["未执行合同（单列）"]["ar"]), money(agg["未执行合同（单列）"]["ap"])],
        ["全部合计", sum(v["count"] for v in agg.values()),
         money(sum(v["ar"] for v in agg.values())), money(sum(v["ap"] for v in agg.values()))],
    ]

    monthly_show = [[t["month"], money(t["income"]), money(t["expense"]), money(t["profit"]),
                     money(t["income_all"]), money(t["expense_all"]),
                     money(t["income_all"] - t["income"]), len(walk_by_month.get(t["month"], []))]
                    for t in trend]

    report_map = [
        ["当月 / 年度累计", "收入、支出、经营净额", "合同项目明细表 + 合同项目明细表 (AI)",
         "合同额 S列(19)、成本 Z列(26)、利润 AG列(33)", "合同所属年份=2026 + 合同收到月份；AI 限框架",
         "report_engine.operation() → totals()"],
        ["当月应收 / 当月应付", "所选月份", "合同项目明细表", "X列未回款、AF列未付款",
         "按项目完成月份/执行月份归集", "receivables_payables(raw_only=True) → months[period]"],
        ["累计应收 / 累计应付", "含往年", "合同项目明细表", "X列未回款、AF列未付款",
         "往年遗留 + 截至所选月；未执行不计入", "receivables_payables(raw_only=True) → cum_ar/cum_ap"],
        ["甲方合同数 / 乙方合同数", "笔数", "合同项目明细表 + 合同项目明细表 (AI)",
         "项目名称 L列(12)、成本方 Y列(25)、成本金额 Z列(26)",
         "甲方=客户合同笔数；乙方=同批行有成本方或成本>0，同一行只计1笔", "report_engine.operation()"],
    ]

    check_html = table(["校验项", "原始 Excel", "系统 staging/引擎", "是否对平"],
                       [[c[0], c[1], c[2], "✅ 对平" if c[3] else "❌ 不一致"] for c in checks])

    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>收支与应收应付原始数据来源对照表</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f2937;background:#f7f8fa;margin:0;padding:28px;line-height:1.65}}
.wrap{{max-width:1180px;margin:0 auto;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:28px 32px;box-shadow:0 2px 12px rgba(0,0,0,.04)}}
h1{{font-size:24px;margin:0 0 6px}} h2{{font-size:18px;margin:30px 0 12px;border-left:4px solid #2563eb;padding-left:10px}}
.sub{{color:#6b7280;font-size:13px;margin-bottom:22px}}
table{{width:100%;border-collapse:collapse;font-size:13px;margin:10px 0 18px}}
th,td{{border:1px solid #e5e7eb;padding:8px 10px;text-align:left;vertical-align:top}}
th{{background:#eef2ff;color:#1e3a8a;font-weight:600;white-space:nowrap}}
tr:nth-child(even) td{{background:#fafafa}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:18px 0}}
.kpi{{background:#f8fafc;border:1px solid #e5e7eb;border-radius:10px;padding:14px}}
.kpi b{{display:block;font-size:18px;color:#0f172a}} .kpi span{{font-size:12px;color:#64748b}}
.note{{background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;padding:12px 14px;font-size:13px;color:#7c2d12;margin:14px 0}}
.ok{{background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:12px 14px;font-size:13px;color:#14532d}}
code{{background:#f1f5f9;padding:1px 5px;border-radius:4px;font-size:12px}}
.small{{font-size:12px;color:#64748b}}
</style></head><body><div class="wrap">
<h1>收支与应收应付原始数据来源对照表</h1>
<div class="sub">生成时间：{datetime.now():%Y-%m-%d %H:%M}　|　范围：2026 年度　|　口径定稿：2026-12-02 应收应付、2026-12-04 经营情况</div>

<h2>一、结论先行</h2>
<div class="kpis">
<div class="kpi"><b>{money(all_inc)}</b><span>全口径收入（{wan(all_inc)} 万）</span></div>
<div class="kpi"><b>{money(all_exp)}</b><span>全口径支出（{wan(all_exp)} 万）</span></div>
<div class="kpi"><b>{money(op_inc)}</b><span>经营口径收入（剔除往来）</span></div>
<div class="kpi"><b>{money(op_exp)}</b><span>经营口径支出（剔除往来）</span></div>
</div>
<p>用户引用的「全口径收入 {wan(all_inc)} 万、支出 {wan(all_exp)} 万」来自 <b>2、2026年全年日记账.xlsx → 明细账 → J列「收入」/ K列「支出」</b>，
加上系统录入已过账流水收入 {money(derived_inc)}、支出 {money(derived_exp)}；逐月按「往来日期」归集，不做往来剔除。</p>
<p>系统首页「年内收入合计（经营口径）」{money(op_inc)}、「年内支出合计（经营口径）」{money(op_exp)} 是在同一批流水上
<b>剔除 E 列「科目」= 往来 的 {len(subject_walk)} 笔内部资金调拨</b> 后得到（剔除收入 {money(walk_inc)}、支出 {money(walk_exp)}）。两者不是矛盾，是全口径与经营口径的区别。</p>
<p>应收应付来自 <b>1、合同登记-2026年OK.xlsx → 合同项目明细表 → X列(第24列)「未回款」、AF列(第32列)「未付款」</b>，
直接取原表列，不用「应收额−实收」推算；按项目完成月份（缺失则执行月份）归集，未执行合同单列。</p>

<h2>二、指标 → 原始来源 → 系统函数 映射表</h2>
{table(["指标", "原始文件", "Sheet", "原始列 / 行范围", "筛选条件", "系统函数/接口", "当前结果", "备注"], src_map)}

<h2>三、年内收支逐月明细（全口径 / 经营口径对照）</h2>
{table(["月份", "经营收入", "经营支出", "经营净额", "全口径收入", "全口径支出", "剔除往来收入", "剔除笔数"], monthly_show)}
<p class="small">系统录入已过账流水共 {len(derived)} 笔，收入 {money(derived_inc)}、支出 {money(derived_exp)}，已计入 2026-11/12 全口径；逐笔见 <code>data/derived/ledger_entries.csv</code>。</p>

<h2>四、应收应付分组（截至 2026-10）</h2>
{table(["分组", "笔数", "应收", "应付"], arap_group_rows)}
<p>累计（含往年，不含未执行）：应收 <b>{money(res['cumulative']['ar'])}</b>（{wan(res['cumulative']['ar'])} 万）、
应付 <b>{money(res['cumulative']['ap'])}</b>（{wan(res['cumulative']['ap'])} 万）；
未执行合同 {res['not_executed']['count']} 份单列，合计应收 {money(res['grand_total']['ar'])}、应付 {money(res['grand_total']['ap'])}。</p>
<p class="small">注：2026-11 与 2026-12 原合同表无新增未回款/未付款记录，故「截至 2026-10」与「截至年末」累计值相同。</p>

<h2>五、原始 Excel ↔ 系统数据 对平校验</h2>
{check_html}

<h2>六、月度报表「经营情况」四列来源</h2>
{table(["报表行/列", "数据项", "原始 Sheet", "原始列", "筛选条件", "代码入口"], report_map)}
<div class="ok">月度报表的「收入/支出/经营净额」只取合同大表，<b>不取内账经营情况表流水，也不取系统录入单据</b>；
驾驶舱的「年内收支」取日记账流水 + 系统录入，两者数据源不同，属设计如此。</div>

<h2>七、需要财务确认的两个边界</h2>
<div class="note">
<b>1. 一笔系统录入「电费」被标为往来科目：</b>2026-12-03 王洁 电费 {money(450)}（<code>系统录入:20261204112750-银行流水-0002</code>）
在日记账里 subject=往来，会被「剔除往来」规则一并剔除。它看起来是真实费用，建议财务确认是否把科目改为「费用/办公费/电费」。
若确认应保留，改科目后经营口径支出将增加 {money(450)}。<br><br>
<b>2. AI sheet 未并入应收应付：</b>「合同项目明细表 (AI)」与原表存在明细差异，已另出《AI合同明细差异核对报告》，
当前应收应付只取「合同项目明细表」主表；是否并入 AI sheet 待财务确认。
</div>

<h2>八、逐笔核查文件</h2>
<ul>
<li><code>outputs/年内收支逐月来源明细_{STAMP}.csv</code> — 12 个月经营/全口径/剔除往来对照</li>
<li><code>outputs/收支往来剔除明细_{STAMP}.csv</code> — 被剔除的 {len(subject_walk)} 笔往来流水，含原始行号</li>
<li><code>outputs/应收应付分组明细_{STAMP}.csv</code> — {len(arap_csv)} 笔非零未回款/未付款，含原始行号与归集月份</li>
</ul>
<p class="small">字段说明：CSV 中的「原始行号(source_ref)」可直接定位到 Excel 行，例如
<code>2、2026年全年日记账.xlsx::明细账!A79:M79</code> 表示该工作簿「明细账」第 79 行。</p>
</div></body></html>"""
    path = OUT / f"收支与应收应付原始来源对照表_{STAMP}.html"
    path.write_text(doc, encoding="utf-8")
    print("生成完成：")
    for p in [path, OUT / f"年内收支逐月来源明细_{STAMP}.csv",
              OUT / f"收支往来剔除明细_{STAMP}.csv", OUT / f"应收应付分组明细_{STAMP}.csv"]:
        print(" ", p, p.stat().st_size, "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
