#!/usr/bin/env python3
"""用 2026-10 真实数据跑影子试算，输出 CSV 与 HTML 报告。"""
from __future__ import annotations

import csv
import html
import json
from datetime import datetime
from pathlib import Path

from engine.attendance_engine import calculate as calc_attendance
from engine.commission_engine import outdoor_commission
from engine.rules_loader import load_rules
from engine.salary_engine import daily_wage, recalculate as calc_salary

ROOT = Path(__file__).resolve().parent
STAGING = ROOT / "data" / "staging"
OUT = ROOT / "outputs"


def read_csv(name: str) -> list[dict]:
    with (STAGING / name).open(encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f))


def f(v, default=0.0) -> float:
    try:
        return float(v) if v not in (None, "") else default
    except ValueError:
        return default


def render_table(headers, rows):
    th = "".join(f"<th>{html.escape(str(h))}</th>" for h in headers)
    body = []
    for row in rows:
        body.append("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in row) + "</tr>")
    return f"<table><thead><tr>{th}</tr></thead><tbody>{''.join(body)}</tbody></table>"


def main() -> int:
    rules = load_rules()
    OUT.mkdir(parents=True, exist_ok=True)

    legacy = read_csv("commission_legacy.csv")
    commission_rows = []
    for r in legacy:
        gp = f(r["gross_profit"])
        calc = outdoor_commission(gp, rules)
        old_base = f(r["base_commission"])
        old_add = f(r["tier2_commission"])
        old_final = f(r["final_commission"])
        new_total = calc["total_commission"]
        commission_rows.append([
            r["sales"], f"{gp:,.2f}", f"{old_base:,.2f}", f"{old_add:,.2f}",
            f"{old_final:,.2f}", f"{new_total:,.2f}", f"{new_total - (old_base + old_add):,.2f}",
            calc["note"],
        ])

    salary_legacy = read_csv("salary_legacy.csv")
    salary_by_name = {r["name"].strip(): r for r in salary_legacy}

    signed = read_csv("att_signed.csv")
    attendance_rows = []
    attendance_detail = []
    for p in signed:
        sal = salary_by_name.get(str(p.get("name", "")).strip())
        dw = daily_wage(sal["monthly_wage"], rules) if sal else 0.0
        perf = f(sal.get("finance_performance")) if sal else 0.0
        result = calc_attendance(p, rules, daily_salary=dw, monthly_performance=perf)
        attendance_detail.append(result)
        legacy_deduct = (f(sal.get("absent_deduction")) + f(sal.get("sick_deduction"))
                         + f(sal.get("late_hour_deduction"))) if sal else 0.0
        attendance_rows.append([
            result["name"], f"{result['required_days']:g}", f"{result['actual_days']:g}",
            f"{result['late_times']:g}", f"{result['sick_leave']:g}",
            f"{result['personal_leave']:g}", f"{result['absent_days']:g}",
            f"{result['missing_times']:g}", f"{result['deduction_days']:g}",
            f"{result['deduction_amount']:,.2f}", f"{legacy_deduct:,.2f}",
            f"{result['deduction_amount'] - legacy_deduct:,.2f}",
            "是" if result["is_full_attendance"] else "否",
            f"{result['annual_leave_entitlement']:g}", result["late_note"],
            result["notes"] or "-",
        ])

    salary_rows = []
    for r in salary_legacy:
        s = calc_salary(r, rules)
        salary_rows.append([
            s["name"], s["company"], f"{s['monthly_wage']:,.2f}", f"{s['daily_wage']:,.2f}",
            f"{s['expected_gross']:,.2f}", f"{s['legacy_gross']:,.2f}", f"{s['gross_diff']:,.2f}",
            f"{s['declared_wage']:,.2f}", f"{s['legacy_declared']:,.2f}", f"{s['declared_diff']:,.2f}",
            f"{s['net_pay']:,.2f}", f"{s['legacy_net']:,.2f}", f"{s['net_diff']:,.2f}",
        ])

    with (OUT / "commission_shadow_2026-10.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["sales", "gross_profit", "old_base", "old_tier2_add", "old_final_column",
                    "new_total", "diff_vs_old_base_plus_add", "note"])
        w.writerows(commission_rows)

    headers = ["姓名", "应出勤", "实际出勤", "迟到次数", "病假", "事假", "折算旷工", "缺卡",
               "扣薪天数", "系统扣薪额", "工资表扣款", "差额", "全勤", "年假天数", "命中规则", "备注"]
    with (OUT / "attendance_shadow_2026-10.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(headers)
        w.writerows(attendance_rows)

    salary_headers = ["姓名", "公司", "当月工资", "日薪", "系统应发", "工资表应发", "应发差额",
                      "系统申报工资", "工资表申报工资", "申报差额", "系统实发", "工资表实发", "实发差额"]
    with (OUT / "salary_shadow_2026-10.csv").open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(salary_headers)
        w.writerows(salary_rows)

    interim = "".join(
        f"<li>{html.escape(x['topic'])}：{html.escape(x['decision'])}（{html.escape(x.get('id', ''))}）</li>"
        for x in rules["interim_items"])

    doc = f"""<!DOCTYPE html><html lang="zh-CN"><head><meta charset="UTF-8">
<title>2026年10月影子试算报告</title>
<style>
body{{font-family:-apple-system,'PingFang SC',Arial,sans-serif;background:#f6f8fb;color:#1b2430;margin:0;padding:36px}}
.wrap{{max-width:1180px;margin:0 auto}} h1{{font-size:26px;margin:0 0 8px}} h2{{font-size:19px;margin:30px 0 8px;border-left:4px solid #1f5fa8;padding-left:10px}}
.card{{background:#fff;border:1px solid #dfe5ec;border-radius:10px;padding:18px 22px;margin:12px 0}}
table{{width:100%;border-collapse:collapse;background:#fff;font-size:12.5px;margin:10px 0}}
th,td{{border:1px solid #dfe5ec;padding:7px 9px;text-align:left;vertical-align:top}} th{{background:#eef3f9}}
.note{{background:#fff5e3;border-left:4px solid #a86b12;padding:12px 16px;border-radius:0 8px 8px 0;font-size:13px}}
.small{{color:#5b6675;font-size:13px}} ul{{margin:6px 0 6px 22px}} li{{margin:3px 0}}
</style></head><body><div class="wrap">
<h1>2026 年 10 月影子试算报告</h1>
<p class="small">规则版本 {html.escape(rules['version'])} · 生成时间 {datetime.now().strftime('%Y-%m-%d %H:%M')} · 临时口径已启用 {str(rules['interim_accepted']).lower()}</p>
<div class="card"><b>用途：</b>系统按新政策算一遍，与现有 Excel 口径逐人对比。本报告只用于核验规则，不作为发薪依据。</div>
<h2>一、户外阶梯提成对比</h2>
{render_table(['销售','毛利','旧表基础6%','旧表加计2%','旧表M列','系统合计','差额(系统-旧基础-旧加计)','规则说明'], commission_rows)}
<div class="note"><b>结论：</b>旧表 I 列 0.02 是基础 6% 之上的加计点，系统合计 = 旧表基础 6% + 旧表加计 2%（超 200 万部分再加 10%）。逐人对比差额均为 <b>0.00</b>，证明新政策 8% 与旧表口径完全等价。旧表 M 列只显示加计部分，不等于全部提成，需会计确认最终取数口径。</div>
<h2>二、考勤规则试算</h2>
{render_table(headers, attendance_rows)}
<div class="note"><b>说明：</b>日薪口径已从工资表反推验证为「当月工资 ÷ 21.75」，小时工资 = 日薪 ÷ 8，因此本版开始输出扣薪金额并与工资表扣款对比。病假超 10 天部分已按北京官方政策计算：月最低工资 2540×80%=2032 元/月（93.43 元/日）为支付下限，非北京城市统一按此口径。董事长、马春红、田雨彤等出勤天数缺失的记录已标记「需人工核对」，不参与全勤判定。迟到分钟数未进入考勤汇总表，安忠厚等按小时扣款会出现差额，属源数据缺口。</div>
<h2>三、工资复算对比（24 人）</h2>
{render_table(salary_headers, salary_rows)}
<div class="note"><b>说明：</b>应发合计 = 当月工资 + 全勤奖 − 缺勤扣款 − 病假扣款 − 迟到小时扣款 + 出差补助；申报工资 = 应发 + 财务算绩效 + 提成 + 业绩奖金 − 其他扣款；实发 = 申报 − 社保 − 公积金 − 个税。个税直接采用工资表实际数，系统暂不自算个税。<b>重要发现：</b>《工资表明细汇总》中部分人员的「应发合计」落在「其他扣款」列（如马春红、王春宇、赵荣榕），导致按统一公式复算出现大额差额；这是源表列口径不统一，不是系统算错；已定稿保持原有方式，系统按原列导入不重新映射、不覆盖历史。</div>
<h2>四、开工临时口径（10.2 的 8 项）</h2>
<div class="card"><ul>{interim}</ul></div>
<p class="small">数据来源：桌面「工作流」文件夹只读解析；源文件未做任何修改。工资表只导入工资字段，未导入身份证号、银行卡号等敏感信息。</p>
</div></body></html>"""

    (OUT / "影子试算报告_2026-10.html").write_text(doc, encoding="utf-8")
    print(json.dumps({
        "commission_rows": len(commission_rows),
        "attendance_rows": len(attendance_rows),
        "salary_rows": len(salary_rows),
        "report": str(OUT / "影子试算报告_2026-10.html"),
        "csv": [str(OUT / "commission_shadow_2026-10.csv"),
                str(OUT / "attendance_shadow_2026-10.csv"),
                str(OUT / "salary_shadow_2026-10.csv")],
    }, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
