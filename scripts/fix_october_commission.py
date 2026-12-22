#!/usr/bin/env python3
"""修正 2026-10 销售提成绩效取数：改取当月「员工提成绩效确认表」，不再取全年阶梯累计表。

错误原因：import_workflow 的 import_commission_legacy() 对户外表优先匹配 sheet 名含
「阶梯提成计算」的工作表，该表是 2026 全年累计（合同额 156 万等），
被误当作 10 月当月数写入；且该文件只取一个 sheet，AI/线上确认表当月数未导入。

正确口径（用户 2026-12-04 指出的错误）：
  - 户外 / AI：取「员工提成绩效确认表」的“提成”区块（第 8–11 列：
    合同金额、成本金额、毛利润、实发提成），绩效工资取第 7 列。
  - 线上：取「汇总」sheet（绩效、提成、奖金、合计），与 1–9 月线上口径一致。
  - 只替换 2026-10 的行，1–9 月与全年阶梯表原始文件不动。

读取逻辑已抽到 commission_source.py，供常规导入器复用，防止再次导入回退。
"""
from __future__ import annotations

import csv
import shutil
from datetime import datetime
from pathlib import Path

from commission_source import COMM_FIELDS, read_confirmation

ROOT = Path(__file__).resolve().parents[1]
STAGING = ROOT / "data" / "staging"
SOURCE = Path("/Users/aidiya/Desktop/工作流")
PERIOD = "2026-10"
FILES = {
    "户外": "5、户外2026年10月份提成绩效明细确认表.xlsx",
    "AI": "5、AI2026年10月份提成绩效明细确认表 (1).xlsx",
    "线上": "5、线上2026年10月份提成绩效明细确认表 (3).xlsx",
}


def main() -> int:
    target = STAGING / "commission_legacy.csv"
    with target.open(encoding="utf-8-sig", newline="") as fh:
        all_rows = list(csv.DictReader(fh))

    new_rows = read_confirmation(SOURCE, PERIOD, FILES)
    for biz in ("户外", "AI", "线上"):
        print(f"{biz}: {sum(1 for r in new_rows if r['biz_line'] == biz)} 人")
    if not new_rows:
        raise SystemExit("未读到任何 10 月确认表数据，已中止（未改动任何文件）")

    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup = STAGING / f"_backup_commission_legacy.csv.{ts}_oct_fix"
    shutil.copy2(target, backup)
    kept = [r for r in all_rows if r.get("period") != PERIOD and "2026年10月" not in r.get("source_ref", "")]
    final = kept + new_rows
    with target.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=COMM_FIELDS, extrasaction="ignore")
        w.writeheader()
        w.writerows(final)
    print(f"已写入 {target}：原 {len(all_rows)} 行 -> 现 {len(final)} 行（10 月 {len(new_rows)} 行）")
    print("备份：" + backup.name)
    for r in new_rows:
        print(f"  {r['biz_line']} {r['sales']}: 合同 {r['contract_amount']} 成本 {r['cost_amount']} "
              f"毛利 {r['gross_profit']} 绩效 {r['perf_pay']} 提成 {r['comm_actual']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
