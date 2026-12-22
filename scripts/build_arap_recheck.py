#!/usr/bin/env python3
"""按会计 2026-12-05 最新口径复核系统应收应付，定位差异行。"""
from __future__ import annotations

import csv
import html
from collections import defaultdict
from datetime import datetime
from pathlib import Path

import openpyxl

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT.parent / "outputs"
BASE = Path("/Users/aidiya/Desktop/工作流")
STAMP = "2026-12-05"

# 会计 2026-12-05 截图数字
SHOT_AR = 4260325.92
SHOT_AP = 1620307.42
SHOT_AR_CAT = {"美团": 284600.0, "户外其他": 1021657.0, "无限极": 1408932.92,
               "线上": 1367000.0, "AI艾亿欧": 77637.0, "AI控股": 100499.0}
SHOT_AP_CAT = {"策划费": 34700.0, "媒介成本方": 1585607.42}


def num(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def money(v: float) -> str:
    return f"¥{v:,.2f}"


def esc(v) -> str:
    return html.escape(str(v if v is not None else ""))


def table(headers, rows):
    th = "".join(f"<th>{esc(h)}</th>" for h in headers)
    body = "".join("<tr>" + "".join(f"<td>{esc(c)}</td>" for c in r) + "</tr>" for r in rows)
    return f'<table><thead><tr>{th}</tr></thead><tbody>{body}</tbody></table>'


def main() -> int:
    OUT.mkdir(parents=True, exist_ok=True)
    rows = list(csv.DictReader((ROOT / "data/staging/contract.csv").open(encoding="utf-8-sig")))

    # 会计底表 keys
    wb = openpyxl.load_workbook(BASE / "9、应收账款与应付账款明细.xlsx", read_only=True, data_only=True)
    acc_ar_keys = set()
    for r in range(3, 30):
        v = [c.value for c in next(wb["应收账款"].iter_rows(min_row=r, max_row=r, max_col=12))]
        if v[1]:
            acc_ar_keys.add((str(v[1]).strip(), str(v[5]).strip()))
    for r in range(3, 11):
        v = [c.value for c in next(wb["AI应收账款"].iter_rows(min_row=r, max_row=r, max_col=15))]
        if v[5]:
            acc_ar_keys.add((str(v[5]).strip(), str(v[9]).strip()))
    acc_ap = defaultdict(float)
    for r in range(3, 51):
        v = [c.value for c in next(wb["应付账款"].iter_rows(min_row=r, max_row=r, max_col=16))]
        if v[5]:
            acc_ap[(str(v[5]).strip(), str(v[9]).strip())] += num(v[14])
    wb.close()

    sys_ar = sum(num(r["unpaid"]) for r in rows)
    sys_ap = sum(num(r["unpaid_pay"]) for r in rows)
    acc_base_ar = 4293801.96
    acc_base_ap = 1409917.42

    # 应收：系统有、会计底表无
    extra_ar_rows = []
    for r in rows:
        a = num(r["unpaid"])
        if abs(a) > 0.005:
            k = (r["project_name"].strip(), r["payee"].strip())
            if k not in acc_ar_keys:
                extra_ar_rows.append([r["source_ref"], r["project_name"], r["payee"],
                                      r["region"], r["completed_month"], r["exec_month"], a])
    extra_ar_total = sum(x[-1] for x in extra_ar_rows)

    # 应付：系统有、会计底表无 / 会计有系统无
    sys_ap_g = defaultdict(float)
    for r in rows:
        b = num(r["unpaid_pay"])
        if abs(b) > 0.005:
            sys_ap_g[(r["project_name"].strip(), r["cost_vendor"].strip())] += b
    extra_ap_rows = []
    for r in rows:
        b = num(r["unpaid_pay"])
        if abs(b) > 0.005:
            k = (r["project_name"].strip(), r["cost_vendor"].strip())
            if k not in acc_ap:
                extra_ap_rows.append([r["source_ref"], r["project_name"], r["cost_vendor"], b])
    extra_ap_total = sum(x[-1] for x in extra_ap_rows)
    missing_ap_rows = []
    for k, v in acc_ap.items():
        d = v - sys_ap_g.get(k, 0)
        if abs(d) > 0.005:
            missing_ap_rows.append([k[0], k[1], v, sys_ap_g.get(k, 0), d])
    missing_ap_total = sum(x[-1] for x in missing_ap_rows)

    # 应收反向：会计底表有、系统无（项目+客户聚合）
    sys_ar_g = defaultdict(float)
    for r in rows:
        a = num(r["unpaid"])
        if abs(a) > 0.005:
            sys_ar_g[(r["project_name"].strip(), r["payee"].strip())] += a
    missing_ar_rows = []
    acc_ar_g = defaultdict(float)
    wb = openpyxl.load_workbook(BASE / "9、应收账款与应付账款明细.xlsx", read_only=True, data_only=True)
    for r in range(3, 30):
        v = [c.value for c in next(wb["应收账款"].iter_rows(min_row=r, max_row=r, max_col=12))]
        if v[1]:
            acc_ar_g[(str(v[1]).strip(), str(v[5]).strip())] += num(v[11])
    for r in range(3, 11):
        v = [c.value for c in next(wb["AI应收账款"].iter_rows(min_row=r, max_row=r, max_col=15))]
        if v[5]:
            acc_ar_g[(str(v[5]).strip(), str(v[9]).strip())] += num(v[13])
    wb.close()
    for k, v in acc_ar_g.items():
        d = v - sys_ar_g.get(k, 0)
        if abs(d) > 0.005:
            missing_ar_rows.append([k[0], k[1], v, sys_ar_g.get(k, 0), d])

    def write_csv(name, header, data):
        p = OUT / name
        with p.open("w", encoding="utf-8-sig", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(header)
            w.writerows(data)
        return p

    csvs = [
        write_csv(f"会计复核_应收系统多算行_{STAMP}.csv",
                  ["原始行号", "项目名称", "收款方", "项目区域", "完成月份", "执行月份", "系统未回款"],
                  extra_ar_rows),
        write_csv(f"会计复核_应收会计有系统无_{STAMP}.csv",
                  ["项目名称", "收款方", "会计底表", "系统", "差额(会计-系统)"], missing_ar_rows),
        write_csv(f"会计复核_应付系统多算行_{STAMP}.csv",
                  ["原始行号", "项目名称", "成本方", "系统未付款"], extra_ap_rows),
        write_csv(f"会计复核_应付会计有系统无_{STAMP}.csv",
                  ["项目名称", "成本方", "会计底表", "系统", "差额(会计-系统)"], missing_ap_rows),
    ]

    # 分类口径
    def cat_ar(r):
        p = str(r.get("payee") or "")
        region = str(r.get("region") or "")
        if "三快在线" in p:
            return "美团"
        if "无限极" in p:
            return "无限极"
        if "线上合同" in region:
            return "线上"
        if "AI" in region or "AI" in str(r.get("accounting_type") or ""):
            return "AI艾亿欧" if str(r.get("company") or "") in ("艾亿欧", "传媒") else "AI控股"
        return "户外其他"

    sys_cat = defaultdict(float)
    for r in rows:
        a = num(r["unpaid"])
        if abs(a) > 0.005:
            sys_cat[cat_ar(r)] += a
    ar_cat_rows = [[k, money(sys_cat[k]), money(SHOT_AR_CAT[k]), money(sys_cat[k] - SHOT_AR_CAT[k])]
                   for k in SHOT_AR_CAT]
    ar_cat_rows.append(["合计", money(sum(sys_cat.values())), money(sum(SHOT_AR_CAT.values())),
                        money(sum(sys_cat.values()) - sum(SHOT_AR_CAT.values()))])

    def cat_ap(r):
        return "策划费" if "策划费" in str(r.get("cost_vendor") or "") else "媒介成本方"

    sys_ap_cat = defaultdict(float)
    for r in rows:
        b = num(r["unpaid_pay"])
        if abs(b) > 0.005:
            sys_ap_cat[cat_ap(r)] += b
    ap_cat_rows = [[k, money(sys_ap_cat[k]), money(SHOT_AP_CAT[k]), money(sys_ap_cat[k] - SHOT_AP_CAT[k])]
                   for k in SHOT_AP_CAT]
    ap_cat_rows.append(["合计", money(sum(sys_ap_cat.values())), money(sum(SHOT_AP_CAT.values())),
                        money(sum(sys_ap_cat.values()) - sum(SHOT_AP_CAT.values()))])

    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>会计最新口径应收应付复核报告</title>
<style>
body{{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f2937;background:#f7f8fa;margin:0;padding:28px;line-height:1.65}}
.wrap{{max-width:1200px;margin:0 auto;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:28px 32px}}
h1{{font-size:24px;margin:0 0 6px}} h2{{font-size:18px;margin:30px 0 12px;border-left:4px solid #dc2626;padding-left:10px}}
.sub{{color:#6b7280;font-size:13px;margin-bottom:22px}}
table{{width:100%;border-collapse:collapse;font-size:13px;margin:10px 0 18px}}
th,td{{border:1px solid #e5e7eb;padding:7px 9px;text-align:left;vertical-align:top}}
th{{background:#fef2f2;color:#991b1b;font-weight:600;white-space:nowrap}}
tr:nth-child(even) td{{background:#fafafa}}
.kpis{{display:grid;grid-template-columns:repeat(4,1fr);gap:12px;margin:18px 0}}
.kpi{{background:#f8fafc;border:1px solid #e5e7eb;border-radius:10px;padding:14px}}
.kpi b{{display:block;font-size:17px;color:#0f172a}} .kpi span{{font-size:12px;color:#64748b}}
.warn{{background:#fef2f2;border:1px solid #fecaca;border-radius:8px;padding:12px 14px;font-size:13px;color:#7f1d1d;margin:14px 0}}
.info{{background:#eff6ff;border:1px solid #bfdbfe;border-radius:8px;padding:12px 14px;font-size:13px;color:#1e3a8a;margin:14px 0}}
code{{background:#f1f5f9;padding:1px 5px;border-radius:4px;font-size:12px}}
.small{{font-size:12px;color:#64748b}}
</style></head><body><div class="wrap">
<h1>会计最新口径应收应付复核报告</h1>
<div class="sub">生成时间：{datetime.now():%Y-%m-%d %H:%M}　|　会计截图日期：2026-12-05　|　对比基准：系统合同大表 1178 行</div>

<h2>一、总额差异</h2>
<div class="kpis">
<div class="kpi"><b>{money(sys_ar)}</b><span>系统应收账款</span></div>
<div class="kpi"><b>{money(SHOT_AR)}</b><span>会计应收账款</span></div>
<div class="kpi"><b>{money(sys_ap)}</b><span>系统应付账款</span></div>
<div class="kpi"><b>{money(SHOT_AP)}</b><span>会计应付账款</span></div>
</div>
<div class="warn"><b>结论：系统应收比会计多 {money(sys_ar - SHOT_AR)}，应付比会计多 {money(sys_ap - SHOT_AP)}。</b><br>
差异不是取数错误，是<b>口径差异</b>：系统按用户 2026-12-02 拍板「直接取合同大表未回款/未付款列」，
把 2022–2027 年全部 1178 行中有余额的行都算进来；会计底表只保留当前有效应收应付 27+8 行应收、48 行应付。</div>

<h2>二、按会计分类口径逐项对比</h2>
<h3>应收账款</h3>
{table(["分类", "系统", "会计", "差额(系统-会计)"], ar_cat_rows)}
<h3>应付账款</h3>
{table(["分类", "系统", "会计", "差额(系统-会计)"], ap_cat_rows)}
<div class="info">「美团」「线上」完全一致；差异集中在<b>户外其他（多 {money(386950)}）</b>、
<b>AI艾亿欧（少 {money(72861)}）</b>、<b>AI控股（少 {money(64500)}）</b>、无限极（多 {money(9911)}）。</div>

<h2>三、应收差异根因（系统多 {money(sys_ar - SHOT_AR)}）</h2>
<p>系统取了 {len(extra_ar_rows)} 笔会计未列入的未回款，合计 <b>{money(extra_ar_total)}</b>；
会计列入但系统未取或金额不同的净额 <b>{money(sum(x[-1] for x in missing_ar_rows))}</b>；
另有会计在底表基础上手工调减 ¥33,476.04。<b>{money(extra_ar_total)} − {money(sum(x[-1] for x in missing_ar_rows))} − ¥33,476.04 = {money(sys_ar - SHOT_AR)}</b>。</p>
{table(["原始行号", "项目", "收款方", "区域", "完成月份", "执行月份", "系统金额"], extra_ar_rows[:20])}
<div class="warn"><b>主要问题：</b>
① <b>往年合同混入</b>：云工场2025 ¥239,200、蒜香经典味道 ¥97,500、企能软件 ¥4,776，均为 2025 年执行；
② <b>未执行+无收款方合同混入</b>：金蝶多城市电梯 ¥100,930、金蝶盘锦 ¥19,800；
③ <b>同一项目口径不一致</b>：系统「金蝶软件2026年石家庄高铁刷屏」¥99,999（未执行），会计「金蝶软件2027年石家庄高铁刷屏」¥199,998；
④ <b>AI 分类缺失</b>：系统把 AI 艾亿欧/控股的应收漏到户外其他，AI艾亿欧少 ¥72,861、AI控股少 ¥64,500；
⑤ <b>系统漏取</b>：亦庄天街 ¥796.04 未回款为 0/未导入。</div>

<h2>四、应付差异根因（系统多 {money(sys_ap - SHOT_AP)}）</h2>
<p>系统取了 {len(extra_ap_rows)} 笔会计未列入的未付款，合计 <b>{money(extra_ap_total)}</b>；
会计列入但系统未取或金额不同的净额 <b>{money(missing_ap_total)}</b>；
会计在底表基础上手工调增 ¥210,390。<b>{money(extra_ap_total)} − {money(missing_ap_total)} − ¥210,390 = {money(sys_ap - SHOT_AP)}</b>。</p>
{table(["原始行号", "项目", "成本方", "系统金额"], extra_ap_rows[:22])}
<h3>会计有、系统无 / 金额不同</h3>
{table(["项目", "成本方", "会计", "系统", "差额"], [[r[0], r[1], money(r[2]), money(r[3]), money(r[4])] for r in missing_ap_rows])}
<div class="warn"><b>主要问题：</b>
① <b>云工场2025 应付整组混入</b>：系统 ¥553,600 + ¥42,300×2 + ¥35,000 + ¥22,500×2 + ¥11,178.5 + ¥3,950 + ¥2,000 − ¥423,600（冲销）；
② <b>坏账处理行混入</b>：海忠恒律师事务所 ¥52,000、海信日立 ¥48,000、浦江智隆 ¥6,750、中蔓服装 ¥5,720 等均标注「坏账处理」；
③ <b>成本方名称不一致</b>：微盈印力系统记「印力商用置业有限公司」¥190,242.50，会计记「恒瑞侨香物业发展(深圳)有限公司」¥192,223.77，同一业务不同供应商；
④ <b>往年/未执行混入</b>：上海静谦 ¥2,000（2022）、鹿境 ¥1,430.20（2024）、凡士林 ¥1,200 等。</div>

<h2>五、需要财务拍板</h2>
<div class="info">
1. <b>是否切换数据源</b>：系统改为直接读《9、应收账款与应付账款明细.xlsx》（会计维护），而非合同大表全量？
这样自动与会计一致，但会计需每月更新该文件。<br>
2. <b>是否加排除规则</b>：在合同大表上按「合同所属年份≥2026 且 执行月份≠未执行 且 成本方不含坏账处理」过滤，
可消除大部分差异，但无法解决 AI 分类与成本方名称不一致。<br>
3. <b>AI 应收是否并入</b>：会计把 AI sheet 8 笔 ¥135,387 计入，系统此前未并入；若并入需明确是覆盖还是追加。<br>
4. <b>金蝶项目年份/名称</b>：系统「2026年石家庄」¥99,999 与会计「2027年石家庄」¥199,998 哪个为准？<br>
5. <b>微盈印力成本方</b>：印力商用置业 ¥190,242.50 与恒瑞侨香 ¥192,223.77 是否为同一笔业务的不同供应商？
</div>

<h2>六、逐笔核查文件</h2>
<ul>
{''.join(f'<li><code>outputs/{p.name}</code></li>' for p in csvs)}
</ul>
<div class="small">注：会计底表《9、应收账款与应付账款明细.xlsx》最后修改于 2026-11-25，汇总 sheet 应收 ¥4,293,801.96 / 应付 ¥1,409,917.42；
截图为会计 2026-12-05 最新计算，分别调整为 ¥4,260,325.92 / ¥1,620,307.42，调整明细尚未回写文件。</div>
</div></body></html>"""
    path = OUT / f"会计最新口径应收应付复核报告_{STAMP}.html"
    path.write_text(doc, encoding="utf-8")
    print("生成：", path)
    for p in csvs:
        print(" ", p.name, p.stat().st_size, "bytes")
    print(f"\n差额校验：应收 {money(sys_ar-SHOT_AR)}，应付 {money(sys_ap-SHOT_AP)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
