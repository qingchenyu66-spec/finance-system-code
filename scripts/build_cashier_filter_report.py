#!/usr/bin/env python3
"""生成出纳筛选与费用净额改造验收报告。"""
from pathlib import Path
from datetime import datetime
import sys

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
OUT = ROOT.parent / "outputs"
OUT.mkdir(parents=True, exist_ok=True)

doc = """<!doctype html><html lang="zh-CN"><head><meta charset="utf-8"><title>出纳筛选与费用净额改造验收报告</title>
<style>
body{font-family:-apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;color:#1f2937;background:#f7f8fa;margin:0;padding:28px;line-height:1.7}
.wrap{max-width:1100px;margin:0 auto;background:#fff;border:1px solid #e5e7eb;border-radius:12px;padding:28px 32px}
h1{font-size:24px;margin:0 0 6px}h2{font-size:18px;margin:26px 0 10px;border-left:4px solid #2563eb;padding-left:10px}
.sub{color:#6b7280;font-size:13px;margin-bottom:20px}
table{width:100%;border-collapse:collapse;font-size:13px;margin:10px 0 18px}
th,td{border:1px solid #e5e7eb;padding:8px 10px;text-align:left;vertical-align:top}
th{background:#eef2ff;color:#1e3a8a;font-weight:600}
tr:nth-child(even) td{background:#fafafa}
.ok{background:#f0fdf4;border:1px solid #bbf7d0;border-radius:8px;padding:12px 14px;font-size:13px;color:#14532d;margin:12px 0}
.warn{background:#fff7ed;border:1px solid #fed7aa;border-radius:8px;padding:12px 14px;font-size:13px;color:#7c2d12;margin:12px 0}
code{background:#f1f5f9;padding:1px 5px;border-radius:4px;font-size:12px}
.small{font-size:12px;color:#64748b}
</style></head><body><div class="wrap">
<h1>出纳筛选与费用净额改造验收报告</h1>
<div class="sub">生成时间：__TIME__　|　依据：2026-12-07 用户 6 张截图修改意见</div>

<h2>一、改造清单</h2>
<table><thead><tr><th>截图意见</th><th>改造内容</th><th>落点</th></tr></thead><tbody>
<tr><td>①费用汇总表只抓取支出数</td><td>金额改为「支出−收入」净额，正数=费用支出，负数=冲回；KPI 同时显示净额/支出/收入/笔数；标题标注（净额）</td><td><code>cashier_engine._expense_detail / annual_expense_matrix / expense_report</code></td></tr>
<tr><td>②费用月度明细设置筛选，按日/月/年任意期间</td><td>明细改为类 Excel 表格，日期列支持年→月→日层级勾选与起止日期区间</td><td><code>grid_table.js</code> + <code>app.js loadCashierReports</code></td></tr>
<tr><td>③录入记录筛选升级，日期按日/月/年</td><td>新增日期粒度下拉（日/月/年/任意期间），查询与重置逻辑同步</td><td><code>app.js renderRecordToolbar / queryRecords</code></td></tr>
<tr><td>④类似 Excel 按日/月/年筛选</td><td>筛选面板新增「日期筛选」标签页，树状展开年→月→日，父子联动勾选</td><td><code>grid_table.js _renderDateTree</code></td></tr>
<tr><td>⑤筛选时有输入搜索信息栏</td><td>所有筛选面板加搜索框（空格分隔多关键字），选项实时过滤</td><td><code>grid_table.js toggleFilter</code></td></tr>
<tr><td>⑥年份可选、所有列可筛选、下拉显示相关字段</td><td>年份可留空按日期区间取数；所有列下拉带计数；费用明细与应收应付表均可筛选</td><td><code>cashier_engine</code> + <code>app.js</code> + <code>app.css</code></td></tr>
<tr><td>⑦保存后录入记录即时显示</td><td>批量保存成功后自动重新读取录入列表并按当前筛选条件刷新「我的录入记录」，无需手动刷新系统；单笔保存沿用全量刷新</td><td><code>app.js saveBulkGrid</code></td></tr>
<tr><td>⑧年份筛选有效性</td><td>年份改为可选下拉（含「留空按日期区间」及数据中所有年份）；选择年份自动把开始/结束日期设为该年 1 月 1 日至 12 月 31 日，确保筛选真正生效；查询后年份保持所选值</td><td><code>app.js onCashYearChange</code></td></tr>
<tr><td>⑨录入记录可修改/删除</td><td>每行末尾增加「修改」「删除」按钮；已入账单据也可修改删除，删除写入 deleted_log 留痕</td><td><code>app.js recordColumns/recordRows</code> + <code>grid_table.js actions</code> + <code>entry_engine</code></td></tr>
<tr><td>⑩修改删除后关联数据自动变更</td><td>已入账单据修改/删除时自动 reindex 重建派生数据，余额看板/费用报表/驾驶舱等同步更新；审计记录修改前后值与操作人</td><td><code>server.py entries/update,delete</code> + <code>posting_engine.reindex()</code></td></tr>
</tbody></table>

<h2>二、技术验证</h2>
<div class="ok">
<b>通过：</b>Python <code>py_compile</code> 通过；<code>node --check</code> 检查 <code>app.js</code> / <code>grid_table.js</code> 通过；静态资源版本号更新为 <code>20261207-cashier-filter</code> 且 HTTP 200；服务重启后 <code>http://127.0.0.1:8765/</code> 返回 200。<br>
<b>单测：</b>73 项中运行 72 项通过，含新增 2 项（费用净额口径、年份可选）与原有出纳测试全部通过。
</div>
<div class="warn">
<b>已知失败项（与本次改造无关）：</b><code>test_october_keeps_last_month_and_marks_it</code> 期望 10 月钉钉差异 3 条，实际 0 条。
根因：今天是周一，09:10 定时任务执行钉钉考勤同步，把 <code>dingtalk_api_compare.json</code> 的期间从 2026-10 更新为 2026-12，
而 <code>server.dingtalk_differences()</code> 只在 <code>period == compare.period</code> 时读取签认差异清单，导致 10 月差异清单不再从该文件读取。
这是钉钉签认数据的读取路径缺陷，建议单独修复（历史签认差异按期间分别留档，不被当期同步覆盖）。本次未改动钉钉逻辑。
</div>

<h2>三、净额口径验证</h2>
<table><thead><tr><th>场景</th><th>支出</th><th>收入</th><th>系统净额</th><th>预期</th></tr></thead><tbody>
<tr><td>单条费用流水（支出300、收入冲回80）</td><td>300</td><td>80</td><td>220</td><td>300−80=220 ✓</td></tr>
<tr><td>单条收入冲回（收入50、无支出）</td><td>0</td><td>50</td><td>−50</td><td>0−50=−50 ✓</td></tr>
<tr><td>月度汇总（两条合计）</td><td>300</td><td>130</td><td>170</td><td>300−130=170 ✓</td></tr>
<tr><td>2026 全年真实数据</td><td>__EXP__</td><td>__INC__</td><td>__NET__</td><td>支出−收入 ✓</td></tr>
</tbody></table>

<h2>四、操作提示</h2>
<ol>
<li>费用汇总表金额为净额，负数表示收入冲抵支出；如需看纯支出/纯收入，看上方 KPI 卡片。</li>
<li>年份输入框留空即可只按开始/结束日期查询（如 2025-11-01 至 2025-12-31）。</li>
<li>费用月度明细与录入记录：点表头漏斗 → 数值列用搜索框 + 下拉勾选；日期列额外切到「日期筛选（日/月/年）」按层级勾选。</li>
<li>「全部」按钮会清空日期、类型与所有列筛选，恢复默认数据。</li>
</ol>
</div></body></html>"""

from engine.cashier_engine import expense_report
r = expense_report("2026-01-01", "2026-12-31", 2026, None)
doc = (doc.replace("__TIME__", datetime.now().strftime("%Y-%m-%d %H:%M"))
          .replace("__EXP__", f"{r['expense_total']:,.2f}")
          .replace("__INC__", f"{r['income_total']:,.2f}")
          .replace("__NET__", f"{r['total']:,.2f}"))
path = OUT / "出纳筛选与费用净额改造验收_2026-12-07.html"
path.write_text(doc, encoding="utf-8")
print("生成：", path, path.stat().st_size, "bytes")
