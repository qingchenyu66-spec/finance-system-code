"""考勤特殊口径覆盖：只在生效层改值，原始 staging 数据保持不变。

配置见 config/attendance_overrides.json。每条覆盖必须含原因、确认人、原始值。
调用方需在界面标注 _override_tag，避免把覆盖值误认为钉钉原始打卡。
"""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "attendance_overrides.json"


def text(v) -> str:
    return "" if v is None else str(v).strip()


def load() -> dict:
    try:
        return json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"overrides": []}


def find(name: str, period: str) -> dict | None:
    """按姓名 + 期间查找特殊口径；姓名做简单空白归一化。"""
    key = text(name)
    for item in load().get("overrides") or []:
        if text(item.get("name")) == key and text(item.get("period")) == text(period):
            return item
    return None


def apply(rows: list[dict], period: str) -> list[dict]:
    """复制行并应用覆盖；附加 _override_tag / _override_reason / _override_original。

    不修改传入的原字典，原始 CSV 与草稿均不受影响。
    """
    out = []
    for row in rows or []:
        item = dict(row)
        rule = find(item.get("name"), period)
        if rule:
            for field, value in (rule.get("fields") or {}).items():
                item[field] = value
            item["_override_tag"] = rule.get("display_tag") or "特殊口径"
            item["_override_reason"] = rule.get("reason") or ""
            item["_override_confirmed_by"] = rule.get("confirmed_by") or ""
            item["_override_original"] = rule.get("original") or {}
        out.append(item)
    return out


def summary(period: str) -> list[dict]:
    """返回某期间的全部特殊口径，供界面提示。"""
    return [o for o in load().get("overrides") or [] if text(o.get("period")) == text(period)]
