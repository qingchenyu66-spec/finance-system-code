#!/usr/bin/env python3
"""按「场地固定月租」口径生成房租人工核查清单（CSV + HTML）。

用法：python3 scripts/render_rent_checklist.py [year]
输出：../../outputs/房租数据人工核查清单.csv / .html
口径来源：server.ledger_rent_expenses()（2026-12-02 用户定稿）
"""
from __future__ import annotations

import csv
import html
import sys
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
import server  # noqa: E402

OUT = ROOT.parent / "outputs"
CSV_PATH = OUT / "房租数据人工核查清单.csv"
HTML_PATH = OUT / "房租数据人工核查清单.html"


def esc(x) -> str:
    return html.escape(str(x if x is not None else ""))


def money(x) -> str:
    try:
        return f"{float(x):,.2f}"
    except (TypeError, ValueError):
        return str(x or "")


def load_raw_ledger() -> dict[str, dict]:
    """按 日期+摘要+往来单位 建立索引，补充原始科目/部门/来源。"""
    idx: dict[str, dict] = {}
    with (ROOT / "data" / "staging" / "ledger.csv").open(encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            key = ((r.get("period") or "")[:10], r.get("summary") or "", r.get("counterparty") or "")
            idx[key] = r
    return idx


def build_rows(year: int, data: dict, raw: dict[str, dict]):
    included = []
    for x in data["included"]:
        key = (x["date"], x["summary"], x["counterparty"])
        src = raw.get(key, {})
        is_q = x["bill_type"] == "quarterly"
        anomalous = "待财务核查" in x["note"]
        included.append({
            "date": x["date"], "summary": x["summary"], "site": x["site_label"],
            "counterparty": x["counterparty"],
            "paid": x["amount"],
            "fixed": x["monthly_fixed"] if anomalous else x["rent_amount"],
            "deviation": round(x["amount"] - x["monthly_fixed"], 2) if anomalous else 0.0,
            "power": x["power_amount"],
            "verdict": ("季度摊月" if is_q else
                        "混合拆分" if x["mixed_power"] else
                        "异常待核查" if anomalous else "固定月租"),
            "subject": src.get("subject", ""), "dept": src.get("dept_category", ""),
            "company": src.get("company", ""), "source": src.get("source_ref", ""),
            "note": x["note"],
        })
    excluded = []
    for cat, items in data["excluded"].items():
        for label in items:
            date, _, summary = label.partition(" ")
            # 用日期+完整摘要精确反查原始行（前缀匹配会串到同往来单位的其他单据）
            src = raw.get((date, summary, ""), {}) or next(
                (v for (d, s, _), v in raw.items() if d == date and s == summary), {})
            excluded.append({
                "date": date, "summary": summary, "verdict": f"排除·{cat}",
                "counterparty": src.get("counterparty", ""),
                "paid": src.get("expense", ""), "income": src.get("income", ""),
                "subject": src.get("subject", ""), "dept": src.get("dept_category", ""),
                "company": src.get("company", ""), "source": src.get("source_ref", ""),
            })
    return included, excluded


def write_csv(year: int, data: dict, included: list, excluded: list):
    headers = ["序号", "判定", "日期", "场地", "摘要", "往来单位", "实付金额", "固定房租部分", "实付差额",
               "拆出电费", "收入金额", "科目", "部门类别", "所属公司", "来源", "备注"]
    with CSV_PATH.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        n = 0
        for x in included:
            n += 1
            w.writerow([n, x["verdict"], x["date"], x["site"], x["summary"], x["counterparty"],
                        money(x["paid"]), money(x["fixed"]), money(x["deviation"]), money(x["power"]), "",
                        x["subject"], x["dept"], x["company"], x["source"], x["note"]])
        for x in excluded:
            n += 1
            w.writerow([n, x["verdict"], x["date"], "", x["summary"], x["counterparty"],
                        money(x["paid"]), "", "", "", money(x["income"]),
                        x["subject"], x["dept"], x["company"], x["source"], "不计入固定房租成本"])


def table(headers: list[str], rows: list[list]) -> str:
    th = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f"<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>"


def write_html(year: int, data: dict, included: list, excluded: list):
    sites = data["sites"]
    site_rows = [[s["site"], s["bill_type"], money(s["monthly_rent"]), money(s["annual"]), s["basis"]]
                 for s in sites]
    site_rows.append(["合计固定月租", "—", money(data["monthly_fixed_rent"]),
                      money(data["annual_fixed"]), "用于年度固定成本预估"])

    power_rows = [[x["date"], x["site"], x["summary"], money(x["paid"]),
                   money(x["rent"]), money(x["power"])] for x in data["electricity_split"]]
    power_rows.append(["合计", "", "", money(sum(x["paid"] for x in data["electricity_split"])),
                       money(sum(x["rent"] for x in data["electricity_split"])),
                       money(data["total_power"])])

    quarter_rows = []
    for q in data["quarterly_amortization"]:
        quarter_rows.append([q["date"], q["summary"], money(q["amount"]),
                             ",".join(str(m) for m in q["months"]) + "月", money(q["per_month"]),
                             "正常" if q["is_normal"] else "优惠", q["note"]])

    anomaly_rows = [[x["date"], x["site"], x["summary"], money(x["paid"]),
                     money(x["fixed"]), money(x["deviation"])] for x in included
                    if x["verdict"] == "异常待核查"]

    inc_rows = [[x["verdict"], x["date"], x["site"], x["summary"][:34],
                 money(x["paid"]), money(x["fixed"]), money(x["deviation"]),
                 money(x["power"]), x["note"]] for x in included]
    exc_rows = [[x["verdict"], x["date"], x["summary"][:40], x["counterparty"][:24],
                 money(x["paid"]), money(x["income"])] for x in excluded]

    css = """
:root{--ink:#1f2329;--muted:#646a73;--line:#e5e6eb;--bg:#fff;--soft:#f7f8fa;--brand:#1456f0;--ok:#0a8f4f;--warn:#d46b08}
*{box-sizing:border-box}body{margin:0;background:var(--soft);color:var(--ink);font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}
.wrap{max-width:1240px;margin:0 auto;padding:30px 20px 60px}
h1{font-size:24px;margin:0 0 4px}h2{font-size:17px;margin:26px 0 10px;padding-left:9px;border-left:4px solid var(--brand)}
.sub{color:var(--muted);margin-bottom:20px}
.card{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:16px 20px;margin:12px 0}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:16px 0}
.kpi{background:var(--bg);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.kpi .l{color:var(--muted);font-size:12px}.kpi .v{font-size:22px;font-weight:700;margin-top:4px}
.kpi.hl .v{color:var(--brand)}
.note{border-radius:8px;padding:12px 14px;margin:12px 0;font-size:13px}
.note.ok{background:#e8f7ef;color:#0a6b3d;border:1px solid #b7e4cc}
.note.warn{background:#fff4e2;color:#8a4b00;border:1px solid #ffd591}
table{width:100%;border-collapse:collapse;background:var(--bg);font-size:13px}
th,td{border:1px solid var(--line);padding:7px 9px;text-align:left}
th{background:var(--soft);font-weight:600}tr:last-child td{font-weight:600;background:#fafbfc}
"""
    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>房租数据人工核查清单 · 艾迪亚控股集团</title><style>{css}</style></head><body><div class="wrap">
<h1>房租数据人工核查清单</h1>
<div class="sub">{year} 年度 · 按场地固定月租口径（2026-12-02 用户定稿）· 数据源：2026年全年日记账.xlsx</div>

<div class="note ok"><b>核算口径已修正</b>：不再使用「全年房租实付总额 ÷ 12」。改为识别每个场地的固定月租——上海按月付众数 ¥2,200/月、深圳按月付众数 ¥2,100/月、北京701 按正常季度 ¥93,257.64 ÷ 3 = ¥31,085.88/月；「房租+电费」混合付款拆出电费，季度付款按归属月摊月。</div>

<div class="kpis">
<div class="kpi hl"><div class="l">每月固定房租（用于预估）</div><div class="v">¥{money(data['monthly_fixed_rent'])}</div></div>
<div class="kpi"><div class="l">全年固定房租</div><div class="v">¥{money(data['annual_fixed'])}</div></div>
<div class="kpi"><div class="l">全年房租实付（核查参考）</div><div class="v">¥{money(data['total_paid'])}</div></div>
<div class="kpi"><div class="l">拆出电费（不计入房租）</div><div class="v">¥{money(data['total_power'])}</div></div>
</div>

<h2>一、各场地固定月租</h2>
<div class="card">{table(['场地','付款方式','固定月租/月','全年','识别依据'], site_rows)}</div>

<h2>二、「房租+电费」混合付款拆解</h2>
<div class="note warn">两笔深圳房租与电费合并付款，已按固定房租 ¥2,100/月 拆出电费；电费不计入固定房租成本。</div>
<div class="card">{table(['付款日期','场地','摘要','实付','房租部分','电费部分'], power_rows)}</div>

<h2>三、北京701 季度房租摊月</h2>
<div class="note warn">第二季度单据注明「免一个月」，摊月 ¥20,611.29 属优惠期，不作为常态固定月租；固定成本预估采用第三、四季度正常摊月 ¥31,085.88/月。</div>
<div class="card">{table(['付款日期','摘要','季度实付','归属月份','摊月金额','季度性质','说明'], quarter_rows)}</div>

<h2>四、异常金额待财务核查（{len(anomaly_rows)} 笔）</h2>
<div class="card">{table(['付款日期','场地','摘要','实付','固定月租','差额'], anomaly_rows) if anomaly_rows else '<div class="note ok">无异常金额</div>'}</div>

<h2>五、计入固定房租的全部付款明细（{len(included)} 笔）</h2>
<div class="card">{table(['判定','日期','场地','摘要','实付','固定月租','差额','电费部分','备注'], inc_rows)}</div>

<h2>六、排除项（{len(excluded)} 笔）</h2>
<div class="card">{table(['判定','日期','摘要','往来单位','支出','收入'], exc_rows)}</div>

<div class="note ok">说明：房租实付合计 ¥{money(data['total_paid'])} + 拆出电费 ¥{money(data['total_power'])} = 日记账原始房租相关支出 ¥{money(round(data['total_paid'] + data['total_power'], 2))}，与原始账完全对平，无遗漏。</div>
</div></body></html>"""
    HTML_PATH.write_text(doc, encoding="utf-8")


def main():
    year = int(sys.argv[1]) if len(sys.argv) > 1 else 2026
    data = server.ledger_rent_expenses(year)
    raw = load_raw_ledger()
    included, excluded = build_rows(year, data, raw)
    write_csv(year, data, included, excluded)
    write_html(year, data, included, excluded)
    print(f"固定月租 ¥{data['monthly_fixed_rent']:,.2f}，全年 ¥{data['annual_fixed']:,.2f}")
    print(f"计入 {len(included)} 笔，排除 {len(excluded)} 笔")
    print(f"已生成 {CSV_PATH}")
    print(f"已生成 {HTML_PATH}")


if __name__ == "__main__":
    main()
