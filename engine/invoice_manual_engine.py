#!/usr/bin/env python3
"""出纳发票手工补录 / 修改（轻量本地留痕）。

用途：CRM 里没有的发票（如申请页面未走标准流程）或抓取错误需要手工修正的发票。

2026-12-10 规则调整（用户拍板）：
  - 同一发票号允许多行登记，不再按发票号自动覆盖；
  - 每行用「记录ID」唯一标识，修改/删除都按记录ID精确操作；
  - 「关联CRM记录」非空时，表示该行覆盖某一条 CRM 发票记录；删除后恢复 CRM 原值；
  - 「关联CRM记录」为空时，表示纯手工新增行，可与其他行同号。

所有变更写入 data/drafts/invoice_manual_log.csv 留痕。
"""
from __future__ import annotations

import csv
import json
import shutil
import uuid
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DRAFTS = ROOT / "data" / "drafts"
DATA = DRAFTS / "invoice_manual.csv"
LOG = DRAFTS / "invoice_manual_log.csv"

VISIBLE_FIELDS = ["财务实际开票日期", "开票公司", "客户开票公司", "开票类型", "开票内容",
                  "发票号", "销售金额", "税额", "价税合计", "领票销售名称"]
META_FIELDS = ["记录ID", "关联CRM记录"]
FIELDS = VISIBLE_FIELDS + META_FIELDS


def _write(rows: list[dict]) -> None:
    DRAFTS.mkdir(parents=True, exist_ok=True)
    with DATA.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)


def _normalize(rows: list[dict]) -> tuple[list[dict], bool]:
    """兼容旧文件：补齐记录ID；旧数据没有关联CRM记录时视为纯手工行。"""
    changed = False
    for r in rows:
        if not str(r.get("记录ID") or "").strip():
            r["记录ID"] = uuid.uuid4().hex
            changed = True
        r.setdefault("关联CRM记录", "")
    return rows, changed


def _load() -> list[dict]:
    if not DATA.exists():
        return []
    with DATA.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    rows, changed = _normalize(rows)
    if changed:
        _write(rows)
    return rows


AUDIT_FIELDS = ["at", "action", "user", "invoice", "record_id", "data"]


def _ensure_log_schema() -> None:
    """兼容旧审计日志（5列，无 record_id）：首次写入前迁移为6列并留备份。"""
    if not LOG.exists():
        return
    with LOG.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.reader(fh))
    if not rows or rows[0] == AUDIT_FIELDS:
        return
    backup = LOG.with_name(LOG.name + ".bak")
    if not backup.exists():
        shutil.copy2(LOG, backup)
    migrated = []
    for row in rows[1:]:
        if len(row) == len(AUDIT_FIELDS):
            migrated.append(row)
        elif len(row) == 5:
            at, action, user, invoice, data = row
            record_id = ""
            try:
                record_id = str(json.loads(data).get("记录ID") or "")
            except (ValueError, AttributeError):
                pass
            migrated.append([at, action, user, invoice, record_id, data])
        else:
            migrated.append(row + [""] * (len(AUDIT_FIELDS) - len(row)))
    tmp = LOG.with_name(LOG.name + ".tmp")
    with tmp.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(AUDIT_FIELDS)
        w.writerows(migrated)
    tmp.replace(LOG)


def _audit(action: str, row: dict, user: str) -> None:
    DRAFTS.mkdir(parents=True, exist_ok=True)
    _ensure_log_schema()
    exists = LOG.exists()
    with LOG.open("a", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=AUDIT_FIELDS)
        if not exists:
            w.writeheader()
        w.writerow({"at": datetime.now().isoformat(timespec="seconds"), "action": action,
                    "user": user or "", "invoice": row.get("发票号", ""),
                    "record_id": row.get("记录ID", ""),
                    "data": json.dumps(row, ensure_ascii=False)})


def list_manual() -> list[dict]:
    return _load()


def save_manual(row: dict, user: str) -> tuple[bool, str]:
    """新增或按记录ID修改一条手工发票；同发票号不清除、不覆盖。"""
    clean = {k: str(row.get(k) or "").strip() for k in FIELDS}
    if not clean["发票号"]:
        return False, "发票号不能为空"
    if not clean["财务实际开票日期"]:
        return False, "财务实际开票日期不能为空"

    rows = _load()
    record_id = clean["记录ID"]
    target = clean["关联CRM记录"]

    if record_id:
        idx = next((i for i, r in enumerate(rows) if r.get("记录ID") == record_id), None)
        if idx is None:
            return False, "未找到要修改的手工记录，请刷新后重试"
        clean["记录ID"] = record_id
        rows[idx] = clean
        action = "update"
    elif target:
        # 一条 CRM 记录只保留一条覆盖记录：同目标再次保存时更新原覆盖行
        idx = next((i for i, r in enumerate(rows) if r.get("关联CRM记录") == target), None)
        if idx is not None:
            clean["记录ID"] = rows[idx]["记录ID"]
            rows[idx] = clean
            action = "update"
        else:
            clean["记录ID"] = uuid.uuid4().hex
            rows.append(clean)
            action = "create"
    else:
        # 纯手工新增：永远追加，同发票号、同金额均允许
        clean["记录ID"] = uuid.uuid4().hex
        rows.append(clean)
        action = "create"

    rows.sort(key=lambda x: (x.get("财务实际开票日期", ""), x.get("发票号", ""),
                             x.get("记录ID", "")))
    _write(rows)
    _audit(action, clean, user)
    return True, "已保存"


def delete_manual(key: str, user: str) -> bool:
    """按记录ID删除；兼容旧调用：仅当该发票号只有一条时允许按发票号删除。"""
    key = str(key or "").strip()
    if not key:
        return False
    rows = _load()
    keep = [r for r in rows if r.get("记录ID") != key]
    if len(keep) == len(rows):
        matches = [r for r in rows if r.get("发票号") == key]
        if len(matches) != 1:
            return False
        target = matches[0]
        keep = [r for r in rows if r is not target]
    else:
        target = next(r for r in rows if r.get("记录ID") == key)
    _write(keep)
    _audit("delete", target, user)
    return True
