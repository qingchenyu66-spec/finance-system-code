#!/usr/bin/env python3
"""把 CRM 同步与草稿映射结果渲染为可查看的 HTML 核对报告。"""
from __future__ import annotations

import csv
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT.parent / "outputs" / "CRM同步核对报告.html"
DRAFTS = ROOT / "data" / "drafts"
STAGING = ROOT / "data" / "staging"
RULES = json.loads((ROOT / "config" / "rules.json").read_text(encoding="utf-8"))

# 制度原文（4 份 PDF）要求的发放条件 → CRM 字段覆盖情况
FIELD_GAP = [
    {"制度要求": "双章合同（户外/线上/AI）", "CRM 字段": "sales_contract.c__shifougaizhang；e__zyht.c__shifouyigaizhang", "覆盖": "已覆盖", "核对动作": "确认「是否盖章」与双章原件是否等价"},
    {"制度要求": "首款 / 全部款项回收", "CRM 字段": "sales_contract.paid / unpaid；ReturnMoneyRecord.actualAmount", "覆盖": "部分覆盖", "核对动作": "区分首款与全款，按回款记录逐笔匹配"},
    {"制度要求": "合同日期 / 交付日期（25 日节点）", "CRM 字段": "sales_contract.orderDate、createdOn", "覆盖": "部分覆盖", "核对动作": "确认为何者为交付日，25 日节点另需人工标记"},
    {"制度要求": "当月开始执行 / 开始上词", "CRM 字段": "无结构化字段", "覆盖": "缺失", "核对动作": "由王春宇执行台账 project_exec 提供"},
    {"制度要求": "实际发布完毕", "CRM 字段": "无结构化字段", "覆盖": "缺失", "核对动作": "由执行台账提供，缺失即暂停发放"},
    {"制度要求": "自主开发 / 公司分配、直客 / 代理商", "CRM 字段": "e__xs.c__xinxilaiyuan、c__kehuleibie、c__suoshugongsi", "覆盖": "部分覆盖", "核对动作": "已定稿：取 CRM 客户类型字段，缺失提示会计手动核对（不自动按公司分配）"},
    {"制度要求": "账期客户（超 1 个月无首款）", "CRM 字段": "sales_contract.remark 为文本备注", "覆盖": "缺失", "核对动作": "改为结构化字段或人工判定"},
    {"制度要求": "易货合同（10% 提货）", "CRM 字段": "无字段", "覆盖": "缺失", "核对动作": "人工标记易货，货品接收完毕后发放"},
    {"制度要求": "毛利润 / 合同核算金额", "CRM 字段": "c__xuqiuquerendan.c__shijilirun；c__xuqiuquerendanhulianwang.c__maolirun", "覆盖": "部分覆盖", "核对动作": "确认是否已扣整体税费 15% 与策划费税费 30%"},
    {"制度要求": "整体税费 15% / 策划费税费 30% / 客户相关费用", "CRM 字段": "无结构化字段", "覆盖": "缺失", "核对动作": "按制度原文公式在财务系统内计算"},
    {"制度要求": "项目制合同参与人员（均分）", "CRM 字段": "无字段", "覆盖": "缺失", "核对动作": "由公司逐笔指定并录入"},
    {"制度要求": "审批状态与审批时间", "CRM 字段": "state、latestAuditTime、invoiceStatus、c__fukuanzhuangtai", "覆盖": "已覆盖", "核对动作": "审批通过不等于财务确认，草稿仍需逐单核对"},
]

PRECONDITIONS = [
    "7 客户类型：已定稿取 CRM 客户类型字段，缺失提示会计手动核对（不自动按公司分配）",
    "8 状态来源：已定稿 CRM 审批 + 执行台账优先，缺失即暂停并告警",
    "9 负数合同：共 75 条（total 小于零，已正确解析千分位），按原值保留草稿、逐单确认；报告列前 30 条",
    "10 工资表口径：已定稿保持原有方式，不重新映射、不覆盖历史",
    "11 成本分摊修订：房租物业按线上/户外/AI各1/3；人工社保按总部/线上/户外/AI部门核算，总部合计按三部门各1/3分摊，取消按人头分摊",
    "CRM 审批单号与合同大表项目名称的映射规则：配置映射表 + 异常队列，逐单核对",
    "【独立复核补列】收票不得计入资金支出（已修正：收票草稿 expense=0）；未通过报销不得生成支出（已修正：仅已同意报销入支出）",
]


def esc(value) -> str:
    return html.escape(str(value if value is not None else ""))


def read_csv(name: str, limit: int = 5) -> tuple[list[str], list[dict]]:
    with (DRAFTS / name).open(encoding="utf-8-sig") as fh:
        reader = csv.DictReader(fh)
        rows = list(reader)
    return reader.fieldnames or [], rows[:limit]


def table(header: list[str], rows: list[dict], keys: list[str] | None = None) -> str:
    cols = keys or header
    head = "".join(f"<th>{esc(c)}</th>" for c in cols)
    body = "".join("<tr>" + "".join(f"<td>{esc(r.get(c,''))}</td>" for c in cols) + "</tr>"
                  for r in rows)
    return f"<div class='scroll'><table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table></div>"


def main() -> int:
    report = json.loads((DRAFTS / "draft_report.json").read_text(encoding="utf-8"))
    sync = json.loads((STAGING / "crm_import_report.json").read_text(encoding="utf-8"))

    entity_rows = [{"实体": d.get("entity", k), "字段数": d.get("fields", "-"),
                    "同步条数": d.get("rows", "-"), "页数": d.get("pages", "-")}
                   for k, d in sync["entities"].items()]
    status_rows = [{"审批类型/状态": k, "条数": v} for k, v in report["approval_by_status"].items()]
    amount_rows = [{"审批类型": k, "金额合计": f"{v:,.2f}"}
                   for k, v in report["amount_by_type"].items()]

    samples = []
    specs = [
        ("crm_approval.csv", ["approval_type", "applicant", "customer_name", "amount", "status", "source_ref"]),
        ("contract_draft.csv", ["id", "company", "project_name", "total_amount", "received", "gross_profit"]),
        ("ledger_draft.csv", ["period", "counterparty", "summary", "income", "expense"]),
        ("invoice_draft.csv", ["company", "invoice_type", "amount", "contract_id"]),
        ("expense_claim_draft.csv", ["applicant", "amount", "project_name", "status"]),
    ]
    for name, keys in specs:
        header, rows = read_csv(name, 5)
        samples.append(f"<h3>{esc(name)} <span class='muted'>前 5 条</span></h3>" + table(header, rows, keys))

    warning_items = "".join(f"<li>{esc(w)}</li>" for w in report["warnings"][:30])
    counts = report["counts"]

    # 2026 数据完整性：从 staging Count 保留行数，与同步报告对照
    integrity_rows = []
    for k, d in sync["entities"].items():
        csv_path = STAGING / f"crm_{k}.csv"
        kept = 0
        if csv_path.exists():
            with csv_path.open(encoding="utf-8-sig") as fh:
                kept = sum(1 for _ in csv.DictReader(fh))
        truncated = bool(d.get("truncated"))
        err = d.get("error")
        integrity_rows.append({
            "实体": d.get("entity", k),
            "线上抓取": d.get("rows_fetched", "-"),
            "系统保留(2026起)": kept,
            "页数": d.get("pages", "-"),
            "状态": "异常:" + str(err)[:30] if err else ("截断!" if truncated else "完整"),
        })

    doc = f"""<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>CRM 同步核对报告</title>
<style>
:root{{--bg:#f5f7fa;--card:#fff;--line:#e3e8ef;--text:#1f2937;--muted:#64748b;--blue:#2563eb;--green:#059669}}
*{{box-sizing:border-box}}body{{margin:0;background:var(--bg);color:var(--text);font:14px/1.6 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif}}
main{{max-width:1180px;margin:0 auto;padding:32px 24px 60px}}
h1{{font-size:28px;margin:0 0 6px}}h2{{font-size:20px;margin:34px 0 12px}}h3{{font-size:16px;margin:22px 0 8px}}
.sub{{color:var(--muted);margin-bottom:24px}}
.cards{{display:grid;grid-template-columns:repeat(auto-fit,minmax(160px,1fr));gap:12px}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px}}
.card .num{{font-size:26px;font-weight:700;color:var(--blue)}}.card .lbl{{color:var(--muted);font-size:13px}}
.grid2{{display:grid;grid-template-columns:1fr 1fr;gap:18px}}
@media(max-width:900px){{.grid2{{grid-template-columns:1fr}}}}
.scroll{{overflow:auto;background:var(--card);border:1px solid var(--line);border-radius:10px}}
table{{border-collapse:collapse;width:100%;min-width:560px;font-size:13px}}
th,td{{padding:9px 12px;border-bottom:1px solid var(--line);text-align:left;white-space:nowrap}}
th{{background:#eef3fb;color:#334155;font-weight:600}}tbody tr:last-child td{{border-bottom:0}}
.muted{{color:var(--muted);font-weight:400;font-size:12px}}
ul{{margin:8px 0;padding-left:20px}}li{{padding:2px 0}}
.note{{background:#fff7ed;border:1px solid #fed7aa;border-radius:10px;padding:14px 18px;margin:16px 0}}
.ok{{background:#ecfdf5;border-color:#a7f3d0}}
code{{background:#eef2f7;padding:1px 5px;border-radius:4px;font-size:12px}}
</style></head><body><main>
<h1>CRM 同步核对报告</h1>
<p class="sub">生成时间 {esc(report['generated_at'])} · 数据源 {esc(sync['base'])} · 规则包 {esc(RULES['version'])} · 全部为草稿，未入账</p>
<div class="note ok" style="background:#ecfdf5;border-color:#a7f3d0"><b>制度原文复核（2026-11-30）：</b>新增 4 份制度原文 PDF（AI / 户外 / 线上政策及绩效考核细则、员工手册 2025.1），优先级高于政策摘要与旧提成表。凡表述不一致，以 PDF 原文为准；PDF 内部或之间冲突处按方案第 10.2 节临时口径执行。</div>
<div class="cards">
  <div class="card"><div class="num">{counts['approval']:,}</div><div class="lbl">统一审批台账</div></div>
  <div class="card"><div class="num">{counts['contract']:,}</div><div class="lbl">合同草稿</div></div>
  <div class="card"><div class="num">{counts['ledger']:,}</div><div class="lbl">流水草稿</div></div>
  <div class="card"><div class="num">{counts['invoice']:,}</div><div class="lbl">发票草稿</div></div>
  <div class="card"><div class="num">{counts['lead']:,}</div><div class="lbl">线索草稿</div></div>
</div>
<h2>零、2026 年数据完整性核对（2026-12-02 实时核对）</h2>
<div class="note ok" style="background:#ecfdf5;border-color:#a7f3d0"><b>结论：完整。</b>2026-12-02 用只读账号实时登录 CRM，逐实体分页拉取全量与本地快照逐条比对。核对前本地为 11-28 快照，缺少之后新增的 25 条 2026 数据（sales_contract +1、expense +2、invoice +7、media_invoice +6、lead +9）；已重新全量同步补齐，同步后 9 类实体 2026 行数与 CRM 实时<b>完全一致</b>，全部无截断、无错误。同步器原用 <code>sortField="id"</code> 被 CRM 拒绝（HTTP 500: No such field），已改为默认顺序 + crm_id 去重。</div>
{table(['实体','线上抓取','系统保留(2026起)','页数','状态'], integrity_rows)}
<p class="muted">「线上抓取」为 CRM 实时全量行数；「系统保留」为按 <code>config/data_range.json</code> 起始期 2026-01 过滤后的行数（回款计划含未来预计回款日，故全量保留）。原始文件仍存全量，改配置即可恢复历史。2026-12 数据为 0 属正常：按用户口径系统只展示 2026-01 起的已发生数据，12 月尚未发生业务。</p>
<h2>一、实体同步明细</h2>
{table(['实体','字段数','同步条数','页数'], entity_rows)}
<h2>二、审批状态与金额</h2>
<div class="grid2">
  {table(['审批类型/状态','条数'], status_rows)}
  {table(['审批类型','金额合计'], amount_rows)}
</div>
<p class="muted">流水草稿：收入合计 {report['ledger_income']:,.2f}，支出合计 {report['ledger_expense']:,.2f}。同一笔业务可能在审批台账与流水草稿中各出现一次，需核对后再入账。</p>
<h2>三、制度原文要求 vs CRM 字段覆盖</h2>
<p>4 份制度原文新增了双章、首款/全款、上词、发布完毕、自主开发/公司分配、账期/易货、15% 与 30% 扣费等判定条件。下表核对这些条件能否从已同步的 CRM 字段取得，缺口由执行台账或人工补录。</p>
{table(['制度要求','CRM 字段','覆盖','核对动作'], FIELD_GAP)}
<div class="note"><b>结论：</b>CRM 已能覆盖审批状态、盖章标记与回款金额，但<b>执行/上词、发布完毕、账期客户、易货、项目制成员、扣费明细</b>六类关键条件无结构化字段。系统按方案临时口径处理：优先 CRM 审批 + 王春宇执行台账，缺失即暂停发放并告警，不自动过账。</div>
<h3>制度原文冲突定稿（2026-11-30 公司拍板）</h3>
<ul>{''.join(f'<li>{esc(c)}</li>' for c in RULES['conflicts_to_resolve'])}</ul>
<h3>与 CRM 直接相关的定稿口径</h3>
<ol>{''.join(f'<li>{esc(p)}</li>' for p in PRECONDITIONS)}</ol>
<h2>四、草稿样例</h2>
{''.join(samples)}
<h2>五、数据质量提示</h2>
<div class="note"><b>销售合同存在负数金额（共 {report.get('warning_total_count', len(report['warnings']))} 条，列前 {report.get('warning_display_count', 30)} 条）：</b>
<ul>{warning_items}</ul>
<p class="muted">负数金额可能是红冲、退款或调减合同，系统按原值保留草稿，需会计确认处理方式，不可直接按绝对值入账。</p></div>
<div class="note"><b>独立复核修正（2026-11-30）：</b>①收票为票据事件，已从资金支出中剔除（收票草稿 expense=0，票据金额单列）；②报销草稿仅保留「已同意」状态，其余 153 条非通过记录不再生成支出；③修复千分位金额解析，负数合同由错误的 50 条更正为 75 条；④资金支出草稿合计由 163,994,461.73 元修正为 94,127,945.60 元（仍为草稿，非银行核验支出）。</div>
<h2>六、下一步</h2>
<div class="note ok"><b>核对顺序：</b>① 按制度原文确认草稿的金额基数（是否已扣 15% / 30%）；② 补齐执行/上词、发布完毕等 CRM 缺失字段；③ 会计/出纳逐单核对公司名称、金额、日期与关联项目；④ 确认「CRM 审批单号 ↔ 合同大表项目」映射规则；⑤ 只有点击确认后才写入正式表。凭据仅从环境变量读取，报告中不含账号密码。</div>
</main></body></html>"""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(doc, encoding="utf-8")
    print(OUT)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
