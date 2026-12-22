#!/usr/bin/env python3
"""AI 合同明细 sheet 差异核对（只读，不修改源文件、不并入核算）。

对比「合同项目明细表」与「合同项目明细表 (AI)」：
- 两表列结构基本一致（AI 表把「结算金额/结算差额-未退回」换成「提成点/提成」）；
- 按 项目名称+签约公司+销售+全款金额 判断是否重复；
- 输出 AI 表独有行、主表独有行、共有行，以及金额汇总差异。
输出：data/staging/contract_ai_check.csv + outputs/AI合同明细差异核对报告.html
"""
from __future__ import annotations

import csv
import html
import sys
from collections import Counter
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
SOURCE = Path.home() / "Desktop" / "工作流" / "1、合同登记-2026年OK.xlsx"
CSV_OUT = ROOT / "data" / "staging" / "contract_ai_check.csv"
HTML_OUT = ROOT.parent / "outputs" / "AI合同明细差异核对报告.html"

MAIN = "合同项目明细表"
AI = "合同项目明细表 (AI)"


def num(v) -> float:
    try:
        return float(str(v or "").replace(",", "").strip() or 0)
    except (TypeError, ValueError):
        return 0.0


def key_of(r) -> tuple:
    return (
        str(r[11] or "").strip(),       # 项目名称
        str(r[10] or "").strip(),       # 签约公司
        str(r[15] or "").strip(),       # 销售
        f"{num(r[18]):.2f}",            # 全款金额
    )


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def main() -> int:
    if not SOURCE.exists():
        print(f"源文件不存在：{SOURCE}", file=sys.stderr)
        return 1
    wb = openpyxl.load_workbook(SOURCE, data_only=True, read_only=True)
    if MAIN not in wb.sheetnames or AI not in wb.sheetnames:
        print("找不到合同项目明细表或 AI sheet", file=sys.stderr)
        return 1

    def read(name: str) -> list[tuple]:
        return [r for r in wb[name].iter_rows(min_row=3, values_only=True)
                if len(r) > 11 and r[11]]

    main_rows = read(MAIN)
    ai_rows = read(AI)
    wb.close()

    main_keys = Counter(key_of(r) for r in main_rows)
    ai_keys = Counter(key_of(r) for r in ai_rows)
    only_ai = ai_keys - main_keys
    only_main = main_keys - ai_keys
    shared = ai_keys & main_keys

    def total(rows, idx) -> float:
        return round(sum(num(r[idx]) for r in rows if len(r) > idx), 2)

    stat = {
        "main_count": len(main_rows), "ai_count": len(ai_rows),
        "shared": sum(shared.values()),
        "only_ai": sum(only_ai.values()), "only_main": sum(only_main.values()),
        "main_amount": total(main_rows, 18), "ai_amount": total(ai_rows, 18),
        "main_unrecv": total(main_rows, 23), "ai_unrecv": total(ai_rows, 23),
        "main_unpay": total(main_rows, 31), "ai_unpay": total(ai_rows, 31),
    }

    # AI 独有行导出 CSV
    seen: Counter = Counter()
    with CSV_OUT.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["来源sheet", "判定", "项目名称", "签约公司", "销售", "全款金额",
                    "应收金额", "实收金额", "未回款", "成本全款", "实付金额", "未付款",
                    "执行月份", "完成月份", "项目情况"])
        for name, rows, only in ((AI, ai_rows, only_ai), (MAIN, main_rows, only_main)):
            for r in rows:
                k = key_of(r)
                seen[k] += 1
                if only[k] and seen[k] <= only[k]:
                    w.writerow([name, "独有", r[11], r[10], r[15], num(r[18]), num(r[19]),
                                num(r[21]), num(r[23]), num(r[25]), num(r[26]), num(r[31]),
                                r[8], r[2], r[0]])

    rows_html = "".join(
        "<tr>" + "".join(f"<td>{esc(c)}</td>" for c in
                         [name, "独有", r[11], r[10], r[15], f"{num(r[18]):,.2f}",
                          f"{num(r[23]):,.2f}", f"{num(r[31]):,.2f}", r[8], r[0]]) + "</tr>"
        for name, rows, only in ((AI, ai_rows, only_ai), (MAIN, main_rows, only_main))
        for r in rows[:20] if only[key_of(r)]
    )

    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI合同明细差异核对报告 · 艾迪亚控股集团</title><style>
:root{{--ink:#1f2329;--muted:#646a73;--line:#e5e6eb;--bg:#fff;--soft:#f7f8fa;--brand:#1456f0;--warn:#d46b08}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--soft);color:var(--ink);font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC",sans-serif}}
.wrap{{max-width:1240px;margin:0 auto;padding:30px 20px 60px}}h1{{font-size:24px;margin:0 0 4px}}
h2{{font-size:17px;margin:26px 0 10px;padding-left:9px;border-left:4px solid var(--brand)}}
.sub{{color:var(--muted);margin-bottom:20px}}.card{{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:16px 20px;margin:12px 0}}
.note{{border-radius:8px;padding:12px 14px;margin:12px 0;font-size:13px;background:#fff4e2;color:#8a4b00;border:1px solid #ffd591}}
table{{width:100%;border-collapse:collapse;background:var(--bg);font-size:13px}}
th,td{{border:1px solid var(--line);padding:7px 9px;text-align:left}}th{{background:var(--soft)}}
</style></head><body><div class="wrap">
<h1>AI 合同明细差异核对报告</h1>
<div class="sub">数据源：1、合同登记-2026年OK.xlsx · 只读核对，未并入核算 · 2026-12-02</div>
<div class="note"><b>重要：</b>AI sheet 与主表的「结算金额/结算差额」两列被替换为「提成点/提成」，其余字段结构一致。两表若有大量重复，说明 AI sheet 是主表的子集或历史版本，不能重复计入核算。</div>
<div class="card"><table>
<tr><th>指标</th><th>主表（合同项目明细表）</th><th>AI sheet</th><th>差异</th></tr>
<tr><td>数据行数</td><td>{stat['main_count']}</td><td>{stat['ai_count']}</td><td>{stat['ai_count']-stat['main_count']}</td></tr>
<tr><td>共有行（同项目+公司+销售+金额）</td><td colspan="3">{stat['shared']}</td></tr>
<tr><td>主表独有行</td><td>{stat['only_main']}</td><td>—</td><td>—</td></tr>
<tr><td>AI 表独有行</td><td>—</td><td>{stat['only_ai']}</td><td>—</td></tr>
<tr><td>全款金额合计</td><td>{stat['main_amount']:,.2f}</td><td>{stat['ai_amount']:,.2f}</td><td>{stat['ai_amount']-stat['main_amount']:,.2f}</td></tr>
<tr><td>未回款合计</td><td>{stat['main_unrecv']:,.2f}</td><td>{stat['ai_unrecv']:,.2f}</td><td>{stat['ai_unrecv']-stat['main_unrecv']:,.2f}</td></tr>
<tr><td>未付款合计</td><td>{stat['main_unpay']:,.2f}</td><td>{stat['ai_unpay']:,.2f}</td><td>{stat['ai_unpay']-stat['main_unpay']:,.2f}</td></tr>
</table></div>
<h2>独有行样例（每表前 20 行）</h2>
<div class="card"><table><thead><tr><th>来源</th><th>判定</th><th>项目名称</th><th>签约公司</th><th>销售</th><th>全款金额</th><th>未回款</th><th>未付款</th><th>执行月份</th><th>项目情况</th></tr></thead>
<tbody>{rows_html or '<tr><td colspan="10">无独有行</td></tr>'}</tbody></table></div>
<div class="note">完整独有行清单见 contract_ai_check.csv。当前核算仍以主表为准，AI sheet 未并入。</div>
</div></body></html>"""
    HTML_OUT.parent.mkdir(parents=True, exist_ok=True)
    HTML_OUT.write_text(doc, encoding="utf-8")
    print(f"主表 {stat['main_count']} 行，AI sheet {stat['ai_count']} 行，"
          f"共有 {stat['shared']}，主表独有 {stat['only_main']}，AI 独有 {stat['only_ai']}")
    print(f"已生成 {CSV_OUT}")
    print(f"已生成 {HTML_OUT}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
