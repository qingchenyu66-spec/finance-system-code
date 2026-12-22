#!/usr/bin/env python3
"""钉钉离职状态自动抓取 → 待确认草稿（不直接生效）。

用新版智能人事接口「批量获取员工离职信息」dimissionInfos，按完整名单的 userId
批量查询离职状态与最后工作日。结果写成待确认草稿 JSON，由财务在系统界面确认后
才写入人员在职台账。权限不足/未开通智能人事时明确报错，不静默、不伪造。

用法：
    python3 scripts/sync_dingtalk_resignation.py            # 抓取，写草稿
    python3 scripts/sync_dingtalk_resignation.py --dry-run  # 只打印，不写盘

凭证只从环境变量读取（DINGTALK_APP_KEY / DINGTALK_APP_SECRET），不写入配置文件。
"""
from __future__ import annotations

import json
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone

BEIJING_TZ = timezone(timedelta(hours=8))
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "dingtalk.json"
STAGING = ROOT / "data" / "staging"
DRAFT_FILE = STAGING / "dingtalk_resignation_draft.json"
OFFICIAL_CSV = STAGING / "att_dingtalk.csv"

# 离职状态映射（钉钉官方定义）
STATUS_CN = {
    1: "待离职",
    2: "已离职",
    3: "非待离职或非已离职",
    4: "已提交离职审批单(未通过)",
}


def load_config() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def text(v) -> str:
    return "" if v is None else str(v).strip()


def api_call(url: str, params: dict | None = None, headers: dict | None = None,
             method: str = "GET") -> dict:
    full = url + ("?" + urllib.parse.urlencode(params) if params else "")
    req = urllib.request.Request(full, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")[:500]
        raise RuntimeError(f"钉钉接口 HTTP {e.code}：{body}") from e
    # 新版接口成功时无 errcode；旧版有 errcode=0
    if data.get("errcode") not in (0, None):
        raise RuntimeError(f"钉钉接口错误 errcode={data.get('errcode')}：{data.get('errmsg')}")
    return data


def get_access_token(cfg: dict) -> str:
    env = cfg["modes"]["api"]["credential_env"]
    key = __import__("os").environ.get(env["app_key"])
    secret = __import__("os").environ.get(env["app_secret"])
    if not key or not secret:
        raise RuntimeError(
            f"需要环境变量 {env['app_key']} 与 {env['app_secret']}；"
            "请在自己的终端 export 后重试，凭证不得写进配置文件"
        )
    ep = cfg["modes"]["api"]["endpoints"]["access_token"]
    data = api_call(ep, {"appkey": key, "appsecret": secret})
    token = data.get("access_token")
    if not token:
        raise RuntimeError("未取得 access_token，请检查 AppKey/AppSecret")
    return token


def read_roster() -> list[dict]:
    """读取完整人员名单（姓名 + userId + 部门），含已离职人员。"""
    if not OFFICIAL_CSV.exists():
        raise RuntimeError(f"缺少人员名单来源：{OFFICIAL_CSV}")
    import csv
    with OFFICIAL_CSV.open(encoding="utf-8-sig", newline="") as fh:
        rows = list(csv.DictReader(fh))
    out = []
    for r in rows:
        out.append({
            "name": text(r.get("name")),
            "dept": text(r.get("dept")),
            "user_id": text(r.get("dingtalk_userid")),
        })
    if not out:
        raise RuntimeError("人员名单为空，无法查询离职状态")
    return out


def ms_to_month(ms) -> str:
    """最后工作日毫秒时间戳 → YYYY-MM。"""
    if ms in (None, "", 0):
        return ""
    try:
        # 钉钉时间戳按北京时间解释：月初 00:00 会被 UTC 误算成上个月（如韩鑫焱 9/1 00:00 → 8月）
        dt = datetime.fromtimestamp(int(ms) / 1000, tz=BEIJING_TZ)
        return dt.strftime("%Y-%m")
    except (ValueError, OSError, TypeError):
        return ""


def fetch_resignations(cfg: dict, token: str, roster: list[dict]) -> tuple[list[dict], dict]:
    """批量查询离职信息；每批最多 50 个 userId。"""
    ep = cfg["modes"]["api"]["endpoints"]["resignation_info"]
    headers = {"x-acs-dingtalk-access-token": token}
    by_uid = {r["user_id"]: r for r in roster if r["user_id"]}
    uids = list(by_uid)
    results: list[dict] = []
    batch = 50
    errors: list[str] = []
    for i in range(0, len(uids), batch):
        chunk = uids[i:i + batch]
        try:
            data = api_call(ep, {"userIdList": chunk}, headers=headers, method="GET")
        except RuntimeError as exc:
            msg = str(exc)
            # 明确区分权限/未开通，避免误判为"无人离职"
            if "corpNotOpenHrm" in msg or "未开通" in msg:
                raise RuntimeError("公司钉钉未开通「智能人事」，无法抓取离职数据：" + msg) from exc
            if "权限" in msg or "403" in msg or "forbidden" in msg.lower() or "access" in msg.lower():
                raise RuntimeError("当前应用缺少「智能人事个人信息读权限」，请先在钉钉后台申请：" + msg) from exc
            errors.append(msg)
            continue
        for item in (data.get("result") or []):
            uid = text(item.get("userId"))
            base = by_uid.get(uid, {})
            status = item.get("status")
            # 只保留真正离职/待离职(1待离职/2已离职/4已提交审批)；
            # status=3(非待离职或非已离职)是在职人员，不进入草稿，避免误写入台账。
            if status not in (1, 2, 4):
                continue
            results.append({
                "user_id": uid,
                "name": base.get("name", ""),
                "dept": base.get("dept", ""),
                "status": status,
                "status_cn": STATUS_CN.get(status, f"未知({status})"),
                "last_work_day_ms": item.get("lastWorkDay"),
                "last_work_month": ms_to_month(item.get("lastWorkDay")),
                "main_dept_name": text(item.get("mainDeptName")),
                "reason_memo": text(item.get("reasonMemo")),
                "voluntary_reason": item.get("voluntaryReason") or [],
                "passive_reason": item.get("passiveReason") or [],
            })
    meta = {
        "queried_user_count": len(uids),
        "returned_count": len(results),
        "batch_errors": errors,
        "note": "接口只返回有离职记录的人员；无返回者可视为在职，但需结合智能人事开通时间判断",
    }
    return results, meta


def main() -> int:
    dry_run = "--dry-run" in sys.argv[2:]
    cfg = load_config()
    token = get_access_token(cfg)
    roster = read_roster()
    results, meta = fetch_resignations(cfg, token, roster)

    draft = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": "钉钉智能人事 dimissionInfos",
        "config_version": cfg["version"],
        "status": "pending_confirm",
        "policy": "自动抓取结果仅为待确认草稿，财务核对后确认才写入人员在职台账；保留手工兜底",
        **meta,
        "records": results,
    }
    if dry_run:
        print(json.dumps(draft, ensure_ascii=False, indent=2))
        return 0
    STAGING.mkdir(parents=True, exist_ok=True)
    DRAFT_FILE.write_text(json.dumps(draft, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已写入待确认草稿：{DRAFT_FILE}")
    print(f"查询 {meta['queried_user_count']} 人，返回离职记录 {meta['returned_count']} 条")
    for r in results:
        print(f"  {r['name']} | {r['status_cn']} | 最后工作日 {r['last_work_month']}")
    if meta["batch_errors"]:
        print("注意：部分批次失败：", meta["batch_errors"][:2])
    return 0


if __name__ == "__main__":
    sys.exit(main())
