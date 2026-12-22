#!/usr/bin/env python3
"""钉钉考勤同步器：excel（签字汇总导入）/ api（钉钉开放平台）双模式。

凭证只从环境变量读取，不落盘；所有数据只写入 staging，不回写钉钉。
api 模式按用户 × 月份拉取报表列值（按天值求和），事假/病假/年假因列无 ID
且请假接口需额外权限，暂沿用签字版 Excel 值并在日志中留痕。
api 模式默认写 att_dingtalk_api.csv 并出差异报告，只有显式 --apply 才覆盖
正式 att_dingtalk.csv，避免未经人工确认就替换财务口径数据。
"""
from __future__ import annotations

import calendar
import csv
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
from engine.employee_filter import active_rows, canonical_name  # noqa: E402

CONFIG = ROOT / "config" / "dingtalk.json"
STAGING = ROOT / "data" / "staging"
WORKFLOW = Path("/Users/aidiya/Desktop/工作流")
LOG = STAGING / "dingtalk_sync_log.json"
OFFICIAL_CSV = STAGING / "att_dingtalk.csv"
API_CSV = STAGING / "att_dingtalk_api.csv"
COMPARE_JSON = STAGING / "dingtalk_api_compare.json"
ROSTER_JSON = STAGING / "dingtalk_roster.json"
HISTORY_REPORT = STAGING / "dingtalk_history_report.json"
HEADER = ["source_ref", "name", "dept", "emp_no", "dingtalk_userid", "attendance_days",
          "person_required_days", "actual_days", "late_times", "late_minutes", "severe_late_times",
          "early_leave_times", "missing_morning", "missing_evening", "absent_days", "personal_leave",
          "sick_leave", "annual_leave", "bereavement_leave", "overtime_workday", "overtime_weekend",
          "overtime_holiday"]


def write_compare(period: str, extra: dict) -> str:
    """按期间留档对比报告，避免本月同步覆盖历史月份的已签认差异。"""
    def dump(path: Path, payload: dict):
        path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    try:
        previous = json.loads(COMPARE_JSON.read_text(encoding="utf-8")) if COMPARE_JSON.exists() else {}
    except (OSError, ValueError):
        previous = {}
    previous_period = previous.get("period")
    if previous_period and previous_period != period:
        old_snapshot = STAGING / f"dingtalk_api_compare_{previous_period}.json"
        if not old_snapshot.exists():
            dump(old_snapshot, previous)
    payload = {"generated_at": datetime.now().isoformat(timespec="seconds"),
               "period": period, **extra}
    dump(COMPARE_JSON, payload)
    dump(STAGING / f"dingtalk_api_compare_{period}.json", payload)
    return str(COMPARE_JSON.relative_to(ROOT))


def required_workday(cfg: dict, period: str):
    """按期间取全公司统一的应出勤工作日数；未登记的月份返回 None（禁止猜测）。"""
    months = (cfg.get("required_workdays") or {}).get("months") or {}
    return months.get(period)


def load_config() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def num(v):
    if v in (None, "", "-"):
        return ""
    try:
        f = float(v)
        return int(f) if f.is_integer() else round(f, 2)
    except (TypeError, ValueError):
        return v


def to_float(v) -> float | None:
    """把单元格值转成浮点数；空值/非数字返回 None。"""
    if v in (None, "", "-"):
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def text(v) -> str:
    if v is None:
        return ""
    if isinstance(v, str):
        return v.strip()
    return str(v)


def write_csv(rows: list[dict], path: Path | None = None) -> int:
    """写 CSV；是否纳入离职当月人员由调用方按期过滤，此处不做二次剔除。"""
    target = path or OFFICIAL_CSV
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8-sig", newline="") as fh:
        w = csv.DictWriter(fh, fieldnames=HEADER)
        w.writeheader()
        for r in rows:
            w.writerow({k: r.get(k, "") for k in HEADER})
    return len(rows)


def register_history_period(period: str, rows: list[dict], meta: dict,
                            status: str = "pending_confirm") -> dict:
    """把抓到的月份登记进「钉钉同步-期间」下拉（2026-12-15 修复）。

    根因：api 模式只写 att_dingtalk_api.csv（当月通用文件），从不写
    dingtalk_api_<period>.csv，也不更新 dingtalk_history_report.json，
    所以即使周一定时任务成功，页面「期间」下拉也永远停在 12-02 导入的 1–11 月。
    这里是补漏：按月落盘 + 登记索引。已签认（status=ok）的月份绝不覆盖。
    """
    hist = {}
    if HISTORY_REPORT.exists():
        try:
            hist = json.loads(HISTORY_REPORT.read_text(encoding="utf-8"))
        except ValueError:
            hist = {}
    months = hist.setdefault("months", {})
    old = months.get(period) or {}
    if old.get("status") == "ok":
        # 已签认月份是财务口径，API 重抓不能覆盖
        return {"written": 0, "reason": "已签认月份不覆盖"}

    target = STAGING / f"dingtalk_api_{period}.csv"
    written = write_csv(rows, target)
    months[period] = {
        "status": status, "rows": written, "file": target.name,
        "query_window": meta.get("query_window", {}),
        "api_errors": meta.get("api_errors", []),
        "leave_warnings": meta.get("leave_warnings", []),
        "abnormal_rows": {},
        "source": "钉钉 API 定时抓取（待财务签认；签字确认前不作为算薪依据）",
        "generated_at": datetime.now().isoformat(timespec="seconds"),
    }
    hist.setdefault("year", period[:4])
    hist["note"] = ("5 月起由钉钉 API 抓取；1–4 月因接口半年限制由管理后台导出 Excel 离线导入。"
                    "标记为 pending_confirm 的月份为 API 抓取待签认，不作为算薪依据。")
    HISTORY_REPORT.write_text(json.dumps(hist, ensure_ascii=False, indent=2), encoding="utf-8")
    return {"written": written, "file": str(target.relative_to(ROOT))}


def read_roster_rows(period: str | None = None) -> list[dict]:
    """读取钉钉智能人事动态名单中的新员工（签字版没有的人）。

    名单由 scripts/sync_dingtalk_roster.py 生成；未生成时返回空列表，
    保持旧行为但会在同步日志中提示，避免静默漏人。
    """
    if not ROSTER_JSON.exists():
        return []
    try:
        payload = json.loads(ROSTER_JSON.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return []
    known_ids = set()
    if OFFICIAL_CSV.exists():
        with OFFICIAL_CSV.open(encoding="utf-8-sig", newline="") as fh:
            known_ids = {text(r.get("dingtalk_userid"))
                         for r in csv.DictReader(fh) if text(r.get("dingtalk_userid"))}
    out: list[dict] = []
    for emp in payload.get("employees") or []:
        uid = text(emp.get("dingtalk_userid"))
        if not uid or uid in known_ids or not text(emp.get("name")):
            continue
        join_month = text(emp.get("join_month"))
        if period and join_month and period < join_month:
            continue  # 入职前的月份不查询，避免伪造历史考勤
        item = {k: "" for k in HEADER}
        item.update({
            "source_ref": text(emp.get("source_ref")) or f"钉钉智能人事::{uid}",
            "name": text(emp.get("name")),
            "dept": text(emp.get("dept")),
            "emp_no": text(emp.get("emp_no")),
            "dingtalk_userid": uid,
            "join_month": join_month,
            "roster_join_date": text(emp.get("join_date")),
        })
        out.append(item)
    return out


def merge_roster(rows: list[dict], period: str | None = None) -> list[dict]:
    """合并签字版名单与钉钉动态名单，按 userId 去重（签字版优先）。"""
    merged = [dict(r) for r in rows]
    seen = {text(r.get("dingtalk_userid")) for r in merged if text(r.get("dingtalk_userid"))}
    seen_names = {canonical_name(r.get("name")) for r in merged if text(r.get("name"))}
    for extra in read_roster_rows(period):
        uid = text(extra.get("dingtalk_userid"))
        nm = canonical_name(extra.get("name"))
        if (uid and uid in seen) or (nm and nm in seen_names):
            continue
        merged.append(extra)
        if uid:
            seen.add(uid)
        if nm:
            seen_names.add(nm)
    return merged


def read_official_rows(period: str | None = None) -> list[dict]:
    """读取签字版 staging + 钉钉动态新员工，按月份纳入在职/离职当月人员。"""
    if not OFFICIAL_CSV.exists():
        raise RuntimeError(f"缺少人员名单来源：{OFFICIAL_CSV}；请先以 excel 模式同步")
    with OFFICIAL_CSV.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    rows = merge_roster(active_rows(rows, period), period)
    if not rows:
        raise RuntimeError(f"在职人员名单为空：{OFFICIAL_CSV}")
    return rows


def read_full_rows(period: str | None = None) -> list[dict]:
    """读取完整人员名单（含离职人员与动态新员工），用于钉钉原始抓取留档。"""
    if not OFFICIAL_CSV.exists():
        raise RuntimeError(f"缺少人员名单来源：{OFFICIAL_CSV}；请先以 excel 模式同步")
    with OFFICIAL_CSV.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    if not rows:
        raise RuntimeError(f"人员名单为空：{OFFICIAL_CSV}")
    return merge_roster(rows, period)


def quality_check(rows: list[dict], cfg: dict) -> dict:
    qc = cfg.get("data_quality", {})
    warnings: list[str] = []
    errors: list[str] = []
    seen = set()
    required = [k for k, v in cfg["field_mapping"].items() if v.get("required")]
    for i, r in enumerate(rows, 1):
        for k in required:
            if not text(r.get(k)):
                msg = f"第{i}行 {text(r.get('name')) or '未知'} 缺少必填字段 {k}"
                (errors if qc.get("check_required_fields") else warnings).append(msg)
        for k, meta in cfg["field_mapping"].items():
            if meta.get("warn_if_empty") and not text(r.get(k)):
                warnings.append(f"第{i}行 {text(r.get('name')) or '未知'} {k} 为空，需人工核对")
        uid = text(r.get("dingtalk_userid"))
        if qc.get("check_duplicate_userid") and uid and uid in seen:
            warnings.append(f"第{i}行 userId 重复：{uid}")
        if uid:
            seen.add(uid)
    return {"errors": errors, "warnings": warnings,
            "row_count": len(rows), "unique_userid": len(seen)}


def save_log(log: dict) -> None:
    STAGING.mkdir(parents=True, exist_ok=True)
    LOG.write_text(json.dumps(log, ensure_ascii=False, indent=2), encoding="utf-8")


def sync_excel(cfg: dict) -> dict:
    spec = cfg["modes"]["excel"]
    path = WORKFLOW / spec["source_file"]
    if not path.exists():
        raise RuntimeError(f"源文件不存在：{path}")
    from openpyxl import load_workbook
    from openpyxl.utils import get_column_letter
    wb = load_workbook(path, read_only=True, data_only=True)
    if spec["sheet"] not in wb.sheetnames:
        raise RuntimeError(f"工作表不存在：{spec['sheet']}；可用：{wb.sheetnames}")
    ws = wb[spec["sheet"]]
    mapping = cfg["field_mapping"]
    max_col = max(v["excel_col"] for v in mapping.values())
    max_col_letter = spec.get("source_ref_end_col") or get_column_letter(max_col)
    rows = []
    for r, values in enumerate(ws.iter_rows(min_row=spec["data_start_row"],
                                            max_col=max_col,
                                            values_only=True), spec["data_start_row"]):
        if not values or not values[0]:
            continue
        item = {"source_ref": f"{spec['source_file']}::{spec['sheet']}!A{r}:{max_col_letter}{r}"}
        for field, meta in mapping.items():
            excel_col = int(meta.get("excel_col") or 0)
            if excel_col <= 0:
                # 由其他 sheet 兜底（当前仅“应出勤天数”从考勤表汇总按姓名关联）
                item[field] = ""
                continue
            idx = excel_col - 1
            raw = values[idx] if idx < len(values) else ""
            # 标识类字段保持字符串，避免 userId 前导零丢失
            item[field] = text(raw) if field in ("name", "dept", "emp_no", "dingtalk_userid") else num(raw)
        rows.append(item)
    wb.close()
    official_period = cfg["modes"]["api"].get("period", "2026-10")
    # 应出勤天数：全公司统一法定工作日，按期间从配置取，所有人员相同
    unified = required_workday(cfg, official_period)
    if unified is None:
        raise RuntimeError(f"配置 required_workdays 未登记期间 {official_period} 的统一工作日，禁止猜测")
    # 签字版 required_days（按人）改存为个人排班应出勤，仅作参考，不再作为应出勤天数
    signed_path = STAGING / "att_signed.csv"
    if signed_path.exists():
        with signed_path.open(encoding="utf-8-sig", newline="") as fh:
            required_by_name = {canonical_name(r.get("name")): r.get("required_days", "")
                                for r in csv.DictReader(fh)}
        for r in rows:
            r["person_required_days"] = required_by_name.get(canonical_name(r.get("name")), "")
    for r in rows:
        r["attendance_days"] = unified
    return active_rows(rows, official_period)


def api_call(url: str, params: dict | None = None, headers: dict | None = None,
             method: str = "GET") -> dict:
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(full, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        raise RuntimeError(f"钉钉接口 HTTP {e.code}：{e.read().decode('utf-8', 'ignore')[:300]}") from e
    if data.get("errcode") not in (0, None):
        raise RuntimeError(f"钉钉接口错误 errcode={data.get('errcode')}：{data.get('errmsg')}")
    return data


def get_access_token(cfg: dict) -> str:
    env = cfg["modes"]["api"]["credential_env"]
    key = os.environ.get(env["app_key"])
    secret = os.environ.get(env["app_secret"])
    if not key or not secret:
        raise RuntimeError(f"api 模式需要环境变量 {env['app_key']} 与 {env['app_secret']}；凭证不得写进配置文件")
    ep = cfg["modes"]["api"]["endpoints"]["access_token"]
    data = api_call(ep, {"appkey": key, "appsecret": secret})
    token = data.get("access_token")
    if not token:
        raise RuntimeError("未取得 access_token，请检查 AppKey/AppSecret 与应用权限")
    return token


def fetch_leave_days(cfg: dict, token: str, period: str,
                     base_rows: list[dict]) -> tuple[dict[str, dict], list[str]]:
    """用 getleavestatus 取事假/病假/年假天数。

    返回 {userId: {field: days}} 与警告列表。
    注意：userid_list 必须是逗号分隔字符串；时间戳为毫秒；最多 180 天查询跨度。
    假种 code → field 的映射来自配置 leave_type_map。
    """
    spec = cfg["modes"]["api"]
    ep = spec["endpoints"]
    if not ep.get("leave_status"):
        return {}, ["未配置请假接口 leave_status"]
    type_map = spec.get("leave_type_map", {})
    if not type_map:
        return {}, ["未配置 leave_type_map，无法解析假种"]

    start_dt, end_dt = month_range(period)
    # month_range 返回 'YYYY-MM-DD 00:00:00'，转成毫秒时间戳
    start_ms = int(datetime.strptime(start_dt, "%Y-%m-%d %H:%M:%S").timestamp() * 1000)
    end_ms = int(datetime.strptime(end_dt, "%Y-%m-%d %H:%M:%S").timestamp() * 1000)

    warnings: list[str] = []
    result: dict[str, dict] = {}
    uids = [text(r.get("dingtalk_userid")) for r in base_rows
            if text(r.get("dingtalk_userid")) and text(r.get("dingtalk_userid")) != "manager900"]
    batch = int(spec.get("query", {}).get("page_size_user", 100))
    quota = int(spec.get("query", {}).get("leave_max_days", 180))

    for i in range(0, len(uids), batch):
        chunk = uids[i:i + batch]
        offset, size, unknown, pages = 0, 20, set(), 0
        while True:
            pages += 1
            if pages > 50:
                warnings.append(f"请假接口分页超过 50 页，已停止以避免死循环")
                break
            try:
                data = api_call(ep["leave_status"], {
                    "access_token": token,
                    "userid_list": ",".join(chunk),   # 必须是逗号串，JSON 数组会返回空
                    "start_time": start_ms, "end_time": end_ms,
                    "offset": offset, "size": size,
                }, method="POST")
            except RuntimeError as exc:
                warnings.append(f"请假接口取数失败：{exc}")
                break
            res = data.get("result") or {}
            records = res.get("leave_status") or []
            for rec in records:
                uid = text(rec.get("userid"))
                code = text(rec.get("leave_code"))
                field = type_map.get(code)
                if not field:
                    unknown.add(code)
                    continue
                unit = text(rec.get("duration_unit"))
                percent = rec.get("duration_percent")
                try:
                    amount = float(percent) / 100.0
                except (TypeError, ValueError):
                    continue
                if unit == "percent_hour":
                    amount = amount / 8.0   # 8 小时折 1 天，与全局日薪口径一致
                slot = result.setdefault(uid, {})
                slot[field] = round(slot.get(field, 0.0) + amount, 2)
                if field == "other_leave":
                    name = next((text(r.get("name")) for r in base_rows
                                 if text(r.get("dingtalk_userid")) == uid), uid)
                    warnings.append(f"{name} 有 {amount:g} 天「其它假」（code={code}），"
                                    f"不在标准字段内，未写入 CSV，需人工核对假种与算薪影响")
            if not res.get("has_more"):
                break
            offset += size
    if unknown:
        warnings.append(f"发现未映射的假期 code：{', '.join(sorted(unknown))}，请更新 leave_type_map")
    return result, warnings


def month_range(period: str) -> tuple[str, str]:
    """YYYY-MM → (起, 止)，单次跨度不超过 31 天。"""
    if not re.match(r"^\d{4}-\d{2}$", period):
        raise RuntimeError(f"期间格式应为 YYYY-MM，实际为：{period}")
    year, month = int(period[:4]), int(period[5:7])
    if not 1 <= month <= 12:
        raise RuntimeError(f"月份不合法：{month}")
    last = calendar.monthrange(year, month)[1]
    return (f"{year:04d}-{month:02d}-01 00:00:00",
            f"{year:04d}-{month:02d}-{last:02d} 23:59:59")


def sync_api(cfg: dict, period: str, base_rows: list[dict] | None = None) -> dict:
    """api 模式：拉列定义 → 按用户按月取列值并求和 → 与签字版做差异核对。

    返回 {"rows": [...], "meta": {...}}。不在此处写正式 staging。
    """
    spec = cfg["modes"]["api"]
    token = get_access_token(cfg)
    ep = spec["endpoints"]

    # 1. 列定义（权限探测：未开通企业考勤数据权限会在此报错）
    cols = (api_call(ep["att_columns"], {"access_token": token}, method="POST")
            .get("result") or {}).get("columns") or []
    col_id_by_name = {text(c.get("name")): str(c.get("id"))
                      for c in cols if c.get("id") is not None}
    if not col_id_by_name:
        raise RuntimeError("未取得任何带 ID 的考勤列定义，请确认已启用智能统计报表")

    # 2. 目标字段 → 列 ID（假期列无 ID，不在此列）
    mapping = cfg["field_mapping"]
    field_to_cid: dict[str, str] = {}
    skipped: list[dict] = []
    for field, meta in mapping.items():
        cname = meta.get("api_column_name")
        if cname and cname in col_id_by_name:
            field_to_cid[field] = col_id_by_name[cname]
        else:
            skipped.append({"field": field, "api_column_name": cname,
                            "reason": "列定义中无对应 ID，沿用签字版值"})
    if not field_to_cid:
        raise RuntimeError("未能从钉钉列定义解析出任何目标列，请检查智能统计报表列配置")

    # 应出勤天数按全公司统一法定工作日取值；钉钉“应出勤天数”列是按人排班值，
    # 转存到 person_required_days 仅作参考，不得冒充统一的应出勤天数。
    unified = required_workday(cfg, period)
    if unified is None:
        raise RuntimeError(f"配置 required_workdays 未登记期间 {period} 的统一工作日，禁止猜测")
    if "attendance_days" in field_to_cid:
        field_to_cid["person_required_days"] = field_to_cid.pop("attendance_days")

    # 3. 人员名单（来自签字版 staging）
    if base_rows is None:
        base_rows = read_official_rows(period)
    query_cfg = spec.get("query", {})
    max_users = int(query_cfg.get("max_users_per_run", 500))
    if len(base_rows) > max_users:
        raise RuntimeError(f"人员数 {len(base_rows)} 超过上限 {max_users}，禁止截断后当成功")

    from_date, to_date = month_range(period)
    batch_size = max(1, int(spec.get("column_batch_size", 10)))
    field_ids = list(field_to_cid.items())
    rows: list[dict] = []
    api_errors: list[dict] = []

    # 3.5 拉请假数据（事假/病假/年假由 getleavestatus 提供）
    leave_days, leave_warnings = fetch_leave_days(cfg, token, period, base_rows)
    leave_fields = set(spec.get("leave_type_map", {}).values())

    # 4. 逐用户逐批取列值；每组返回的是按天值，按月求和
    for base in base_rows:
        uid = text(base.get("dingtalk_userid"))
        name = text(base.get("name"))
        if not uid:
            api_errors.append({"name": name, "error": "缺少 userId，未查询"})
            sums: dict[str, float | str] = {}
        else:
            sums = {}
            for i in range(0, len(field_ids), batch_size):
                chunk = field_ids[i:i + batch_size]
                cid_list = ",".join(cid for _, cid in chunk)
                try:
                    data = api_call(ep["att_column_value"], {
                        "access_token": token, "userid": uid,
                        "column_id_list": cid_list,
                        "from_date": from_date, "to_date": to_date,
                    }, method="POST")
                except RuntimeError as exc:
                    api_errors.append({"name": name, "userid": uid, "error": str(exc)})
                    continue
                for grp in (data.get("result") or {}).get("column_vals") or []:
                    cid = str((grp.get("column_vo") or {}).get("id"))
                    field = next((f for f, c in chunk if c == cid), None)
                    if not field:
                        continue
                    total = 0.0
                    for it in grp.get("column_vals") or []:
                        fv = to_float(it.get("value"))
                        if fv is not None:
                            total += fv
                    sums[field] = round(total, 2)

        item: dict[str, object] = {"source_ref": f"钉钉API::{period}::{uid or 'NO_USERID'}"}
        for field in HEADER[1:]:
            if field in field_to_cid:
                item[field] = sums.get(field, "")
            elif field in leave_fields and uid:
                # 事假/病假/年假：来自 getleavestatus；无记录时置 0（接口已确认无请假）
                item[field] = leave_days.get(uid, {}).get(field, 0)
            elif field in ("name", "dept", "emp_no", "dingtalk_userid"):
                item[field] = text(base.get(field))
            else:
                # 其余无 API 列字段（婚假等）：沿用签字版人工确认值
                item[field] = num(base.get(field))
        # 应出勤天数强制写统一法定工作日（不受签字版/个人排班影响）
        item["attendance_days"] = unified
        rows.append(item)

    if query_cfg.get("fail_if_truncated", True) and api_errors:
        raise RuntimeError(f"钉钉取数存在失败项，禁止当成功：{api_errors[:3]}")

    # 5. 差异核对：API 数值列 vs 签字版 Excel
    # Excel 空单元格与 API 的 0 视为等价，避免噪音淹没真实差异。
    diffs: list[dict] = []
    # person_required_days 是钉钉按人排班的参考值，不作为算薪差异；
    # attendance_days 已统一为法定工作日，签字版同源，不再产生口径差异。
    # person_required_days 是个人排班参考值；bereavement_leave（丧假换休）签字版无对应列、
    # 用户已拍板不扣薪，二者都不作为差异项。
    compare_fields = (set(field_to_cid) | leave_fields) - {"person_required_days", "bereavement_leave"}
    for api_row, base in zip(rows, base_rows):
        for field in compare_fields:
            a = to_float(api_row.get(field))
            b = to_float(base.get(field))
            an, bn = (a or 0.0), (b or 0.0)
            if abs(an - bn) <= 0.001:
                continue
            note = ""
            if "钉钉智能人事" in text(base.get("source_ref")):
                note = "新入职员工：签字版无对应记录，数字来自钉钉API，需财务确认后纳入正式考勤"
            elif field in leave_fields:
                note = "请假天数来自钉钉 getleavestatus（按 leave_code 映射假种），与签字版不一致需人工核对"
            diffs.append({
                "name": text(api_row.get("name")),
                "userid": text(api_row.get("dingtalk_userid")),
                "field": field,
                "excel": b if b is not None else "(空)",
                "api": a if a is not None else "(空)",
                "delta": round(an - bn, 2),
                "note": note,
            })

    diff_by_field: dict[str, int] = {}
    for d in diffs:
        diff_by_field[d["field"]] = diff_by_field.get(d["field"], 0) + 1

    meta = {
        "period": period,
        "query_window": {"from": from_date, "to": to_date},
        "columns_from_api": sorted(field_to_cid),
        "columns_from_leave_api": sorted(leave_fields),
        "columns_from_excel": skipped,
        "leave_warnings": leave_warnings,
        "leave_note": spec.get("leave_permission_note", ""),
        "users_queried": len(base_rows),
        "roster_new_count": sum(1 for b in base_rows if text(b.get("roster_join_date"))),
        "api_errors": api_errors,
        "diff_count": len(diffs),
        "diff_by_field": diff_by_field,
        "diffs": diffs[:300],
        "diff_truncated": len(diffs) > 300,
    }
    return {"rows": rows, "meta": meta}


def main() -> int:
    cfg = load_config()
    mode = sys.argv[1] if len(sys.argv) > 1 else cfg.get("mode", "excel")
    if mode not in ("excel", "api"):
        raise SystemExit("用法：python3 sync_dingtalk.py [excel|api] [YYYY-MM] [--apply]")
    rest = sys.argv[2:]
    apply_flag = "--apply" in rest
    period_arg = next((a for a in rest if re.match(r"^\d{4}-\d{2}$", a)), None)
    period = period_arg or cfg["modes"]["api"].get("period", "2026-10")

    started = datetime.now().isoformat(timespec="seconds")
    log: dict = {
        "sync_started_at": started, "mode": mode, "config_version": cfg["version"],
        "account": "excel:签字汇总" if mode == "excel" else "api:企业自建应用",
        "source": (cfg["modes"][mode].get("source_file")
                   if mode == "excel" else cfg["modes"]["api"]["endpoints"]),
        "no_write_back": True,
    }
    try:
        if mode == "excel":
            rows = sync_excel(cfg)
            extra: dict = {}
            target = OFFICIAL_CSV
        else:
            result = sync_api(cfg, period)
            rows = result["rows"]
            extra = result["meta"]
            target = OFFICIAL_CSV if apply_flag else API_CSV
            extra["compare_file"] = write_compare(period, extra)

        qc = quality_check(rows, cfg)
        log.update(extra)
        log.update({
            "status": "success" if not qc["errors"] else "failed_quality",
            "sync_finished_at": datetime.now().isoformat(timespec="seconds"),
            "quality": qc,
            "output_file": str(target.relative_to(ROOT)),
            "applied_to_official": (mode == "excel" or apply_flag),
        })
        if qc["errors"]:
            raise RuntimeError(f"数据质量校验失败：{qc['errors'][:5]}")
        written = write_csv(rows, target)
        log["written_rows"] = written
        # 登记到「期间」下拉：api 模式每月都要留档，否则最新月份永远不显示
        if mode == "api":
            log["history_register"] = register_history_period(
                period, rows, extra, "ok" if apply_flag else "pending_confirm")
        print(json.dumps(log, ensure_ascii=False, indent=2))
        save_log(log)
        return 0
    except Exception as exc:
        log.update({"status": "failed", "error": str(exc),
                    "sync_finished_at": datetime.now().isoformat(timespec="seconds")})
        save_log(log)
        print(json.dumps(log, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
