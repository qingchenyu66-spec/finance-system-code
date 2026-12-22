"""录入单据引擎：管理手工录入/上传的数据，校验、状态流转、职责分离。

单据状态：draft(草稿) -> submitted(待核对) -> confirmed(待批准) / rejected(已退回)
          -> approved(已入账) ；敏感类型需独立批准人二次确认。
所有数据存 data/entries.json，审计写入调用方提供的 state（state.json）。
"""
from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "data"
ENTRIES_FILE = DATA / "entries.json"
MANIFEST_FILE = ROOT / "templates" / "templates_manifest.json"
OPTIONS_FILE = ROOT / "config" / "cashier_options.json"
UPLOAD_DIR = DATA / "uploads"


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def load_manifest() -> dict:
    return json.loads(MANIFEST_FILE.read_text(encoding="utf-8"))


def load_cashier_options() -> dict:
    return json.loads(OPTIONS_FILE.read_text(encoding="utf-8"))


def canonical_company(value: str | None) -> str:
    """公司名归一：按配置别名表统一到标准公司名。

    2026-12-11 起：亦智广告/亦智 → 北京亦智汇传媒科技有限公司；
    嘉恒星聚/北京嘉恒星聚管理咨询中心 → 北京嘉恒星聚管理咨询中心（有限合伙）（用户拍板为独立主体）。
    """
    text = str(value or "").strip()
    if not text:
        return ""
    options = load_cashier_options()
    aliases = options.get("company_aliases", {})
    return str(aliases.get(text, text))


def retired_kinds() -> list[str]:
    return list(load_cashier_options().get("retired_entry_kinds", []))


def normalize_subject(values: dict) -> dict:
    """把三级科目拼接为兼容旧字段的 subject；公司可手工选择，未选时按账户带出默认值。"""
    if "subject_level1" in values:
        parts = [str(values.get(k) or "").strip()
                 for k in ("subject_level1", "subject_level2", "subject_detail")]
        values["subject"] = "/".join(p for p in parts if p)
    if "company" in values:
        values["company"] = canonical_company(values.get("company"))
    if "bank_account" in values and not str(values.get("company") or "").strip():
        name = str(values.get("bank_account") or "").strip()
        for a in load_cashier_options().get("accounts", []):
            if a.get("name") == name:
                values["company"] = canonical_company(a.get("company"))
                break
    return values


def load_entries() -> dict:
    if ENTRIES_FILE.exists():
        return json.loads(ENTRIES_FILE.read_text(encoding="utf-8"))
    return {"version": "2026-12-01-entry-01", "entries": []}


def save_entries(doc: dict) -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    ENTRIES_FILE.write_text(json.dumps(doc, ensure_ascii=False, indent=2), encoding="utf-8")


# 每类数据的审批级别：auto=出纳日记账录入后直接入账；confirm=会计核对后入账；dual=会计核对+独立批准人批准
APPROVAL_LEVEL = {
    "银行流水": "auto", "现金收支": "auto", "付款登记": "auto",
    "账户期初余额": "auto",
    "项目执行台账": "confirm", "线上框架执行": "confirm", "推广费用": "confirm",
    "合同大表": "dual", "工资表": "dual", "成本与分摊": "dual",
}


def new_id(kind: str) -> str:
    return f"{datetime.now():%Y%m%d%H%M%S}-{kind}-{len(load_entries()['entries'])+1:04d}"


def validate(kind: str, values: dict) -> list[str]:
    """按 manifest 校验必填字段与类型，返回错误列表。"""
    manifest = load_manifest()
    if kind not in manifest:
        return [f"未知数据类型：{kind}"]
    errors: list[str] = []
    cols = manifest[kind]["columns"]
    by_key = {c["key"]: c for c in cols}
    for c in cols:
        v = values.get(c["key"])
        if c["required"] and (v is None or str(v).strip() == ""):
            errors.append(f"必填项「{c['cn']}」为空")
        elif v not in (None, "") and c["type"] in ("金额", "数字"):
            try:
                float(str(v).replace(",", ""))
            except ValueError:
                errors.append(f"「{c['cn']}」应为数字，实际为 {v}")
        elif v not in (None, "") and c["type"] == "日期" and c["key"] in ("date", "pay_date", "opening_date"):
            import re
            if not re.match(r"^\d{4}-\d{2}-\d{2}$", str(v).strip()):
                errors.append(f"「{c['cn']}」应为 YYYY-MM-DD 格式")
    # 枚举校验
    enums = {
        "dept_category": ["总部", "线上", "户外", "AI", "往来"],
        "biz_line": ["AI", "户外", "线上", "总部"],
        "direction": ["收", "支"],
        # 合同登记表说明（2026-12-11 新模板）
        "accounting_type": ["算绩效-常规", "算绩效-框架执行", "框架", "仅算提成使用"],
        "contract_type": ["常规合同-户外", "常规合同-线上", "常规合同-AI",
                          "公众号代运营合同", "视频号代运营合同", "项目制合同"],
        "client_type": ["直客", "自主开发"],
    }
    for key, allowed in enums.items():
        v = values.get(key)
        if key in by_key and v not in (None, "") and str(v).strip() not in allowed:
            errors.append(f"「{by_key[key]['cn']}」应为 {'/'.join(allowed)}，实际为 {v}")
    # 出纳固定账户与三级科目校验
    opts = load_cashier_options()
    account_names = {a["name"] for a in opts.get("accounts", [])}
    v = values.get("bank_account")
    if "bank_account" in by_key and v not in (None, "") and str(v).strip() not in account_names:
        errors.append(f"「{by_key['bank_account']['cn']}」应从固定账户列表选择，实际为 {v}")
    subjects = opts.get("subjects", {})
    l1 = str(values.get("subject_level1") or "").strip()
    l2 = str(values.get("subject_level2") or "").strip()
    l3 = str(values.get("subject_detail") or "").strip()
    if "subject_level1" in by_key and l1 and l1 not in subjects:
        errors.append(f"「{by_key['subject_level1']['cn']}」应为 {'/'.join(subjects)}，实际为 {l1}")
    if "subject_level2" in by_key and l2 and l2 not in subjects.get(l1, {}):
        errors.append(f"「{by_key['subject_level2']['cn']}」应与一级科目匹配，实际为 {l2}")
    if "subject_detail" in by_key and l3 and l3 not in subjects.get(l1, {}).get(l2, []):
        errors.append(f"「{by_key['subject_detail']['cn']}」应与二级科目匹配，实际为 {l3}")
    # 公司为可选项：必须从配置的公司列表中选择，历史别名自动归一后再校验
    cv = values.get("company")
    if "company" in by_key and cv not in (None, ""):
        allowed = set(opts.get("companies", []))
        allowed |= {a.get("company", "") for a in opts.get("accounts", [])}
        if canonical_company(cv) not in allowed:
            errors.append(f"「{by_key['company']['cn']}」应从可选公司列表中选择，实际为 {cv}")
    return errors


def create_entry(kind: str, values: dict, submitter: str, source: str = "手工录入",
                 filename: str | None = None) -> tuple[dict | None, list[str]]:
    if kind in retired_kinds():
        return None, [f"「{kind}」已停用：付款已在银行流水或现金收支中体现，请勿重复录入"]
    values = normalize_subject(dict(values))
    errs = validate(kind, values)
    if errs:
        return None, errs
    doc = load_entries()
    level = APPROVAL_LEVEL.get(kind, "confirm")
    auto = level == "auto"
    stamp = now()
    entry = {
        "id": new_id(kind), "kind": kind, "values": values,
        "source": source, "filename": filename,
        "approval_level": level,
        "status": "approved" if auto else "draft", "submitted_by": submitter,
        "created_at": stamp, "updated_at": stamp,
        "submitted_at": stamp if auto else None,
        "confirmed_by": None, "confirmed_at": None,
        "approved_by": "系统规则（出纳日记账自动入账）" if auto else None,
        "approved_at": stamp if auto else None,
        "auto_approved": auto,
        "history": [{"at": stamp, "user": submitter,
                     "action": "auto_approve"}] if auto else [],
    }
    doc["entries"].append(entry)
    save_entries(doc)
    return entry, []


def get_entry(entry_id: str) -> dict | None:
    for e in load_entries()["entries"]:
        if e["id"] == entry_id:
            return e
    return None


def update_entry(entry_id: str, values: dict, editor: str) -> tuple[dict | None, list[str]]:
    """修改单据。

    2026-12-07 用户要求：已入账单据也可修改，修改后由过账引擎重建派生数据，
    余额看板、费用报表、驾驶舱等关联数据自动变更。
    """
    doc = load_entries()
    for e in doc["entries"]:
        if e["id"] != entry_id:
            continue
        values = normalize_subject(dict(values))
        errs = validate(e["kind"], values)
        if errs:
            return None, errs
        was_posted = bool(e.get("posted"))
        old_values = dict(e.get("values") or {})
        e["values"] = values
        # 已入账单据保持 approved 状态，取消过账标记让 reindex 重算；
        # 未入账/草稿保持原状态不变。
        if was_posted:
            e["posted"] = False
            e.pop("postings", None)
        e["updated_at"] = now()
        e.setdefault("history", []).append({
            "at": now(), "user": editor, "action": "edit",
            "was_posted": was_posted, "old_values": old_values})
        save_entries(doc)
        return e, []
    return None, ["单据不存在"]


def delete_entry(entry_id: str, editor: str) -> tuple[bool, str]:
    """删除单据（含已入账单据）；删除后由过账引擎重建派生数据。"""
    doc = load_entries()
    for i, e in enumerate(doc["entries"]):
        if e["id"] == entry_id:
            was_posted = bool(e.get("posted"))
            doc["entries"].pop(i)
            doc.setdefault("deleted_log", []).append({
                "id": entry_id, "kind": e["kind"], "values": dict(e.get("values") or {}),
                "by": editor, "at": now(), "was_posted": was_posted})
            save_entries(doc)
            return True, "已删除" + ("（原已入账，关联数据将自动重算）" if was_posted else "")
    return False, "单据不存在"


def submit_entry(entry_id: str, submitter: str) -> tuple[dict | None, str]:
    doc = load_entries()
    for e in doc["entries"]:
        if e["id"] == entry_id:
            if e["status"] not in ("draft", "rejected"):
                return None, "仅草稿或已退回的单据可提交"
            if e.get("submitted_by") != submitter and e["status"] == "draft":
                return None, "只能提交自己创建的单据"
            e["status"] = "submitted"
            e["submitted_by"] = submitter
            e["submitted_at"] = now()
            e["updated_at"] = now()
            e.setdefault("history", []).append({"at": now(), "user": submitter, "action": "submit"})
            save_entries(doc)
            return e, ""
    return None, "单据不存在"


def confirm_entry(entry_id: str, reviewer: str, decision: str) -> tuple[dict | None, str]:
    """会计核对：通过 -> confirmed(待批准) 或 approved(直接入账)；退回 -> rejected。"""
    doc = load_entries()
    for e in doc["entries"]:
        if e["id"] != entry_id:
            continue
        if e["status"] != "submitted":
            return None, "仅待核对单据可核对"
        if e.get("submitted_by") == reviewer:
            return None, "不可核对自己提交的单据"
        if decision == "reject":
            e["status"] = "rejected"
        else:
            e["status"] = "confirmed" if e["approval_level"] == "dual" else "approved"
        e["confirmed_by"] = reviewer
        e["confirmed_at"] = now()
        e["updated_at"] = now()
        e.setdefault("history", []).append({"at": now(), "user": reviewer, "action": f"confirm_{decision}"})
        save_entries(doc)
        return e, ""
    return None, "单据不存在"


def approve_entry(entry_id: str, approver: str, decision: str) -> tuple[dict | None, str]:
    """独立批准人：通过 -> approved；退回 -> rejected。"""
    doc = load_entries()
    for e in doc["entries"]:
        if e["id"] != entry_id:
            continue
        if e["status"] != "confirmed":
            return None, "仅待批准单据可批准"
        if e.get("submitted_by") == approver or e.get("confirmed_by") == approver:
            return None, "不可批准自己发起或核对的单据"
        if decision == "reject":
            e["status"] = "rejected"
        else:
            e["status"] = "approved"
        e["approved_by"] = approver
        e["approved_at"] = now()
        e["updated_at"] = now()
        e.setdefault("history", []).append({"at": now(), "user": approver, "action": f"approve_{decision}"})
        save_entries(doc)
        return e, ""
    return None, "单据不存在"


def list_entries(kind: str | None = None, status: str | None = None,
                 submitted_by: str | None = None) -> list[dict]:
    items = load_entries()["entries"]
    if kind:
        items = [e for e in items if e["kind"] == kind]
    if status:
        items = [e for e in items if e["status"] == status]
    if submitted_by:
        items = [e for e in items if e.get("submitted_by") == submitted_by]
    return sorted(items, key=lambda e: e.get("created_at", ""), reverse=True)


def import_upload(kind: str, rows: list[dict], submitter: str, filename: str,
                  source: str = "上传文件") -> dict:
    """批量导入行：逐行校验，合法入库（出纳日记账类自动入账），非法列入 errors。"""
    created, errors, created_rows = [], [], []
    manifest = load_manifest()
    cn_by_key = {c["key"]: c["cn"] for c in manifest.get(kind, {}).get("columns", [])}
    for idx, raw in enumerate(rows, 1):
        # 把中文列名映射回 key
        values = {}
        for k, cn in cn_by_key.items():
            if cn in raw:
                values[k] = raw[cn]
            elif k in raw:
                values[k] = raw[k]
        entry, errs = create_entry(kind, values, submitter, source=source, filename=filename)
        if errs:
            errors.append({"row": idx, "errors": errs, "raw": raw})
        else:
            created.append(entry)
            created_rows.append(idx - 1)
    return {"kind": kind, "filename": filename, "source": source,
            "created": len(created), "failed": len(errors),
            "created_rows": created_rows, "errors": errors[:50], "entries": created}


def import_grid(kind: str, rows: list[dict], submitter: str) -> dict:
    """表格化批量录入：复用上传行校验，来源标记为表格录入。"""
    return import_upload(kind, rows, submitter, "表格录入", source="表格录入")
