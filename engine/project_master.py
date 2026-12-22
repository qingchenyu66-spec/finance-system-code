#!/usr/bin/env python3
"""P0-1 项目主数据：把 6 个数据源的项目名归一，建立「项目」这一层主记录。

为什么需要这一层
----------------
线下合同大表的一行不是一个合同，而是「项目 × 明细类型」：
1 条收入主行 + N 条分期收款行 + M 条媒体成本行 + 零散费用行 + 会计手工拆分行
（王府井 2026 小红书：CRM 1 条合同 183 万，线下 28 行）。
没有「项目」这层，收入按合同压成 1 行、成本按付款压成 1 行，两边行数口径都对不上。

金额口径（各桶独立，绝不跨桶相加）
----------------------------------
  contract_value   销售合同额（一个项目可能多份合同）
  plan_receipt     回款计划金额（按批次）
  actual_receipt   回款记录实收
  media_cost       媒体合同额
  media_payable    媒体付款本次应付
  media_paid       媒体付款实付
  expense          报销金额
「收入」与「成本」不在本阶段出，等明细行落地后再按口径算，避免重复计数。

数据来源（优先用 .full 全量文件，缺失时回落正式文件）
--------------------------------------------------------
销售合同 / 媒体合同 / 媒体付款 / 费用 / 回款计划 / 回款记录

产出
----
  data/project_master.json     项目主记录（系统生成，可重建）
  config/project_alias.json    别名与人工覆盖（不会自动覆盖，首次生成空模板）
  outputs/P0项目主数据_构建报告.csv

用法
----
  python3 engine/project_master.py --check
  python3 engine/project_master.py --build
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT / "data" / "staging"
OUTPUTS = ROOT / "outputs"
DATA = ROOT / "data"
CONFIG = ROOT / "config"

MASTER_PATH = DATA / "project_master.json"
ALIAS_PATH = CONFIG / "project_alias.json"

TAIL_NOISE = re.compile(
    r"(第[一二三四五六七八九十\d]+期|第[一二三四五六七八九十\d]+周期|\d+期|\d+周期)$")
TAIL_WORD = re.compile(r"(项目|代运营|服务|年度|20\d{2}年?)$")

BIZ_OUTDOOR = ("机场", "户外", "高铁", "电梯", "社区", "大牌", "灯箱", "道闸",
               "地铁", "公交", "刷屏", "候车亭", "站台", "围挡", "道旗", "楼宇", "框架")
BIZ_ONLINE = ("公众号", "视频号", "小红书", "抖音", "微博", "快手", "知乎",
              "b站", "头条", "信息流", "种草", "kol", "koc", "直播")
FORCE_OUTDOOR = ("精神堡垒", "玻璃贴")   # 2026-12-11 会计确认的例外
FORCE_AI = ("geo",)


def clean(v) -> str:
    return "" if v is None else str(v).strip()


def name_only(v: str) -> str:
    return clean(v).split("|")[0].strip()


def norm(v: str) -> str:
    s = name_only(v)
    s = unicodedata.normalize("NFKC", s).lower()
    s = re.sub(r"[（(].*?[)）]", "", s)
    s = TAIL_NOISE.sub("", s)
    s = re.sub(r"[\s\u3000]+", "", s)
    s = re.sub(r"[，,。.、·\-—_/\\]+", "", s)
    s = TAIL_WORD.sub("", s)
    return s


def load_alias() -> dict:
    if ALIAS_PATH.exists():
        try:
            return json.loads(ALIAS_PATH.read_text(encoding="utf-8"))
        except ValueError:
            pass
    return {"version": "1", "aliases": {}, "force_biz_line": {}, "exclude": [],
            "note": "aliases 里写「原始名(或归一后) → 目标归一名」做人工合并；"
                    "force_biz_line 写「关键词 → 户外/线上/AI」强制业务线；exclude 里的项目不建主记录"}


def src_rows(key: str) -> list[dict]:
    """优先读 --full 全量文件；没有则回落正式的按展示范围过滤的文件。"""
    for suffix in (".full", ""):
        p = STAGING / f"crm_{key}{suffix}.json"
        if p.exists():
            try:
                rows = json.loads(p.read_text(encoding="utf-8"))
                if isinstance(rows, list) and rows:
                    return rows
            except ValueError:
                pass
    for suffix in (".full", ""):
        p = STAGING / f"crm_{key}{suffix}.csv"
        if p.exists():
            with p.open(encoding="utf-8-sig", newline="") as fh:
                return list(csv.DictReader(fh))
    return []


def pick(d: dict, *keys) -> str:
    for k in keys:
        if clean(d.get(k)):
            return clean(d.get(k))
    return ""


def num(v) -> float:
    s = clean(v).replace(",", "").replace("¥", "").replace("￥", "")
    try:
        return float(s)
    except ValueError:
        return 0.0


# label: (文件名, 项目名字段, [(金额桶, 金额字段)], 属性字段映射)
SOURCES = {
    "销售合同": ("sales_contract",
                ("c__xuqiuquerendanhulianwang.c__xiangmumingcheng", "orderName"),
                [("contract_value", "total")],
                {"sales": ("c__guanlianxiansuo.owningUser",),
                 "company": ("c__suoshugongsi",),
                 "unit": ("owningBusinessUnit",),
                 "client_type": ("c__guanlianxiansuo.c__kehuleibie",),
                 "media_form": ("accountId.c__meitixingshihuwai", "accountId.c__mtxs")}),
    "媒体合同": ("media_contract",
                ("c__xiangmumingcheng", "c__hulianwangxiangmumingcheng"),
                [("media_cost", "c__hetongzonge")],
                {"company": ("c__qianyuegongsi",),
                 "sales": ("c__xiaoshou",),
                 "unit": ("c__bumenqufen",)}),
    "媒体付款": ("media_payment",
                ("c__xiangmumingcheng", "c__xiangmumingchenghulianwang"),
                [("media_payable", "c__benciyingfujine"), ("media_paid", "c__shijifukuanjine")],
                {"company": ("c__qianyuegongsi",), "unit": ("c__bumenqufen",)}),
    "费用": ("expense", ("c__xiangmuhulianwang", "c__xiangmuhuwai"),
             [("expense", "c__baoxiaojine")],
             {"unit": ("c__baoxiaoleixing",)}),
    "回款计划": ("return_plan", ("orderId",),
                 [("plan_receipt", "predictReceivedMoney")],
                 {"sales": ("owningUser",)}),
    "回款记录": ("return_record", ("orderId",),
                 [("actual_receipt", "actualAmount")],
                 {"sales": ()}),
}

# ---------------------------------------------------------------------------
# CRM 原始项目 ID —— 配对的真正主键（2026-12-15 修正）
#
# 之前诊断说「媒体合同销售合同关联字段 0 条有值，只能按项目名匹配 12%」，
# 那是因为只看了 c__xiaoshouhetong（确实 0 条）和正式文件里 2026 年的 270 条。
# 实际上 CRM 里链路是完整的：
#   销售合同 c__xuqiuquerendan            -> 623-xxxx（户外需求确认单）
#   媒体合同 c__xiangmumingcheng          -> 623-xxxx（同一个项目）
#   媒体合同 c__hulianwangxiangmumingcheng-> 647-xxxx（互联网项目）
#   媒体合同 c__querendanfankui           -> 633-xxxx（确认单反馈，另一条链路）
# 623/647 的「引用值」里带 |ID，两个实体指向同一个 ID 才是同一项目。
# 全量实测：媒体合同 2600/2730 条带项目 ID，其中 1405 条（54%）能按 ID 直接
# 对上销售合同；确认单反馈 253 条按名称能对上 230 条（91%）。
# 因此配对优先级：CRM 项目 ID > 项目名归一 > 确认单名归一。
# ---------------------------------------------------------------------------
ID_FIELDS = {
    "销售合同": ("c__xuqiuquerendan",),
    "媒体合同": ("c__xiangmumingcheng", "c__hulianwangxiangmumingcheng"),
    "媒体付款": ("c__xiangmumingcheng", "c__xiangmumingchenghulianwang"),
    "费用": ("c__xiangmuhulianwang", "c__xiangmuhuwai"),
    "回款计划": (),
    "回款记录": (),
}
PROJECT_ID_RE = re.compile(r"^(623|647)-")


def crm_project_id(row: dict, label: str) -> str:
    """取 CRM 项目 ID（623-户外 / 647-互联网）；取不到返回空。"""
    for field in ID_FIELDS.get(label, ()):
        val = clean(row.get(field))
        if "|" not in val:
            continue
        ident = val.split("|", 1)[1].strip()
        if PROJECT_ID_RE.match(ident):
            return ident
    return ""


UNIT_HINT = (("互联网", "线上"), ("网络推广", "线上"), ("线上", "线上"),
             ("户外", "户外"), ("ai", "AI"), ("AI", "AI"))
ACCOUNTING = {"户外": "算绩效-常规", "线上": "算绩效-框架执行", "AI": "框架"}


def biz_from_unit(unit: str) -> str:
    if not unit:
        return ""
    low = unit.lower()
    for kw, line in UNIT_HINT:
        if kw.lower() in low:
            return line
    return ""


def biz_line_of(names: list[str], units: list[str], force: dict) -> tuple[str, str]:
    """返回 (业务线, 判定依据)。名称硬规则 > 强制覆盖 > 部门字段。"""
    joined = " ".join(names)
    low = joined.lower()
    for kw, line in (force or {}).items():
        if kw and kw.lower() in low:
            return line, f"强制覆盖:{kw}"
    if any(k in joined for k in FORCE_OUTDOOR):
        return "户外", "项目名例外"
    if any(k in low for k in FORCE_AI):
        return "AI", "项目名含GEO"
    if any(k in low for k in BIZ_ONLINE):
        return "线上", "项目名含线上媒体"
    if any(k in joined for k in BIZ_OUTDOOR):
        return "户外", "项目名含户外媒体"
    for u in units:
        line = biz_from_unit(u)
        if line:
            return line, f"部门字段:{u}"
    return "待定", ""


def pid_of(key: str) -> str:
    return "PRJ-" + hashlib.sha1(key.encode("utf-8")).hexdigest()[:10].upper()


def build() -> dict:
    alias = load_alias()
    aliases = {norm(k): norm(v) for k, v in (alias.get("aliases") or {}).items() if k and v}
    force = alias.get("force_biz_line") or {}
    exclude = {norm(x) for x in (alias.get("exclude") or []) if x}

    # 第一遍：先把「有 CRM 项目 ID 的记录」的名字→ID 建索引。
    # 这样只有名字、没有 ID 的记录（如互联网销售合同、回款计划）也能挂到正确项目上。
    name_to_id: dict[str, str] = {}
    for label, (fname, name_fields, _a, _b) in SOURCES.items():
        for r in src_rows(fname):
            ident = crm_project_id(r, label)
            raw = pick(r, *name_fields)
            if ident and raw:
                name_to_id.setdefault(norm(raw), ident)

    groups: dict[str, dict] = {}
    for label, (fname, name_fields, amt_specs, attr_specs) in SOURCES.items():
        for r in src_rows(fname):
            raw = pick(r, *name_fields)
            if not raw:
                continue
            nk = norm(raw)
            if not nk or nk in exclude:
                continue
            # 配对主键：CRM 项目 ID 优先；没有 ID 则借用同名项目的 ID；最后才用归一名
            ident = crm_project_id(r, label) or name_to_id.get(nk, "")
            k = ident or nk
            k = aliases.get(k, aliases.get(nk, k))
            g = groups.setdefault(k, {
                "key": k, "crm_project_id": ident, "names": set(), "sources": Counter(),
                "refs": defaultdict(list), "amounts": Counter(),
                "units": [], "media_forms": [], "attrs": {},
                "record_count": 0, "by_id_count": 0,
            })
            if ident:
                g["by_id_count"] += 1
            g["names"].add(name_only(raw))
            g["sources"][label] += 1
            g["record_count"] += 1
            ref = clean(r.get("crm_id")) or clean(r.get("c__hetongbianhao")) or clean(r.get("orderId"))
            if ref:
                g["refs"][label].append(ref)
            for bucket, field in amt_specs:
                g["amounts"][bucket] += num(r.get(field))
            # 属性按来源优先级补：先到先得，后面不覆盖已有值
            for attr, fields in attr_specs.items():
                if not fields or g["attrs"].get(attr):
                    continue
                val = name_only(pick(r, *fields)) if attr in ("sales", "company", "client_type") \
                    else pick(r, *fields)
                if not val:
                    continue
                if attr == "unit":
                    if val not in g["units"]:
                        g["units"].append(val)
                elif attr == "media_form":
                    if val not in g["media_forms"]:
                        g["media_forms"].append(val)
                else:
                    g["attrs"][attr] = val

    projects = []
    for k, g in groups.items():
        names = sorted(g["names"], key=len, reverse=True)
        line, why = biz_line_of(names, g["units"], force)
        amt = {b: round(v, 2) for b, v in g["amounts"].items() if v}
        projects.append({
            "project_id": pid_of(k),
            "project_key": k,
            "crm_project_id": g["crm_project_id"],
            "match_by": "CRM项目ID" if g["by_id_count"] else "名称归一",
            "project_name": names[0],
            "aliases": names,
            "biz_line": line,
            "biz_line_basis": why,
            "accounting_type": ACCOUNTING.get(line, ""),
            "company": g["attrs"].get("company", ""),
            "sales": g["attrs"].get("sales", ""),
            "client_type": g["attrs"].get("client_type", ""),
            "units": g["units"][:5],
            "media_forms": g["media_forms"][:5],
            "source_counts": dict(g["sources"]),
            "source_refs": {kk: vv[:50] for kk, vv in g["refs"].items()},
            "record_count": g["record_count"],
            "amounts": amt,
            "multi_source": len(g["sources"]) >= 2,
            "pending_fields": _pending(g, line),
        })
    projects.sort(key=lambda p: (-p["record_count"], p["project_key"]))

    return {
        "version": "3",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "basis": "全量 CRM（优先 crm_*.full.json）+ CRM项目ID(623/647)优先配对 + 名称归一兜底 + config/project_alias.json 人工覆盖",
        "source_stats": {label: len(src_rows(f[0])) for label, f in SOURCES.items()},
        "total": len(projects),
        "multi_source": sum(1 for p in projects if p["multi_source"]),
        "pending_projects": sum(1 for p in projects if p["pending_fields"]),
        "biz_line_dist": dict(Counter(p["biz_line"] for p in projects)),
        "projects": projects,
    }


def _pending(g: dict, line: str) -> list[str]:
    out = []
    if line == "待定":
        out.append("biz_line")
    for attr in ("sales", "company"):
        if not g["attrs"].get(attr):
            out.append(attr)
    # 客户类型只影响 AI/线上提成，户外项目不需要，不算待补
    if line in ("AI", "线上") and not g["attrs"].get("client_type"):
        out.append("client_type")
    return out


def main() -> int:
    import sys
    cmd = "--build" if "--build" in sys.argv else "--check"
    doc = build()

    if cmd == "--check":
        print(f"将生成 {doc['total']} 个项目（跨源命中 {doc['multi_source']} 个，"
              f"待补字段 {doc['pending_projects']} 个）")
        print(f"业务线：{doc['biz_line_dist']}")
        for label, n in doc["source_stats"].items():
            print(f"  {label:<8} 读入 {n} 行")
        return 0

    if not ALIAS_PATH.exists():
        CONFIG.mkdir(parents=True, exist_ok=True)
        ALIAS_PATH.write_text(json.dumps(load_alias(), ensure_ascii=False, indent=2),
                              encoding="utf-8")
        print(f"已生成别名模板：{ALIAS_PATH.relative_to(ROOT)}（未覆盖已有文件）")

    DATA.mkdir(parents=True, exist_ok=True)
    MASTER_PATH.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")

    OUTPUTS.mkdir(parents=True, exist_ok=True)
    rep = OUTPUTS / "P0项目主数据_构建报告.csv"
    buckets = ["contract_value", "plan_receipt", "actual_receipt",
               "media_cost", "media_payable", "media_paid", "expense"]
    with rep.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["项目编号", "CRM项目ID", "配对方式", "项目名", "业务线", "判定依据", "核算类型", "签约公司",
                    "销售", "客户类型", "源个数", "命中的源", "记录数"] + buckets + ["待补字段", "别名"])
        for p in doc["projects"]:
            w.writerow([p["project_id"], p["crm_project_id"], p["match_by"], p["project_name"], p["biz_line"], p["biz_line_basis"],
                        p["accounting_type"], p["company"], p["sales"], p["client_type"],
                        len(p["source_counts"]), "、".join(sorted(p["source_counts"])),
                        p["record_count"]] + [p["amounts"].get(b, 0) for b in buckets]
                       + ["、".join(p["pending_fields"]), " | ".join(p["aliases"])])

    print(f"项目主数据：{MASTER_PATH.relative_to(ROOT)}  共 {doc['total']} 个项目")
    print(f"  跨源命中 {doc['multi_source']} 个 · 待补字段 {doc['pending_projects']} 个")
    print(f"  业务线：{doc['biz_line_dist']}")
    for label, n in doc["source_stats"].items():
        print(f"  {label:<8} 读入 {n} 行")
    print(f"构建报告：{rep.relative_to(ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
