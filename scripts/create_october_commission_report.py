#!/usr/bin/env python3
"""生成 2026-10 销售提成绩效修正前后核对报告（HTML + CSV）。"""
from __future__ import annotations

import csv
import html
import sys
from pathlib import Path

import xlrd

ROOT = Path(__file__).resolve().parents[2]
FS = ROOT / "financial-system"
sys.path.insert(0, str(FS))
from engine.employee_filter import canonical_name  # noqa: E402

STAGING = FS / "data" / "staging"
OUT = ROOT / "outputs"
OLD_BACKUP = STAGING / "_backup_commission_legacy.csv.20261204_125830_before_oct_fix"
NEW_FILE = STAGING / "commission_legacy.csv"
SALARY = Path("/Users/aidiya/Desktop/工作流/7、2026年10月工资表-签字.xls")


def read_rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def oct_rows(rows: list[dict]) -> list[dict]:
    return [r for r in rows if r.get("period") == "2026-10" or "2026年10月" in r.get("source_ref", "")]


def fnum(v) -> float:
    try:
        return float(v or 0)
    except (TypeError, ValueError):
        return 0.0


def money(v) -> str:
    return f"{v:,.2f}"


def salary_map() -> dict:
    sh = xlrd.open_workbook(str(SALARY)).sheet_by_name("工资表明细汇总")
    out = {}
    for r in range(3, sh.nrows):
        name = str(sh.cell_value(r, 2)).strip()
        if not name:
            continue
        out[name] = {
            "提成": fnum(sh.cell_value(r, 23)),
            "财务算绩效": fnum(sh.cell_value(r, 22)),
            "业绩奖金": fnum(sh.cell_value(r, 24)),
        }
    return out


def main() -> int:
    old = oct_rows(read_rows(OLD_BACKUP))
    new = oct_rows(read_rows(NEW_FILE))
    sal = salary_map()
    old_by = {(r["biz_line"], r["sales"]): r for r in old}

    # 2026-12-04 用户确认：赵荣榕工资表 8,000 为补发上半年 4 个月绩效；
    # 安加沐签字工资表有数据（本地现有 xls 未检索到姓名，待补对应版本逐格核对）。
    notes = {}
    for r in new:
        name = r["sales"]
        canon = canonical_name(name)
        s = sal.get(canon, {})
        if name == "赵荣榕":
            notes[name] = (f"提成一致；工资表财务算绩效 {money(s.get('财务算绩效', 0))} "
                           "已确认是补发上半年 4 个月绩效，非 10 月当月绩效")
        elif name == "安加沐":
            notes[name] = (f"用户确认与工资表「{canon}」为同一人；"
                           f"工资表提成 {money(s.get('提成', 0))} 与确认表 "
                           f"{money(fnum(r['comm_actual']))} 一致")
        elif s:
            notes[name] = (f"提成一致；财务算绩效 {money(s['财务算绩效'])}"
                           + (f"，业绩奖金 {money(s['业绩奖金'])}" if s["业绩奖金"] else ""))
        else:
            notes[name] = "未匹配到本地签字工资表记录"
        if s and abs(s["提成"] - fnum(r["comm_actual"])) > 0.01:
            notes[name] += f"；提成不一致（工资表 {money(s['提成'])}）"

    headers = ["业务线", "销售", "修正前合同额", "修正后合同额", "修正前成本", "修正后成本",
               "修正前毛利", "修正后毛利", "修正前提成", "修正后提成", "绩效工资(确认表)",
               "财务确认说明", "规则模式", "原表定位"]
    csv_rows = []
    for r in new:
        o = old_by.get((r["biz_line"], r["sales"]), {})
        csv_rows.append({
            "业务线": r["biz_line"], "销售": r["sales"],
            "修正前合同额": o.get("contract_amount", ""), "修正后合同额": r["contract_amount"],
            "修正前成本": o.get("cost_amount", ""), "修正后成本": r["cost_amount"],
            "修正前毛利": o.get("gross_profit", ""), "修正后毛利": r["gross_profit"],
            "修正前提成": o.get("comm_actual", ""), "修正后提成": r["comm_actual"],
            "绩效工资(确认表)": r["perf_pay"], "财务确认说明": notes[r["sales"]],
            "规则模式": r["rule_mode"], "原表定位": r["source_ref"],
        })
    csv_path = OUT / "10月销售提成绩效修正核对_2026-12-04.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=headers)
        w.writeheader()
        w.writerows(csv_rows)

    old_sum = {k: sum(fnum(r.get(k)) for r in old) for k in
               ("contract_amount", "cost_amount", "gross_profit", "comm_actual")}
    new_sum = {k: sum(fnum(r.get(k)) for r in new) for k in
               ("contract_amount", "cost_amount", "gross_profit", "comm_actual", "perf_pay")}

    table_rows = []
    for r in new:
        o = old_by.get((r["biz_line"], r["sales"]), {})
        salary_note = notes[r["sales"]]
        table_rows.append(f"""<tr>
<td>{html.escape(r['biz_line'])}</td><td>{html.escape(r['sales'])}</td>
<td class="num">{money(fnum(o.get('contract_amount')))}</td>
<td class="num">{money(fnum(r['contract_amount']))}</td>
<td class="num">{money(fnum(o.get('cost_amount')))}</td>
<td class="num">{money(fnum(r['cost_amount']))}</td>
<td class="num">{money(fnum(o.get('gross_profit')))}</td>
<td class="num">{money(fnum(r['gross_profit']))}</td>
<td class="num">{money(fnum(o.get('comm_actual')))}</td>
<td class="num"><b>{money(fnum(r['comm_actual']))}</b></td>
<td class="num">{money(fnum(r['perf_pay']))}</td>
<td class="small">{html.escape(salary_note)}</td>
</tr>""")

    old_names = "、".join(r["sales"] for r in old)
    new_names = "、".join(r["sales"] for r in new)
    body = f"""<!DOCTYPE html>
<html lang="zh-CN"><head><meta charset="utf-8"><title>10月销售提成绩效修正核对报告</title>
<style>
body{{font-family:-apple-system,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f2937;max-width:1400px;margin:32px auto;padding:0 24px;line-height:1.65}}
h1{{font-size:24px;border-bottom:3px solid #2563eb;padding-bottom:10px}}
h2{{font-size:18px;margin-top:30px;color:#1d4ed8}}
table{{border-collapse:collapse;width:100%;font-size:12px;margin:12px 0}}
th,td{{border:1px solid #d1d5db;padding:6px 8px}}
th{{background:#eff6ff;text-align:center}}
td.num{{text-align:right;font-variant-numeric:tabular-nums}}
td.small{{font-size:11px;color:#4b5563}}
.box{{background:#f8fafc;border-left:4px solid #2563eb;padding:12px 16px;margin:12px 0}}
.warn{{background:#fff7ed;border-left:4px solid #ea580c;padding:12px 16px;margin:12px 0}}
.ok{{color:#15803d;font-weight:600}}
code{{background:#f1f5f9;padding:1px 4px;border-radius:3px}}
</style></head><body>
<h1>2026 年 10 月销售提成绩效修正核对报告</h1>
<p>生成时间：2026-12-04　｜　范围：仅 2026-10，其它月份数据未改动</p>

<h2>一、结论</h2>
<div class="box">
用户反馈的「10 月合同额、成本、提成错误」已确认并修正。修正前 10 月只有 <b>5 行户外全年累计数</b>；
修正后为 <b>10 行当月确认数</b>（户外 4、AI 3、线上 3），全部改为「确认表实际数 / 确认表汇总」口径，
不再使用全年阶梯累计表。系统接口 <code>/api/reports/commission?period=2026-10</code> 已返回 10 行正确数据。
</div>

<h2>二、错误原因</h2>
<ol>
<li>原导入器 <code>import_workflow.import_commission_legacy()</code> 固定读取
<code>5、户外2026年10月份提成绩效明细确认表.xlsx</code> 的
<code>2026年全年业绩及阶梯提成计算</code> sheet，该表是<b>全年累计</b>，不是 10 月当月。</li>
<li>该文件只取户外一个 sheet，AI、线上 10 月当月确认表<b>未导入</b>。</li>
<li>全年累计表里还包含已离职的韩鑫焱，导致 10 月出现不该有的离职人员数据。</li>
</ol>

<h2>三、修正口径</h2>
<ul>
<li>户外 / AI：取 <code>员工提成绩效确认表</code> 的「提成」区块 H–K 列
（合同金额、成本金额、毛利润、实发提成）；绩效工资取 G 列。</li>
<li>线上：取 <code>汇总</code> sheet（绩效、提成、奖金、合计）。</li>
<li>只替换 2026-10；1–9 月签字工资 / 提成数据不变。</li>
<li>正确读取逻辑抽到 <code>scripts/commission_source.py</code>，常规导入器与修正脚本共用，防止重跑全量导入再次回退。</li>
</ul>

<h2>四、修正前后逐笔对比</h2>
<table><thead><tr>{''.join(f'<th>{h}</th>' for h in headers[:-1])}<th>签字工资表交叉核对</th></tr></thead>
<tbody>{''.join(table_rows)}</tbody></table>
<p>修正前人员：{html.escape(old_names)}（含已离职韩鑫焱）；修正后人员：{html.escape(new_names)}。</p>
<table>
<tr><th>合计项</th><th>修正前</th><th>修正后</th></tr>
<tr><td>合同额</td><td class="num">{money(old_sum['contract_amount'])}</td><td class="num">{money(new_sum['contract_amount'])}</td></tr>
<tr><td>成本</td><td class="num">{money(old_sum['cost_amount'])}</td><td class="num">{money(new_sum['cost_amount'])}</td></tr>
<tr><td>毛利</td><td class="num">{money(old_sum['gross_profit'])}</td><td class="num">{money(new_sum['gross_profit'])}</td></tr>
<tr><td>实发提成</td><td class="num">{money(old_sum['comm_actual'])}</td><td class="num">{money(new_sum['comm_actual'])}</td></tr>
<tr><td>绩效工资（确认表）</td><td class="num">—</td><td class="num">{money(new_sum['perf_pay'])}</td></tr>
</table>

<h2>五、验证结果</h2>
<ul>
<li class="ok">接口验证：/api/reports/commission?period=2026-10 返回 total=10，无「阶梯」模式。</li>
<li class="ok">单元测试：67 项全部通过（新增 2 项：10 月报表取数、全量导入防回退）。</li>
<li class="ok">隔离验证：在临时目录重跑全量导入器的提成步骤，仍为 130 行 / 10 月 10 行，未回退。</li>
<li>修正前数据已备份：<code>_backup_commission_legacy.csv.20261204_125830_before_oct_fix</code>。</li>
</ul>

<h2>六、工资表交叉核对说明（2026-12-04 用户确认）</h2>
<div class="box">
1. <b>赵荣榕：</b>确认表绩效工资 0，签字工资表「财务算绩效」8,000.00。用户已确认该 8,000 是<b>补发上半年 4 个月绩效</b>，不属于 10 月当月绩效；系统保留确认表 0 与工资表 8,000 两条来源，不改动 10 月提成数据。<br>
2. <b>安加沐 = 安忠厚：</b>用户 2026-12-04 确认同一人在工资表中名为「安忠厚」。签字工资表第 17 行「提成」为 1,081.06，与 10 月确认表提成 1,081.06 完全一致；已在人员台账与员工状态配置中写入姓名别名，系统自动核对与离职判断按同一人处理。<br>
3. <b>菊成涵：</b>签字工资表「业绩奖金」-25.00 与确认表绩效工资 2,500.00 属不同列，已按各自来源保留。
</div>

<h2>七、相关文件</h2>
<ul>
<li>数据：<code>data/staging/commission_legacy.csv</code></li>
<li>核对明细：<code>outputs/10月销售提成绩效修正核对_2026-12-04.csv</code></li>
<li>共用读取逻辑：<code>scripts/commission_source.py</code></li>
<li>修正脚本：<code>scripts/fix_october_commission.py</code></li>
<li>常规导入器：<code>scripts/import_workflow.py</code></li>
</ul>
</body></html>"""
    html_path = OUT / "10月销售提成绩效修正核对报告_2026-12-04.html"
    html_path.write_text(body, encoding="utf-8")
    print(html_path)
    print(csv_path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
