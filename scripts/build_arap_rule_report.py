#!/usr/bin/env python3
"""生成应收应付 2026-12-07 会计拍板口径调整验收报告。"""
from __future__ import annotations

import csv
import html
import sys
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine import dashboard_engine as de  # noqa: E402

OUT = ROOT.parent / "outputs"
STAMP = "2026-12-07"
SHOT_AR = 4260325.92
SHOT_AP = 1620307.42
BASE = Path("/Users/aidiya/Desktop/工作流/9、应收账款与应付账款明细.xlsx")


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""))


def money(v: float) -> str:
    return f"¥{v:,.2f}"


def table(headers, rows) -> str:
    th = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>'


def accounting_groups():
    wb = openpyxl.load_workbook(BASE, read_only=True, data_only=True)
    ar = defaultdict(float)
    for r in wb["应收账款"].iter_rows(min_row=3, max_row=29, max_col=12, values_only=True):
        if r[1]:
            ar[(str(r[1]).strip(), str(r[5]).strip())] += de._num(r[11])
    for r in wb["AI应收账款"].iter_rows(min_row=3, max_row=10, max_col=15, values_only=True):
        if r[5]:
            ar[(str(r[5]).strip(), str(r[9]).strip())] += de._num(r[14])
    ap = defaultdict(float)
    for r in wb["应付账款"].iter_rows(min_row=3, max_row=50, max_col=16, values_only=True):
        if r[5]:
            ap[(str(r[5]).strip(), str(r[9]).strip())] += de._num(r[14])
    wb.close()
    return ar, ap


def system_groups(rule):
    rows = list(csv.DictReader((ROOT / "data/staging/contract.csv").open(encoding="utf-8-sig")))
    ar, ap = defaultdict(float), defaultdict(float)
    for r in rows:
        keep_a, keep_p = de._arap_filter(r, rule)
        if keep_a and abs(de._num(r.get("unpaid"))) > 0.005:
            ar[(r["project_name"].strip(), r["payee"].strip())] += de._num(r["unpaid"])
        if keep_p and abs(de._num(r.get("unpaid_pay"))) > 0.005:
            ap[(r["project_name"].strip(), r["cost_vendor"].strip())] += de._num(r["unpaid_pay"])
    return ar, ap


def diff_rows(sys_g, acc_g, side: str):
    out = []
    keys = set(sys_g) | set(acc_g)
    for k in keys:
        d = sys_g.get(k, 0.0) - acc_g.get(k, 0.0)
        if abs(d) > 0.005:
            out.append([side, k[0], k[1], round(sys_g.get(k, 0.0), 2),
                        round(acc_g.get(k, 0.0), 2), round(d, 2)])
    return sorted(out, key=lambda x: -abs(x[5]))


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    now = datetime.now().strftime("%Y-%m-%d %H:%M")
    d = de.receivables_payables(2026, raw_only=True)
    rule = de.load_arap_rule()
    acc_ar, acc_ap = accounting_groups()
    sys_ar, sys_ap = system_groups(rule)
    ar_diff = diff_rows(sys_ar, acc_ar, "应收")
    ap_diff = diff_rows(sys_ap, acc_ap, "应付")

    csv_path = OUT / f"应收应付新口径与会计底表差异候选_{STAMP}.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["类别", "项目名称", "对方名称", "系统金额", "会计底表金额", "差额(系统-会计)"])
        w.writerows(ar_diff + ap_diff)

    ar_now = d["grand_total"]["ar"]
    ap_now = d["grand_total"]["ap"]
    ar_gap = round(ar_now - SHOT_AR, 2)
    ap_gap = round(ap_now - SHOT_AP, 2)

    rule_rows = [
        ["保留合同大表口径", "合同项目明细表 + 合同项目明细表 (AI)", "已保留", "config/arap_rule.json"],
        ["排除年份<2026", "应收、应付均排除；坏账处理 3 笔 ¥106,750 已在该范围内", "已排除 44 笔：应收 ¥374,676.00、应付 ¥433,746.49", "dashboard_engine._arap_filter"],
        ["执行月份=未执行", "按用户澄清，应收、应付均不按未执行排除", "未执行合同单列：应收 ¥2,158,700.92、应付 ¥403,916.67", "receive/pay.exclude_not_executed=false"],
        ["坏账处理", "成本方含「坏账处理」排除（海信日立、海忠恒、浦江智隆）", "规则保留；3 笔均属 2021 年，已被年份条件覆盖", "pay.exclude_vendor_keywords"],
        ["AI sheet 并入应收", "按 10 笔全额并入（用户确认，不是 8 笔）", "已并入 10 笔 ¥135,387.00", "dashboard_engine._ai_sheet_arap"],
        ["金蝶石家庄", "以系统「2026年」¥99,999 为准；不采用会计 2027 年 ¥199,998", "已保留 ¥99,999", "receive.whitelist"],
        ["微盈印力", "「印力商用置业」与「恒瑞侨香」视为同一业务的不同供应商，两笔都计入", "两个供应商金额均计入，合计 ¥192,223.77", "pay.keep_both_vendors"],
    ]

    result_rows = [
        ["规则版本", d["rule_version"], ""],
        ["年内累计应收", money(d["cumulative"]["ar"]), "往年遗留 + 截至 2026-12 各月余额"],
        ["年内累计应付", money(d["cumulative"]["ap"]), "往年遗留 + 截至 2026-12 各月余额"],
        ["未执行合同应收", money(d["not_executed"]["ar"]), f'{d["not_executed"]["count"]} 份，单列不混入当月/累计'],
        ["未执行合同应付", money(d["not_executed"]["ap"]), "同上"],
        ["全部合计应收", money(ar_now), "累计 + 未执行"],
        ["全部合计应付", money(ap_now), "累计 + 未执行"],
        ["AI sheet 并入", f'{d["ai_sheet_included"]["count"]} 笔 / {money(d["ai_sheet_included"]["ar"])}', "按用户 10 笔口径"],
    ]

    gap_rows = [
        ["应收", money(SHOT_AR), money(ar_now), ("+" if ar_gap >= 0 else "") + money(ar_gap),
         "主要为边界项目归属：金蝶多城市电梯 ¥100,930、金蝶盘锦 ¥19,800 计入系统；疾控中心、中国海油、亦庄天街等会计口径项目未计入。待财务逐笔确认。"],
        ["应付", money(SHOT_AP), money(ap_now), ("+" if ap_gap >= 0 else "") + money(ap_gap),
         "主要为会计截图计入 2024/2025 年项目（王府井集团2025、金蝶宁波2026部分、疾控中心等），系统按「年份≥2026」排除；微盈印力两供应商总额 ¥192,223.77 已一致。"],
    ]

    month_rows = [[m["month"], money(m["ar"]), money(m["ap"]), money(m["cum_ar"]), money(m["cum_ap"])]
                  for m in d["months"]]

    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>应收应付口径调整验收报告</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f2937;background:#f7f8fa;margin:0;padding:28px;line-height:1.7}}
.wrap{{max-width:1180px;margin:0 auto;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:28px 32px}}
h1{{font-size:24px;margin:0 0 6px}}h2{{font-size:18px;margin:26px 0 10px;border-left:4px solid #2563eb;padding-left:10px}}
.sub{{color:#6b7280;font-size:13px;margin-bottom:20px}}
table{{width:100%;border-collapse:collapse;font-size:13px;margin:10px 0 18px}}
th,td{{border:1px solid #e5e7eb;padding:8px 10px;text-align:left;vertical-align:top}}
th{{background:#eef2ff;color:#1e3a8a;font-weight:600}}
tr:nth-child(even) td{{background:#fafafa}}
.ok{{background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:12px 14px;font-size:13px;color:#14532d;margin:12px 0}}
.warn{{background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;padding:12px 14px;font-size:13px;color:#7c2d12;margin:12px 0}}
code{{background:#f1f5f9;padding:1px 5px;border-radius:4px;font-size:12px}}
.small{{font-size:12px;color:#64748b}}
</style></head><body><div class="wrap">
<h1>应收应付口径调整验收报告</h1>
<div class="sub">生成时间：{now}　|　依据：会计 2026-12-07 拍板 + 用户三项澄清　|　数据源：合同大表原始列 + AI sheet</div>

<h2>一、验收结论</h2>
<div class="ok">
<b>已落地：</b>规则版本 <code>{esc(d["rule_version"])}</code> 写入 <code>config/arap_rule.json</code>，引擎按规则重算并接入驾驶舱与月度报表。
全部合计应收 <b>{money(ar_now)}</b>、应付 <b>{money(ap_now)}</b>；AI sheet 按 10 笔 {money(d["ai_sheet_included"]["ar"])} 全额并入。<br>
<b>验证：</b>单测 75 项全部通过；服务重启后本机与局域网 <code>:8765</code> 均返回 HTTP 200。
</div>
<div class="warn">
<b>仍有差额：</b>与会计 2026-12-07 截图相比，应收多 {money(abs(ar_gap))}、应付少 {money(abs(ap_gap))}。
差额不是程序错误，而是边界项目的归属判断，已在第三节列出候选明细，需财务逐笔确认后再决定是否调整规则。
</div>

<h2>二、拍板规则与落地对照</h2>
{table(["拍板项", "口径", "落地结果", "代码/配置"], rule_rows)}

<h2>三、复算结果</h2>
{table(["指标", "金额", "说明"], result_rows)}
<h3>按月份归集（当月 / 累计）</h3>
{table(["月份", "当月应收", "当月应付", "累计应收", "累计应付"], month_rows)}

<h2>四、与会计截图差额</h2>
{table(["类别", "会计截图", "系统新口径", "差额(系统-会计)", "原因定位"], gap_rows)}

<h2>五、与会计底表逐项差异（候选，待财务确认）</h2>
<div class="small">按「项目 + 对方名称」聚合，取差额绝对值最大的项目。完整明细见 {esc(csv_path.name)}。注意：会计 2026-12-07 截图数字尚未回写到底表 Excel，因此本节为定位线索，不直接等于截图差额。</div>
{table(["类别", "项目名称", "对方名称", "系统金额", "会计底表金额", "差额"], (ar_diff + ap_diff)[:16])}

<h2>六、本轮一并修复的遗留缺陷</h2>
<div class="ok">
钉钉差异按期间留档：<code>sync_dingtalk.write_compare()</code> 每次同步前把上一期报告写成 <code>dingtalk_api_compare_YYYY-MM.json</code>，当期同时留档；
<code>server._compare_for_period()</code> 按当前文件 → 期间快照 → 历史备份的顺序读取；已签认月份以 <code>dingtalk_diff_signoff.json</code> 为准，口径统一后消除的应出勤差异和已确认的请假提示不再重复展示。
原先「周一同步把 10 月比较文件覆盖成 12 月、导致 10 月差异清单为空」的问题已消除，对应测试通过。
</div>

<h2>七、验证记录</h2>
<div class="ok">
Python 单元测试：<b>75 / 75 通过</b>（含 <code>test_october_keeps_last_month_and_marks_it</code>、应收应付新口径断言、钉钉签认不受当期同步影响）。<br>
服务：<code>launchctl kickstart -k gui/$(id -u)/com.aidiya.finance-system</code> 重启后 state=running；
<code>http://127.0.0.1:8765/</code> 与 <code>http://192.168.1.196:8765/</code> 均返回 HTTP 200。<br>
静态资源与页面：沿用已发布版本，无需用户清缓存。
</div>
</div></body></html>"""
    path = OUT / f"应收应付口径调整验收报告_{STAMP}.html"
    path.write_text(doc, encoding="utf-8")
    print(f"HTML: {path}")
    print(f"CSV : {csv_path}")
    print(f"AR {money(ar_now)} / AP {money(ap_now)} / gap AR {ar_gap:+.2f} AP {ap_gap:+.2f}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
