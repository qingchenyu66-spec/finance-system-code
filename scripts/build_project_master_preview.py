#!/usr/bin/env python3
"""P0-1 预演（只读）：把 6 个数据源的项目名归一，生成「项目主数据待审清单」。

不写 config、不写 data，只产出 outputs/ 下的两份 CSV 供人工确认：
  outputs/P0项目主数据_待审清单.csv   —— 一个归一项目名一行，列出它命中了哪些源
  outputs/P0项目主数据_疑似误并.csv    —— 归一后同名、但原始名差异过大的，需人工裁决

用法：
  python3 scripts/build_project_master_preview.py
"""
from __future__ import annotations

import csv
import re
import sys
import unicodedata
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

STAGING = ROOT / "data" / "staging"
OUTPUTS = ROOT / "outputs"

# 会把「同一项目不同批次」误并的尾部标记，归一前先剥掉
TAIL_NOISE = re.compile(r"(第[一二三四五六七八九十\d]+期|第[一二三四五六七八九十\d]+周期|\d+期)$")


def clean(v) -> str:
    return "" if v is None else str(v).strip()


def norm(v: str) -> str:
    s = clean(v).split("|")[0]
    s = unicodedata.normalize("NFKC", s).lower()
    s = re.sub(r"[（(].*?[)）]", "", s)          # 去括注
    s = TAIL_NOISE.sub("", s)                    # 去「第二期/第3周期」
    s = re.sub(r"[\s\u3000]+", "", s)
    s = re.sub(r"[，,。.、·\-—_/\\]+", "", s)
    s = re.sub(r"(项目|代运营|年度|20\d{2}年?)$", "", s)
    return s


def rows(name: str) -> list[dict]:
    p = STAGING / name
    if not p.exists():
        return []
    with p.open(encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def first(d: dict, *keys) -> str:
    for k in keys:
        if clean(d.get(k)):
            return clean(d.get(k))
    return ""


SOURCES = {
    "销售合同": ("crm_sales_contract.csv",
                lambda r: first(r, "c__xuqiuquerendanhulianwang.c__xiangmumingcheng", "orderName")),
    "媒体合同": ("crm_media_contract.csv",
                lambda r: first(r, "c__xiangmumingcheng", "c__hulianwangxiangmumingcheng")),
    "媒体付款": ("crm_media_payment.csv",
                lambda r: first(r, "c__xiangmumingcheng", "c__xiangmumingchenghulianwang")),
    "费用": ("crm_expense.csv", lambda r: first(r, "c__xiangmuhulianwang", "c__xiangmuhuwai")),
    "回款计划": ("crm_return_plan.csv", lambda r: first(r, "orderId")),
    "回款记录": ("crm_return_record.csv", lambda r: first(r, "orderId")),
    "线下大表": ("contract.csv", lambda r: first(r, "project_name")),
}

BIZ_KEYS = ("机场", "户外", "高铁", "电梯", "社区", "大牌", "灯箱", "道闸", "地铁", "公交", "刷屏", "公交")
FORCE_OUTDOOR = ("精神堡垒", "玻璃贴")


def biz_of(name: str) -> str:
    if any(k in name for k in FORCE_OUTDOOR):
        return "户外"
    if "geo" in name.lower() or "ai" in name.lower():
        return "AI"
    if any(k in name for k in BIZ_KEYS):
        return "户外"
    if "公众号" in name or "视频号" in name or "小红书" in name or "抖音" in name or "微博" in name:
        return "线上"
    return "待定"


def main() -> None:
    groups: dict[str, dict] = defaultdict(
        lambda: {"raw": set(), "src": defaultdict(int), "amount": 0.0, "occur": 0})

    for label, (fname, pick) in SOURCES.items():
        for r in rows(fname):
            raw = pick(r)
            if not raw or raw.startswith("（"):
                continue
            k = norm(raw)
            if not k:
                continue
            g = groups[k]
            g["raw"].add(raw.split("|")[0])
            g["src"][label] += 1
            g["occur"] += 1
            for amt_col in ("total", "c__hetongzonge", "c__benciyingfujine",
                            "c__baoxiaojine", "predictReceivedMoney", "receivable"):
                v = clean(r.get(amt_col)).replace(",", "").replace("¥", "")
                if v:
                    try:
                        g["amount"] += float(v)
                    except ValueError:
                        pass
                    break

    OUTPUTS.mkdir(parents=True, exist_ok=True)
    main_path = OUTPUTS / "P0项目主数据_待审清单.csv"
    with main_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["归一项目名", "建议业务线", "命中的源", "源命中次数", "记录数",
                    "涉及金额(粗)", "原始名个数", "原始名"])
        for k in sorted(groups, key=lambda x: -groups[x]["occur"]):
            g = groups[k]
            raws = sorted(g["raw"])
            w.writerow([k, biz_of(k), "、".join(sorted(g["src"])) , sum(g["src"].values()),
                        g["occur"], f"{g['amount']:.2f}", len(raws), " | ".join(raws[:8])])

    sus_path = OUTPUTS / "P0项目主数据_疑似误并.csv"
    with sus_path.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["归一项目名", "原始名个数", "原始名", "风险说明"])
        for k, g in groups.items():
            raws = sorted(g["raw"])
            if len(raws) <= 1:
                continue
            # 风险一：原始名长度差太大；风险二：只剩很短的名字（可能被剥过头）
            longest, shortest = max(raws, key=len), min(raws, key=len)
            if len(k) <= 3 or len(longest) - len(shortest) >= 12:
                w.writerow([k, len(raws), " | ".join(raws),
                            f"长度差 {len(longest)-len(shortest)}，归一后仅 {len(k)} 字，需人工确认是否同一项目"])

    total_raw = sum(len(g["raw"]) for g in groups.values())
    multi = [k for k, g in groups.items() if len(g["src"]) >= 2]
    print(f"原始项目名 {total_raw} 个 → 归一后 {len(groups)} 个")
    print(f"跨 2 个以上数据源命中的项目：{len(multi)} 个（这些才是真正被串起来的）")
    print(f"业务线分布：" + str({b: sum(1 for k in groups if biz_of(k) == b)
                                for b in ('户外', '线上', 'AI', '待定')}))
    print(f"\n待审清单：{main_path.relative_to(ROOT)}")
    print(f"疑似误并：{sus_path.relative_to(ROOT)}")
    print("\n跨源命中 Top 15：")
    for k in sorted(multi, key=lambda x: -len(groups[x]["src"]))[:15]:
        g = groups[k]
        print(f"  {k[:34]:<36} {len(g['src'])}源 {sum(g['src'].values()):>5}次  {g['amount']:>14,.0f}")


if __name__ == "__main__":
    main()
