#!/usr/bin/env python3
"""把钉钉管理后台导出的月度考勤 Excel 转成系统标准考勤 CSV。

背景：钉钉列值接口 getcolumnval 与打卡明细接口 attendance/list、listRecord
均受服务端「半年以前数据禁止查询」限制（850015 / 850002），1–4 月只能由
管理员在后台导出。本脚本承接导出文件，生成与 API 同步同格式的 staging CSV。

设计原则：
- 只读源文件，不改原始导出文件；输出写 data/staging/，不覆盖正式考勤。
- 表头自动探测 + 中文别名映射；识别不了的列留空并明确列出，不猜数。
- 应出勤天数按期间取 config/dingtalk.json 的统一法定工作日；导出表里的
  「应出勤天数」存为 person_required_days（个人排班参考值）。
- 默认 dry-run 只预览，加 --write 才落盘；已有目标文件需 --force 才覆盖。

用法示例：
  python3 scripts/import_dingtalk_export.py ~/Desktop/工作流/1月考勤.xlsx 2026-01
  python3 scripts/import_dingtalk_export.py <文件> 2026-01 --write --force
  python3 scripts/import_dingtalk_export.py <文件> 2026-01 --sheet 月度汇总 --header-row 2
  python3 scripts/import_dingtalk_export.py <文件> 2026-01 --map '{"actual_days":"实际出勤天数"}'
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from sync_dingtalk import HEADER, required_workday, load_config, num  # noqa: E402

STAGING = ROOT / "data" / "staging"

# 系统字段 -> 钉钉后台导出表常见中文列名（按优先级排列）
ALIASES: dict[str, tuple[str, ...]] = {
    "name": ("姓名", "员工姓名", "名字", "人员姓名"),
    "dept": ("部门", "所属部门", "部门名称", "组织架构"),
    "emp_no": ("工号", "员工工号", "员工编号", "人员编号"),
    "dingtalk_userid": ("userid", "用户id", "钉钉id", "员工id", "人员id", "钉钉userid"),
    "person_required_days": ("应出勤天数", "应出勤", "排班应出勤", "应出勤工日", "应出勤日"),
    "actual_days": ("出勤天数", "实际出勤天数", "实际出勤", "出勤", "实到天数"),
    "late_times": ("迟到次数", "迟到"),
    "late_minutes": ("迟到时长", "迟到分钟", "迟到分钟数", "迟到时间"),
    "severe_late_times": ("严重迟到次数", "严重迟到"),
    "early_leave_times": ("早退次数", "早退"),
    "missing_morning": ("上班缺卡次数", "上班缺卡", "上午缺卡", "上班未打卡"),
    "missing_evening": ("下班缺卡次数", "下班缺卡", "下午缺卡", "下班未打卡"),
    "absent_days": ("旷工天数", "旷工", "旷工(天)"),
    "personal_leave": ("事假(天)", "事假天数", "事假", "事假（天）"),
    "sick_leave": ("病假(天)", "病假天数", "病假", "病假（天）"),
    "annual_leave": ("年假(天)", "年假天数", "年假", "年假（天）"),
    "overtime_workday": ("工作日加班", "工作日加班时长", "工作日加班(小时)"),
    "overtime_weekend": ("休息日加班", "周末加班", "休息日加班时长", "休息日加班(小时)"),
    "overtime_holiday": ("节假日加班", "法定节假日加班", "节假日加班时长"),
}
# 导出表里的「其它假/其他假」不自动映射到丧假，避免把普通假种当成特殊口径。
AMBIGUOUS = ("其它假", "其他假", "其他假期", "其它假期", "丧假")

SKIP_FIRST_CELL = ("合计", "总计", "小计", "合计：", "总计：", "总计人数")
ID_FIELDS = ("name", "dept", "emp_no", "dingtalk_userid")


def norm(v) -> str:
    """列名归一化：去空白、全角括号、冒号、换行。"""
    if v is None:
        return ""
    s = str(v).strip().lower()
    s = s.replace("（", "(").replace("）", ")").replace("：", ":")
    return re.sub(r"\s+", "", s)


def detect_header(ws, max_scan: int = 15) -> tuple[int, list[str]]:
    """在前若干行里找表头行：需同时出现姓名类列和出勤类列。

    钉钉后台原生导出文件的 dimension 元数据常写成 1×1，导致 max_row 失真；
    这里主动 reset_dimensions() 后逐行读，兼容这类文件。
    """
    try:
        ws.reset_dimensions()
    except (AttributeError, TypeError):
        pass
    for r, row in enumerate(ws.iter_rows(min_row=1, max_row=max_scan, values_only=True), 1):
        cells = [norm(c) for c in row]
        has_name = any(any(a in c for a in ALIASES["name"]) for c in cells if c)
        has_att = any(
            any(a in c for a in ALIASES["actual_days"]) for c in cells if c
        )
        if has_name and has_att:
            return r, cells
    return 0, []


def build_mapping(headers: list[str], override: dict[str, str]) -> tuple[dict[str, int], list[str], list[str]]:
    """返回 字段->列下标、未识别列、歧义列。"""
    idx_map: dict[str, int] = {}
    used: set[int] = set()
    # 手动映射优先
    for field, alias in override.items():
        if field not in ALIASES:
            raise RuntimeError(f"--map 中的未知字段：{field}")
        hit = next((i for i, h in enumerate(headers) if h == norm(alias)), None)
        if hit is None:
            raise RuntimeError(f"--map 指定的列名未找到：{field} -> {alias}")
        idx_map[field] = hit
        used.add(hit)
    for field, aliases in ALIASES.items():
        if field in idx_map:
            continue
        hit = None
        for i, h in enumerate(headers):
            if i in used or not h:
                continue
            for a in aliases:
                if h == a or h.startswith(a + ":") or (a in h and len(a) >= 3):
                    hit = i
                    break
            if hit is not None:
                break
        if hit is not None:
            idx_map[field] = hit
            used.add(hit)
    unknown = [h for i, h in enumerate(headers) if h and i not in used]
    ambiguous = [h for h in unknown if any(x in h for x in AMBIGUOUS)]
    return idx_map, unknown, ambiguous


def cell_value(v, field: str):
    if field in ID_FIELDS:
        return "" if v is None else str(v).strip()
    return num(v)


def convert(path: Path, period: str, sheet: str | None, header_row: int | None,
            override: dict[str, str]) -> tuple[list[dict], dict]:
    from openpyxl import load_workbook

    cfg = load_config()
    unified = required_workday(cfg, period)
    if unified is None:
        raise RuntimeError(
            f"config/dingtalk.json 的 required_workdays.months 未登记 {period}，禁止猜测应出勤天数"
        )
    wb = load_workbook(path, read_only=True, data_only=True)
    if sheet:
        ws = wb[sheet]
    else:
        # 钉钉原生导出第一个 sheet 常是「打卡时间」明细，优先选「月度汇总」
        preferred = next((s for s in wb.sheetnames if "月度汇总" in s), None)
        ws = wb[preferred] if preferred else wb[wb.sheetnames[0]]
    # 钉钉原生导出 dimension 可能为 1×1，重置后逐行读取才完整
    try:
        ws.reset_dimensions()
    except (AttributeError, TypeError):
        pass
    if header_row:
        hr = header_row
        headers = [norm(c) for c in next(
            ws.iter_rows(min_row=hr, max_row=hr, values_only=True)
        )]
    else:
        hr, headers = detect_header(ws)
        if not hr:
            wb.close()
            raise RuntimeError("未能自动识别表头行，请用 --header-row 指定（从 1 开始）")
    idx_map, unknown, ambiguous = build_mapping(headers, override)
    missing = [f for f in ("name", "actual_days") if f not in idx_map]
    if missing:
        wb.close()
        raise RuntimeError("缺少必要列：" + "、".join(missing) + f"；识别到的表头：{headers}")

    rows: list[dict] = []
    for r, values in enumerate(ws.iter_rows(min_row=hr + 1, values_only=True), hr + 1):
        if not values:
            continue
        first = str(values[idx_map["name"]]).strip() if idx_map["name"] < len(values) else ""
        if not first or first == "None" or first in SKIP_FIRST_CELL:
            continue
        # 姓名带「(离职)」后缀时保留姓名主体，状态由人员台账判断
        first = re.sub(r"[（(](?:离职|已离职|待离职)[）)]\s*$", "", first).strip()
        if not first:
            continue
        item = {k: "" for k in HEADER}
        item["source_ref"] = f"{path.name}::{ws.title}!A{r}"
        for field, col in idx_map.items():
            raw = values[col] if col < len(values) else ""
            if field == "name":
                raw = first
            item[field] = cell_value(raw, field)
        item["attendance_days"] = unified  # 应出勤：全公司统一，不用导出表的个人排班值
        rows.append(item)
    wb.close()
    report = {
        "源文件": str(path),
        "工作表": ws.title,
        "表头行": hr,
        "期间": period,
        "统一应出勤天数": unified,
        "人数": len(rows),
        "列映射": {f: headers[i] for f, i in idx_map.items()},
        "未识别列": unknown,
        "需人工确认的假种列": ambiguous,
    }
    return rows, report


def main() -> int:
    ap = argparse.ArgumentParser(description="钉钉后台导出考勤 Excel -> 系统标准 CSV")
    ap.add_argument("file", help="导出的 Excel 文件路径（.xlsx）")
    ap.add_argument("period", help="期间，格式 YYYY-MM，例如 2026-01")
    ap.add_argument("--sheet", help="工作表名，默认第一个")
    ap.add_argument("--header-row", type=int, help="表头所在行号（从 1 开始），默认自动探测")
    ap.add_argument("--map", help='手动列映射 JSON，例如 \'{"actual_days":"实际出勤天数"}\'')
    ap.add_argument("--write", action="store_true", help="实际写入 CSV；默认只预览")
    ap.add_argument("--force", action="store_true", help="覆盖已存在的目标 CSV")
    args = ap.parse_args()

    if not re.fullmatch(r"\d{4}-\d{2}", args.period):
        raise SystemExit("期间格式应为 YYYY-MM，例如 2026-01")
    path = Path(args.file).expanduser().resolve()
    if not path.exists():
        raise SystemExit(f"文件不存在：{path}")
    if path.suffix.lower() not in (".xlsx", ".xlsm"):
        raise SystemExit("只支持 .xlsx / .xlsm；旧版 .xls 请先用 Excel 另存为 .xlsx")
    override = json.loads(args.map) if args.map else {}

    rows, report = convert(path, args.period, args.sheet, args.header_row, override)
    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"\n前 3 行预览：")
    for r in rows[:3]:
        print("  ", {k: r[k] for k in ("name", "dept", "attendance_days",
                                     "person_required_days", "actual_days",
                                     "late_times", "absent_days")})

    target = STAGING / f"dingtalk_api_{args.period}.csv"
    if not args.write:
        print(f"\n[dry-run] 未写文件。确认无误后加 --write 写入：{target}")
        return 0
    if target.exists() and not args.force:
        raise SystemExit(f"目标文件已存在，未覆盖：{target}（确认后加 --force）")
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=HEADER)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in HEADER})
    print(f"\n已写入 {len(rows)} 行 -> {target}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
