#!/usr/bin/env python3
"""P0 改口径：由 CRM + 钉钉自动生成「项目经营 / 提成试算 / 工资试算」系统试算单，
经会计确认后形成最终结果。

口径边界
--------
* 切换点：2026-10-01 起。此前期间仍以线下签字表为准，不生成试算单。
* 数据源：CRM 六实体（销售合同 / 媒体合同 / 媒体付款 / 费用 / 回款计划 / 回款记录）
  + 钉钉按月考勤 + 人员在职台账 + config/rules.json 定稿规则。
* 金额桶各自独立，绝不跨桶相加：成本 = 媒体付款实付 + 报销费用；
  媒体合同额、回款计划、实收单独列示，不混入成本。
* 状态机：generated（系统已生成待确认）→ confirmed（会计确认，即最终结果）
  / rejected（会计退回，需修正后重新生成）；重新生成会保留历史，不覆盖已确认结果。
* 人工兜底：会计可在确认前填写系统给不了的字段（业务线、销售、客户类型、
  社保/公积金/个税、特殊口径等），覆盖值写入 config/report_proposal_overrides.json，
  重新生成时自动复用。

产出
----
  data/report_proposals/<YYYY-MM>.json
  config/report_proposal_overrides.json（首次写覆盖时生成）

用法
----
  python3 engine/report_proposal_engine.py --generate 2026-10
  python3 engine/report_proposal_engine.py --status
"""
from __future__ import annotations

import csv
import json
import re
import sys
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from engine import project_master as pm
from engine.attendance_engine import calculate as calc_attendance
from engine.attendance_override import apply as apply_attendance_override
from engine.commission_engine import ai_commission, outdoor_commission, online_commission
from engine.employee_filter import active_rows, canonical_name, employee_status
from engine.rules_loader import load_rules
from engine.salary_engine import daily_wage, expected_gross, net_pay, declared_wage

STAGING = ROOT / "data" / "staging"
PROPOSAL_DIR = ROOT / "data" / "report_proposals"
OVERRIDE_FILE = ROOT / "config" / "report_proposal_overrides.json"
MASTER_FILE = ROOT / "data" / "project_master.json"
RULES = load_rules()

CUTOVER = "2026-10"
KINDS = ("project", "commission", "salary")
KIND_TITLES = {"project": "项目经营", "commission": "销售提成绩效", "salary": "结合考勤的工资表"}

# 各实体的期间归属字段（与用户确认的「按发生月」口径一致）
DATE_FIELDS = {
    "销售合同": "orderDate",
    "媒体合同": "c__qianyueriqi",
    "媒体付款": "c__shijifukuanriqi",
    "费用": "createdOn",
    "回款计划": "predictReceivedDate",
    "回款记录": "receivedDate",
}
AMOUNT_FIELDS = {
    "销售合同": ("total",),
    "媒体合同": ("c__hetongzonge",),
    "媒体付款": ("c__benciyingfujine", "c__shijifukuanjine"),
    "费用": ("c__baoxiaojine",),
    "回款计划": ("predictReceivedMoney",),
    "回款记录": ("actualAmount",),
}


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def num(v) -> float:
    s = str(v or "").strip().replace(",", "").replace("¥", "").replace("￥", "")
    try:
        return float(s)
    except ValueError:
        return 0.0


def money(v) -> float:
    return round(float(v) + 1e-9, 2)


def period_of(row: dict, label: str) -> str:
    return str(row.get(DATE_FIELDS.get(label, "")) or "")[:7]


def read_csv(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def _read_crm_file(key: str, suffix: str) -> list[dict]:
    p = STAGING / f"crm_{key}{suffix}.json"
    if p.exists():
        try:
            rows = json.loads(p.read_text(encoding="utf-8"))
            if isinstance(rows, list):
                return rows
        except (OSError, ValueError):
            pass
    p = STAGING / f"crm_{key}{suffix}.csv"
    return read_csv(p)


def crm_snapshot() -> dict[str, list[dict]]:
    """全量历史（.full）+ 最新增量（正式文件）按 crm_id 合并去重，最新覆盖旧版。"""
    out: dict[str, list[dict]] = {}
    for label, (key, *_rest) in pm.SOURCES.items():
        merged: dict[str, dict] = {}
        for suffix in (".full", ""):
            for row in _read_crm_file(key, suffix):
                ident = str(row.get("crm_id") or "")
                if not ident:
                    ident = str(row.get("orderId") or "") + "|" + str(row.get("createdOn") or "")
                merged[ident] = row
        out[label] = list(merged.values())
    return out


def load_master_index() -> tuple[dict, dict]:
    """返回 (按项目键索引, 归一名→项目键)。"""
    if not MASTER_FILE.exists():
        return {}, {}
    doc = json.loads(MASTER_FILE.read_text(encoding="utf-8"))
    by_key: dict[str, dict] = {}
    name_to_key: dict[str, str] = {}
    for p in doc.get("projects") or []:
        by_key[p["project_key"]] = p
        if p.get("crm_project_id"):
            by_key[p["crm_project_id"]] = p
            name_to_key.setdefault(pm.norm(p["project_name"]), p["project_key"])
        for a in p.get("aliases") or []:
            name_to_key.setdefault(pm.norm(a), p["project_key"])
    return by_key, name_to_key


def resolve_project(row: dict, label: str, name_to_key: dict) -> str:
    ident = pm.crm_project_id(row, label)
    if ident:
        return ident
    _key, name_fields, _amt, _attr = pm.SOURCES[label]
    raw = pm.pick(row, *name_fields)
    return name_to_key.get(pm.norm(raw), pm.norm(raw))


def exec_status_index() -> dict[str, str]:
    out: dict[str, str] = {}
    for biz, fname in (("AI", "exec_ai.csv"), ("户外", "exec_outdoor.csv"), ("线上", "exec_online.csv")):
        for r in read_csv(STAGING / fname):
            key = (r.get("CRM确认单项目名称") or r.get("项目") or "").strip()
            state = (r.get("是否完成") or r.get("发布情况") or "").strip()
            if key and state:
                out.setdefault(key, f"{biz}：{state}")
    return out


def load_overrides() -> dict:
    if OVERRIDE_FILE.exists():
        try:
            return json.loads(OVERRIDE_FILE.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    return {"version": "1", "note": "系统试算单人工兜底覆盖：periods.<期间>.<报表>.<行主键>.<列名> = 值",
            "periods": {}}


def save_overrides(doc: dict) -> None:
    OVERRIDE_FILE.parent.mkdir(parents=True, exist_ok=True)
    OVERRIDE_FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


def row_key(kind: str, row: list, columns: list[str]) -> str:
    if kind == "commission":
        return f"{row[0]}|{row[1]}"
    return str(row[0])


def apply_overrides(period: str, kind: str, columns: list[str], rows: list[list]) -> dict:
    ov = (load_overrides().get("periods") or {}).get(period, {}).get(kind, {})
    if not ov:
        return {"count": 0, "fields": []}
    count, fields = 0, set()
    for row in rows:
        rid = row_key(kind, row, columns)
        values = ov.get(rid) or {}
        for col, val in values.items():
            if col in columns:
                row[columns.index(col)] = val
                count += 1
                fields.add(col)
    return {"count": count, "fields": sorted(fields)}


def _blank_agg() -> dict:
    return {
        "contract_value": 0.0, "plan_receipt": 0.0, "actual_receipt": 0.0,
        "media_cost": 0.0, "media_payable": 0.0, "media_paid": 0.0, "expense": 0.0,
        "all": defaultdict(float), "labels": Counter(), "refs": defaultdict(list),
        "sales_contracts": [], "expense_rows": [],
    }


def aggregate_projects(snapshot: dict[str, list[dict]], period: str,
                       by_key: dict, name_to_key: dict) -> dict[str, dict]:
    """按项目归集本期与截至本期的各金额桶，绝不跨桶相加。"""
    groups: dict[str, dict] = {}
    for label, rows in snapshot.items():
        _key, name_fields, _amt, _attr = pm.SOURCES[label]
        for r in rows:
            p = period_of(r, label)
            if p and p > period:
                continue
            proj = resolve_project(r, label, name_to_key)
            if not proj:
                continue
            g = groups.setdefault(proj, _blank_agg())
            ref = pm.clean(r.get("crm_id")) or pm.clean(r.get("c__hetongbianhao")) or pm.clean(r.get("orderId"))
            if ref:
                g["refs"][label].append(ref)
            for field in AMOUNT_FIELDS[label]:
                val = num(r.get(field))
                if field in ("c__benciyingfujine",) and num(r.get("c__shijifukuanjine")):
                    continue  # 付款以实付为准，避免应付与实付重复
                if label == "销售合同":
                    bucket = "contract_value"
                elif label == "媒体合同":
                    bucket = "media_cost"
                elif label == "媒体付款":
                    bucket = "media_paid"
                elif label == "费用":
                    bucket = "expense"
                elif label == "回款计划":
                    bucket = "plan_receipt"
                else:
                    bucket = "actual_receipt"
                if p == period:
                    g[bucket] += val
                g["all"][bucket] += val
            if p == period:
                g["labels"][label] += 1
                if label == "销售合同":
                    g["sales_contracts"].append(r)
                elif label == "费用":
                    g["expense_rows"].append(r)
    return groups


def _meta_of(proj: str, by_key: dict) -> dict:
    return by_key.get(proj) or by_key.get(proj.split("|", 1)[-1]) or {}


def _client_type(raw: str) -> str:
    s = str(raw or "").strip()
    if "公司分配" in s or "分配" in s:
        return "assigned"
    if "自开发" in s or "自主" in s:
        return "self"
    return ""


def _client_label(ct: str) -> str:
    return {"self": "自开发", "assigned": "公司分配"}.get(ct, "")


def build_project(snapshot: dict[str, list[dict]], period: str,
                  by_key: dict, name_to_key: dict) -> dict:
    """项目经营系统试算：按 CRM 项目为主键，收入/成本/回款各桶分列。"""
    groups = aggregate_projects(snapshot, period, by_key, name_to_key)
    exec_status = exec_status_index()
    columns = ["CRM项目ID", "项目名称", "业务线", "核算类型", "销售", "签约公司", "客户类型",
               "合同额", "已回款", "应收余额", "媒体合同额", "媒体实付", "其他费用",
               "成本合计", "毛利", "毛利率", "关联媒体", "执行状态", "待补字段", "来源"]
    rows, warnings = [], []
    pending_counter: Counter = Counter()
    for proj, g in groups.items():
        if not g["labels"]:
            continue
        meta = _meta_of(proj, by_key)
        name = meta.get("project_name") or (proj.split("|", 1)[0] if "|" in proj else proj)
        biz = meta.get("biz_line") or "待定"
        sales = meta.get("sales") or ""
        company = meta.get("company") or ""
        client_type = meta.get("client_type") or ""
        # 销售合同自带客户来源字段优先
        for sc in g["sales_contracts"]:
            client_type = _client_type(sc.get("c__guanlianxiansuo.c__xinxilaiyuan")) or client_type
            sales = sales or pm.name_only(pm.pick(sc, "c__guanlianxiansuo.owningUser"))
            company = company or pm.name_only(pm.pick(sc, "c__suoshugongsi"))
        contract = money(g["contract_value"])
        received = money(g["actual_receipt"])
        receivable = money(g["all"]["contract_value"] - g["all"]["actual_receipt"])
        media_contract = money(g["media_cost"])
        media_paid = money(g["media_paid"])
        expense = money(g["expense"])
        cost = money(media_paid + expense)
        gp = money(contract - cost)
        margin = f"{(gp / contract * 100):.2f}%" if contract else "—"
        has_media = "是" if (meta.get("source_counts", {}).get("媒体合同")
                            or meta.get("source_counts", {}).get("媒体付款")) else "否"
        exec_key = next((v for k, v in exec_status.items() if k and (k in name or name in k)), "")
        pending = []
        if biz == "待定":
            pending.append("业务线")
        if not sales:
            pending.append("销售")
        if not company:
            pending.append("签约公司")
        if biz in ("AI", "线上") and not client_type:
            pending.append("客户类型")
        if contract > 0 and has_media == "否":
            pending.append("关联媒体成本")
        for k in pending:
            pending_counter[k] += 1
        rows.append([
            meta.get("crm_project_id") or proj, name, biz, meta.get("accounting_type") or "",
            sales, company, _client_label(client_type) or ("待补" if biz in ("AI", "线上") else ""),
            contract, received, receivable, media_contract, media_paid, expense,
            cost, gp, margin, has_media, exec_key or "未匹配执行台账",
            "、".join(pending) or "—",
            "、".join(f"{k}{g['labels'][k]}笔" for k in pm.SOURCES if g["labels"][k]),
        ])
    rows.sort(key=lambda r: (-r[7], -r[13], r[1]))
    if not rows:
        warnings.append(f"{period} CRM 六实体无项目活动，未生成项目经营试算")
    if pending_counter:
        warnings.append("系统无法自动判定的字段已标「待补」，请会计在确认前人工兜底："
                        + "、".join(f"{k} {v} 项" for k, v in pending_counter.most_common()))
    warnings.append("成本合计 = 媒体付款实付 + 报销费用；媒体合同额、回款计划、实收单独列示，不重复计入成本")
    warnings.append("应收余额 = 截至本期累计销售合同额 − 累计实收（来自 CRM 回款记录，可能为负表示预收）")
    return {"columns": columns, "rows": rows, "warnings": warnings}


def _legacy_commission_index(period: str) -> dict[tuple[str, str], dict]:
    out = {}
    for r in read_csv(STAGING / "commission_legacy.csv"):
        if str(r.get("period") or "")[:7] != period:
            continue
        key = (str(r.get("biz_line") or "").strip(), canonical_name(str(r.get("sales") or "").strip()))
        out[key] = r
    return out


def build_commission(snapshot: dict[str, list[dict]], period: str,
                     by_key: dict, name_to_key: dict) -> dict:
    """提成试算：按销售 × 业务线归集，套用 config/rules.json 定稿规则，并与签字表并行对照。"""
    groups = aggregate_projects(snapshot, period, by_key, name_to_key)
    legacy = _legacy_commission_index(period)
    columns = ["业务线", "销售", "期间", "合同额", "成本", "业绩毛利", "客户类型", "规则模式",
               "系统试算提成", "签字确认提成", "差额", "绩效工资", "超期扣减", "待补字段", "依据"]
    buckets: dict[tuple[str, str], dict] = defaultdict(
        lambda: {"contract": 0.0, "cost": 0.0, "expense": 0.0, "client_types": set(),
                 "channels": set(), "projects": [], "pending": set()})
    tax_rate = num(RULES["commission"]["common"]["overall_tax_rate"])
    for proj, g in groups.items():
        if not g["sales_contracts"]:
            continue
        meta = _meta_of(proj, by_key)
        biz = meta.get("biz_line") or "待定"
        sales = meta.get("sales") or ""
        for sc in g["sales_contracts"]:
            sales = sales or pm.name_only(pm.pick(sc, "c__guanlianxiansuo.owningUser"))
        sales = canonical_name(sales)
        if not sales:
            continue
        b = buckets[(biz, sales)]
        b["contract"] += g["contract_value"]
        b["cost"] += g["media_paid"] + g["expense"]
        b["expense"] += g["expense"]
        b["projects"].append(meta.get("project_name") or proj)
        ct = meta.get("client_type") or ""
        for sc in g["sales_contracts"]:
            ct = _client_type(sc.get("c__guanlianxiansuo.c__xinxilaiyuan")) or ct
        if ct:
            b["client_types"].add(ct)
        elif biz in ("AI", "线上"):
            b["pending"].add("客户类型")
        if biz == "待定":
            b["pending"].add("业务线")
        if meta.get("source_counts") and not (meta["source_counts"].get("媒体合同")
                                              or meta["source_counts"].get("媒体付款")):
            b["pending"].add("关联媒体成本")
    rows, warnings = [], []
    for (biz, sales), b in sorted(buckets.items()):
        contract, cost = money(b["contract"]), money(b["cost"])
        client_raw = "、".join(sorted(_client_label(c) for c in b["client_types"])) if b["client_types"] else (
            "待补" if biz in ("AI", "线上") else "—")
        client_type = sorted(b["client_types"])[0] if len(b["client_types"]) == 1 else ""
        mode, calc_amount, basis = "", "", ""
        if contract <= 0:
            b["pending"].add("本期合同额为0(暂不计提成)")
            gp = money((contract - cost) * (1 - tax_rate)) if biz in ("户外", "线上") else ""
            sys_comm, mode = "", "无本期合同额·不试算"
            basis = "本期无销售合同，成本可能来自往期项目，需会计核对跨期归属后再计提成"
        elif biz == "户外":
            gp = money((contract - cost) * (1 - tax_rate))
            calc = outdoor_commission(gp, RULES)
            sys_comm = calc["total_commission"]
            mode = "户外阶梯 6%+2%+10%"
            basis = f"业绩毛利=(合同额−成本)×{1 - tax_rate:.2f}；基础6%/100万加计2%/200万加计10%"
        elif biz == "线上":
            gp = money((contract - cost) * (1 - tax_rate))
            if client_type:
                r = online_commission(gp, client_type, RULES)
                sys_comm = r["commission"]
                mode = f"线上 {'自开发15%' if client_type == 'self' else '公司分配6%'}"
            else:
                gp, sys_comm, mode = gp, "", "线上·待补客户类型"
            basis = "合同额−成本，保留整体税费15%；客户类型缺失不自动按公司分配"
        elif biz == "AI":
            calc_amount = money(contract - b["expense"])
            channel = "direct"
            if client_type:
                r = ai_commission(calc_amount, client_type, channel, RULES)
                sys_comm = r["commission"]
                mode = f"AI {'自开发' if client_type == 'self' else '公司分配'}·直客{int(r['rate'] * 100)}%"
            else:
                sys_comm, mode = "", "AI·待补客户类型"
            b["pending"].add("直客/代理渠道(暂按直客)")
            basis = "AI 按合同签约额−客户相关费用(CRM报销)；渠道 CRM 无字段，暂按直客试算"
        else:
            gp, sys_comm, mode = "", "", "业务线待定·不试算"
            basis = "待会计补齐业务线后重算"
        leg = legacy.get((biz, sales)) or {}
        leg_comm = money(num(leg.get("comm_actual")))
        diff = money(num(sys_comm) - leg_comm) if sys_comm != "" and leg else ""
        perf = money(num(leg.get("perf_pay"))) if leg else ""
        overdue = ""
        rows.append([biz, sales, period, contract, cost,
                     gp if biz in ("户外", "线上") else (calc_amount if biz == "AI" else ""),
                     client_raw, mode, sys_comm, leg_comm if leg else "", diff, perf, overdue,
                     "、".join(sorted(b["pending"])) or "—", basis])
    rows.sort(key=lambda r: (r[0], -num(r[8])))
    if not rows:
        warnings.append(f"{period} CRM 销售合同无提成可试算")
    if legacy:
        warnings.append(f"并行对照：已关联 {period} 签字提成确认表 {len(legacy)} 行，差额=系统试算−签字确认")
    else:
        warnings.append(f"{period} 无签字提成确认表，本表为 CRM 自动生成试算，待会计确认")
    if any("待补" in r[7] or r[13] != "—" for r in rows):
        warnings.append("客户类型 / 业务线 / 渠道等系统给不了的字段已列入「待补字段」，会计填写后重新生成再确认")
    warnings.append("提成规则版本：" + str(RULES.get("version")) + "；AI 客户类型缺失时不自动判为公司分配")
    return {"columns": columns, "rows": rows, "warnings": warnings}


def _salary_baseline(period: str) -> dict[str, dict]:
    """取截至本期最近一次签字工资表的薪资基准（薪资标准、社保公积金、其他扣款）。"""
    rows = read_csv(STAGING / "salary_legacy.csv")
    by_month: dict[str, dict[str, dict]] = defaultdict(dict)
    for r in rows:
        m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月", r.get("source_ref") or "")
        if not m:
            continue
        mon = f"{m.group(1)}-{int(m.group(2)):02d}"
        if mon <= period:
            by_month[mon][canonical_name(str(r.get("name") or "").strip())] = r
    out: dict[str, dict] = {}
    for mon in sorted(by_month):
        out.update(by_month[mon])
    return out


def _dingtalk_period(period: str) -> tuple[list[dict], dict]:
    path = STAGING / f"dingtalk_api_{period}.csv"
    hist = {}
    hp = STAGING / "dingtalk_history_report.json"
    if hp.exists():
        try:
            hist = json.loads(hp.read_text(encoding="utf-8")).get("months", {}).get(period, {})
        except (OSError, ValueError):
            pass
    return read_csv(path), hist


def build_salary(snapshot: dict[str, list[dict]], period: str,
                 commission_rows: list[list], commission_cols: list[str]) -> dict:
    """工资试算：钉钉考勤 + 最近签字工资基准 + 提成试算，人工兜底社保/公积金/个税。"""
    baseline = _salary_baseline(period)
    attendance, hist = _dingtalk_period(period)
    legacy_month = read_csv(STAGING / "salary_legacy.csv")
    legacy = {}
    for r in legacy_month:
        m = re.search(r"(\d{4})\s*年\s*(\d{1,2})\s*月", r.get("source_ref") or "")
        if not m:
            continue
        mon = "{}-{:02d}".format(m.group(1), int(m.group(2)))
        if mon == period:
            legacy[canonical_name(str(r.get("name") or "").strip())] = r
    comm_by_name: dict[str, float] = defaultdict(float)
    ci, cs = commission_cols.index("销售"), commission_cols.index("系统试算提成")
    for cr in commission_rows:
        if num(cr[cs]):
            comm_by_name[canonical_name(str(cr[ci]))] += num(cr[cs])
    columns = ["姓名", "公司", "岗位", "当月工资", "日薪", "应出勤", "实际出勤", "迟到次数",
               "考勤扣款", "全勤奖", "系统应发", "工资表应发", "应发差额", "提成试算", "财务绩效",
               "系统申报工资", "工资表申报工资", "申报差额", "社保", "公积金", "个税",
               "系统实发", "工资表实发", "实发差额", "在职状态", "待补/备注"]
    rows, warnings = [], []
    if not attendance:
        warnings.append(f"{period} 无钉钉按月考勤文件，无法生成工资试算；请先完成钉钉同步与期间签认")
        return {"columns": columns, "rows": rows, "warnings": warnings}
    if hist.get("status") != "ok":
        warnings.append(f"{period} 钉钉考勤状态为「{hist.get('status') or '未登记'}」，尚未签认；"
                        "本表仅作试算，不得作为正式发薪依据")
    src = apply_attendance_override(active_rows(attendance, period), period)
    excluded = sorted({str(r.get("name") or "").strip() for r in legacy_month
                       if employee_status(r, period) == "inactive"})
    for p in src:
        name = canonical_name(str(p.get("name") or "").strip())
        if not name:
            continue
        base = baseline.get(name) or {}
        leg = legacy.get(name) or {}
        monthly = num(base.get("monthly_wage"))
        dw = daily_wage(monthly, RULES) if monthly else 0.0
        person = {
            "name": name,
            "required_days": num(p.get("person_required_days") or p.get("attendance_days")),
            "actual_days": num(p.get("actual_days")),
            "late_times": num(p.get("late_times")),
            "late_minutes": num(p.get("late_minutes")),
            "missing_times": num(p.get("missing_morning")) + num(p.get("missing_evening")),
            "absent_days": num(p.get("absent_days")),
            "personal_leave": num(p.get("personal_leave")),
            "sick_leave": num(p.get("sick_leave")),
        }
        att = calc_attendance(person, RULES, daily_salary=dw,
                              monthly_performance=num(base.get("functional_performance")))
        ded = att["deduction_amount"]
        full_bonus = att["full_attendance_bonus"]
        gross = expected_gross({
            "monthly_wage": monthly, "full_attendance_bonus": full_bonus,
            "absent_deduction": ded, "sick_deduction": 0, "late_hour_deduction": 0,
            "travel_allowance": 0,
        }) if monthly else ""
        comm = money(comm_by_name.get(name, 0.0))
        # 10 月签字表的 other_deduction 列实为「申报工资」口径，不能当扣款复用；
        # 财务绩效、其他扣款由会计人工兜底，默认 0，不臆造。
        fin_perf, other_ded = 0.0, 0.0
        declared = declared_wage({
            "finance_performance": fin_perf, "commission": comm,
            "performance_bonus": 0, "other_deduction": other_ded,
        }, gross) if gross != "" else ""
        si, hf, tax = num(base.get("social_insurance")), num(base.get("housing_fund")), num(base.get("individual_tax"))
        net = net_pay({"social_insurance": si, "housing_fund": hf, "individual_tax": tax}, declared) \
            if declared != "" else ""
        leg_decl, leg_net = num(leg.get("declared_wage")), num(leg.get("net_pay"))
        pending = []
        if not monthly:
            pending.append("当月工资标准")
        if not si and not hf and not tax:
            pending.append("社保/公积金/个税")
        pending.append("财务绩效/其他扣款(默认0)")
        if p.get("_override_tag"):
            pending.append("特殊考勤口径:" + str(p["_override_tag"]))
        if hist.get("status") != "ok":
            pending.append("钉钉考勤待签认")
        status = "离职" if employee_status(p, period) == "last_month" else "在职"
        rows.append([
            name, base.get("company") or p.get("dept") or "", base.get("position") or "",
            monthly, dw, att["required_days"], att["actual_days"], att["late_times"],
            ded, full_bonus, gross, "", "",
            comm, fin_perf, declared, leg_decl if leg else "", money(num(declared) - leg_decl) if (declared != "" and leg) else "",
            si, hf, tax, net, leg_net if leg else "", money(num(net) - leg_net) if (net != "" and leg) else "",
            status, "、".join(pending) or "—",
        ])
    rows.sort(key=lambda r: (r[24] == "离职", r[0]))
    if excluded:
        warnings.append("已超过最后在职月份、不纳入试算：" + "、".join(excluded))
    if not baseline:
        warnings.append("未找到任何签字工资表作为薪资标准基准，当月工资与社保公积金个税需会计人工兜底")
    else:
        warnings.append("当月工资标准、社保/公积金/个税暂沿用最近一次签字工资表基准；财务绩效、其他扣款默认 0，需会计人工兜底后确认")
    if legacy:
        warnings.append(f"并行对照：已关联 {period} 签字工资表 {len(legacy)} 人，差额=系统试算−签字表")
        warnings.append("签字表 gross_pay 列在 10 月表中为考勤扣款/余项而非应发合计，故「工资表应发/应发差额」留空；申报、实发差额为有效对照")
    warnings.append("考勤扣款调用 attendance_engine 定稿规则；个税系统不自算，需会计确认后填充")
    return {"columns": columns, "rows": rows, "warnings": warnings}


def generate(period: str, kinds=None, force: bool = False) -> dict:
    """生成并落盘某期间的试算单；已确认的报表默认不覆盖。"""
    if not re.match(r"^\d{4}-\d{2}$", period or ""):
        raise ValueError("期间格式应为 YYYY-MM")
    if period < CUTOVER:
        raise ValueError(f"{period} 早于切换点 {CUTOVER}，历史期间仍以线下签字表为准")
    kinds = list(kinds or KINDS)
    if any(k not in KINDS for k in kinds):
        raise ValueError("未知报表类型")
    PROPOSAL_DIR.mkdir(parents=True, exist_ok=True)
    target = PROPOSAL_DIR / f"{period}.json"
    doc = {"period": period, "version": "1", "generated_at": now(),
           "rules_version": RULES.get("version"), "cutover": CUTOVER,
           "reports": {}}
    if target.exists():
        try:
            doc = json.loads(target.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
    snapshot = crm_snapshot()
    by_key, name_to_key = load_master_index()
    source_snapshot = {
        "crm": {label: len(rows) for label, rows in snapshot.items()},
        "project_master": len(by_key),
        "rules_version": RULES.get("version"),
        "dingtalk": _dingtalk_period(period)[1].get("status") or "missing",
    }
    doc.update({"generated_at": now(), "rules_version": RULES.get("version"),
                "source_snapshot": source_snapshot})
    built = {}
    built["project"] = build_project(snapshot, period, by_key, name_to_key)
    built["commission"] = build_commission(snapshot, period, by_key, name_to_key)
    built["salary"] = build_salary(snapshot, period, built["commission"]["rows"],
                                  built["commission"]["columns"])
    for kind in kinds:
        old = (doc["reports"].get(kind) or {})
        if old.get("status") == "confirmed" and not force:
            continue
        b = built[kind]
        ov = apply_overrides(period, kind, b["columns"], b["rows"])
        rec = {
            "status": "generated", "columns": b["columns"], "rows": b["rows"],
            "warnings": b["warnings"], "generated_at": now(),
            "confirmed_by": "", "confirmed_at": "", "reject_reason": "",
            "overrides_applied": ov,
            "history": old.get("history", []) + [{
                "at": now(), "action": "regenerate" if old else "generate",
                "by": "system", "note": f"源快照 {source_snapshot['crm']}，规则 {RULES.get('version')}",
            }],
        }
        doc["reports"][kind] = rec
    target.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return doc


def get(period: str) -> dict:
    p = PROPOSAL_DIR / f"{period}.json"
    if not p.exists():
        return {}
    return json.loads(p.read_text(encoding="utf-8"))


def status_summary() -> list[dict]:
    out = []
    for p in sorted(PROPOSAL_DIR.glob("*.json")):
        doc = get(p.stem)
        out.append({
            "period": doc.get("period", p.stem),
            "generated_at": doc.get("generated_at"),
            "reports": {k: {"status": v.get("status"), "rows": len(v.get("rows") or []),
                            "confirmed_by": v.get("confirmed_by"), "confirmed_at": v.get("confirmed_at")}
                        for k, v in (doc.get("reports") or {}).items()},
        })
    return out


def _transition(period: str, kind: str, action: str, username: str, note: str = "") -> dict:
    if kind not in KINDS:
        raise ValueError("未知报表类型")
    doc = get(period)
    rec = (doc.get("reports") or {}).get(kind)
    if not rec:
        raise ValueError(f"{period} 尚未生成 {KIND_TITLES[kind]} 系统试算")
    if action == "confirm":
        if rec.get("status") == "confirmed":
            raise ValueError("该报表已确认，无需重复确认")
        if rec.get("status") == "rejected":
            raise ValueError("该报表已退回，请修正后重新生成系统试算再确认")
        rec["status"] = "confirmed"
        rec["confirmed_by"] = username
        rec["confirmed_at"] = now()
        rec["reject_reason"] = ""
    elif action == "reject":
        rec["status"] = "rejected"
        rec["reject_reason"] = note or "会计退回"
        rec["confirmed_by"] = ""
        rec["confirmed_at"] = ""
    else:
        raise ValueError("未知操作")
    rec.setdefault("history", []).append({
        "at": now(), "action": action, "by": username, "note": note or "",
    })
    (PROPOSAL_DIR / f"{period}.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return rec


def confirm(period: str, kind: str, username: str, note: str = "") -> dict:
    return _transition(period, kind, "confirm", username, note)


def reject(period: str, kind: str, username: str, note: str = "") -> dict:
    return _transition(period, kind, "reject", username, note)


def set_override(period: str, kind: str, row_id: str, fields: dict, username: str) -> dict:
    """会计人工兜底：只接受该报表已有的列名，写覆盖表并立即应用到当前试算单。"""
    if kind not in KINDS or not isinstance(fields, dict) or not fields:
        raise ValueError("参数不完整")
    doc = get(period)
    rec = (doc.get("reports") or {}).get(kind)
    if not rec:
        raise ValueError(f"{period} 尚未生成 {KIND_TITLES[kind]} 系统试算")
    if rec.get("status") == "confirmed":
        raise ValueError("已确认的最终结果不能直接修改，请先退回再修正")
    cols = rec["columns"]
    unknown = [k for k in fields if k not in cols]
    if unknown:
        raise ValueError("未知列名：" + "、".join(unknown))
    ov = load_overrides()
    slot = ov.setdefault("periods", {}).setdefault(period, {}).setdefault(kind, {})
    slot.setdefault(row_id, {}).update({k: fields[k] for k in fields if fields[k] != ""})
    save_overrides(ov)
    apply_overrides(period, kind, cols, rec["rows"])
    rec.setdefault("history", []).append({
        "at": now(), "action": "override", "by": username,
        "note": f"{row_id}: " + "、".join(f"{k}={v}" for k, v in fields.items()),
    })
    (PROPOSAL_DIR / f"{period}.json").write_text(
        json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"overrides": slot[row_id], "applied": rec["rows"]}


def main() -> int:
    import sys
    args = sys.argv[1:]
    if "--status" in args:
        for s in status_summary():
            print(s["period"], {k: v["status"] for k, v in s["reports"].items()})
        return 0
    if "--generate" in args:
        idx = args.index("--generate")
        period = args[idx + 1] if idx + 1 < len(args) else ""
        force = "--force" in args
        doc = generate(period, force=force)
        print(f"已生成 {period} 系统试算单：")
        for k, v in doc["reports"].items():
            print(f"  {KIND_TITLES[k]:<12} {v['status']:<10} {len(v['rows'])} 行 · 警告 {len(v['warnings'])} 条")
        return 0
    print(__doc__)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
