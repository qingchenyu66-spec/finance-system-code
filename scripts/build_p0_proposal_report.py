#!/usr/bin/env python3
"""输出 P0 改口径闭环说明 + 2026-10 并行对照差异清单（只读）。"""
import csv
import html
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from engine import report_proposal_engine as pe

OUT = ROOT / "outputs"


def num(v):
    try:
        return float(str(v or "").replace(",", ""))
    except ValueError:
        return 0.0


def main():
    d10 = pe.get("2026-10")
    diff_rows = []
    comm = d10["reports"]["commission"]
    cc, cr = comm["columns"], comm["rows"]
    ci = {c: i for i, c in enumerate(cc)}
    for r in cr:
        if r[ci["差额"]] != "":
            diff_rows.append(["提成试算", r[ci["业务线"]], r[ci["销售"]],
                              r[ci["系统试算提成"]], r[ci["签字确认提成"]], r[ci["差额"]],
                              r[ci["规则模式"]], r[ci["待补字段"]]])
    sal = d10["reports"]["salary"]
    sc, sr = sal["columns"], sal["rows"]
    si = {c: i for i, c in enumerate(sc)}
    for r in sr:
        if r[si["申报差额"]] != "" or r[si["实发差额"]] != "":
            diff_rows.append(["工资试算", "", r[si["姓名"]],
                              r[si["系统申报工资"]], r[si["工资表申报工资"]], r[si["申报差额"]],
                              "实发差额 " + str(r[si["实发差额"]]), r[si["待补/备注"]]])
    csv_path = OUT / "P0改口径_10月并行对照差异.csv"
    with csv_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["报表", "业务线", "销售/姓名", "系统试算", "签字确认", "差额", "规则/实发差额", "待补字段"])
        for r in sorted(diff_rows, key=lambda x: -abs(num(x[5]))):
            w.writerow(r)

    # 期间规模表
    periods = ["2026-10", "2026-11", "2026-12"]
    scale = []
    for p in periods:
        doc = pe.get(p)
        scale.append((p, *(len(doc["reports"][k]["rows"]) for k in pe.KINDS)))
    summary = {p: pe.get(p)["source_snapshot"]["crm"] for p in periods}

    def esc(x):
        return html.escape(str(x))

    body = "".join(
        f"<tr><td>{esc(p)}</td><td>{a}</td><td>{b}</td><td>{c}</td></tr>"
        for p, a, b, c in scale)
    warn_html = "".join(
        f"<li>{esc(w)}</li>" for w in d10["reports"]["salary"]["warnings"])
    diff_html = "".join(
        "<tr><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td><td>{}</td></tr>".format(
            *(esc(x) for x in r))
        for r in sorted(diff_rows, key=lambda x: -abs(num(x[5])))[:15])
    doc = f"""<!doctype html><html lang="zh-CN"><head><meta charset="utf-8">
<title>P0 改口径：系统生成 → 会计确认 → 最终结果</title>
<style>
body{{font-family:-apple-system,"PingFang SC",sans-serif;margin:32px auto;max-width:1100px;color:#1f2937;line-height:1.6}}
h1{{font-size:24px}} h2{{font-size:18px;margin-top:28px;border-left:4px solid #2563eb;padding-left:10px}}
table{{border-collapse:collapse;width:100%;font-size:13px;margin:12px 0}}
th,td{{border:1px solid #e5e7eb;padding:6px 8px;text-align:left}}
th{{background:#f3f4f6}}.note{{background:#eff6ff;border:1px solid #bfdbfe;padding:10px 14px;border-radius:6px}}
code{{background:#f3f4f6;padding:1px 4px;border-radius:3px}}
</style></head><body>
<h1>P0 改口径：系统生成 → 会计确认 → 最终结果</h1>
<div class="note">切换点 <b>2026-10-01 起</b>；此前期间仍以线下签字表为准。三张报表（项目经营 / 销售提成绩效 / 结合考勤的工资表）已由 CRM 六实体 + 钉钉考勤按定稿规则自动生成系统试算单，<b>经会计确认后才形成最终结果</b>。</div>
<h2>一、生成规模</h2>
<table><thead><tr><th>期间</th><th>项目经营（行）</th><th>提成试算（行）</th><th>工资试算（行）</th></tr></thead><tbody>{body}</tbody></table>
<p class="muted">CRM 快照来源（销售合同 / 媒体合同 / 媒体付款 / 费用 / 回款计划 / 回款记录合计行）：
10 月 {sum(summary['2026-10'].values())} · 11 月 {sum(summary['2026-11'].values())} · 12 月 {sum(summary['2026-12'].values())}。
项目主键为 CRM 项目 ID（623/647）优先，名称归一兜底，业务线与销售取自 <code>data/project_master.json</code>。</p>
<h2>二、状态机与权限</h2>
<ul>
<li><code>generated</code> 系统已生成 → 会计核对「待补字段」与并行差额 → <code>confirmed</code> 最终结果（记录确认人/时间/规则版本）</li>
<li>不通过 → <code>rejected</code>（写退回原因）→ 修正后重新生成；<b>已确认结果默认不被覆盖</b>，重新生成须显式操作并留历史</li>
<li>人工兜底：<code>config/report_proposal_overrides.json</code> 保存会计填的字段，重新生成自动复用</li>
<li>权限：仅会计 / 管理员拥有 <code>confirm_report_proposal</code>，可确认、退回、填写覆盖；所有动作写入审计日志</li>
</ul>
<h2>三、页面操作路径</h2>
<p>月度报表 → 选择 2026-10 / 2026-11 / 2026-12 → 顶部「口径与确认」面板：<br>
自动（已确认显示最终结果、未确认且线下无数据显示系统试算）/ 系统试算 / 最终结果 / 线下签字表四档切换；
会计可点「确认形成最终结果」「退回修正」「按最新数据重新生成」，并逐行填写人工兜底值。导出 CSV 跟随当前口径。</p>
<h2>四、2026-10 并行对照差异（前 15 条，完整见 CSV）</h2>
<table><thead><tr><th>报表</th><th>业务线</th><th>销售/姓名</th><th>系统试算</th><th>签字确认</th><th>差额</th><th>说明</th><th>待补</th></tr></thead><tbody>{diff_html}</tbody></table>
<p>完整差异清单：<code>outputs/P0改口径_10月并行对照差异.csv</code>（共 {len(diff_rows)} 条）。</p>
<h2>五、口径提示（2026-10 工资试算）</h2>
<ul>{warn_html}</ul>
</body></html>"""
    html_path = OUT / "P0改口径_系统生成到会计确认闭环.html"
    html_path.write_text(doc, encoding="utf-8")
    print("已生成：", csv_path.relative_to(ROOT), len(diff_rows), "条差异")
    print("已生成：", html_path.relative_to(ROOT))


if __name__ == "__main__":
    main()
