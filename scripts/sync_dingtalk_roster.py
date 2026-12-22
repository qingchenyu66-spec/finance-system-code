#!/usr/bin/env python3
"""钉钉动态人员名单同步：在职员工列表 + 花名册姓名/部门/入职日期。

解决旧逻辑只查签字版固定 24 人、漏掉新入职员工的问题。

数据源（均为钉钉智能人事，只需「智能人事个人信息读权限」）：
1. topapi/smartwork/hrm/employee/queryonjob   在职员工 userId 列表
2. /v1.0/hrm/rosters/lists/query              按 userId 批量取花名册字段

不依赖通讯录成员读权限 qyapi_get_member / qyapi_get_department_list。
结果写入 data/staging/dingtalk_roster.json，供考勤同步器合并名单使用。
凭证只从环境变量 DINGTALK_APP_KEY / DINGTALK_APP_SECRET 读取，不写入配置文件。

用法：
    python3 scripts/sync_dingtalk_roster.py
    python3 scripts/sync_dingtalk_roster.py --dry-run
"""
from __future__ import annotations

import csv
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / "config" / "dingtalk.json"
STAGING = ROOT / "data" / "staging"
OFFICIAL_CSV = STAGING / "att_dingtalk.csv"

FIELD_CODES = [
    "sys00-name",           # 姓名
    "sys00-mainDept",       # 主部门
    "sys00-dept",           # 部门
    "sys00-confirmJoinTime",  # 入职时间
    "sys00-jobNumber",      # 工号
    # 劳动合同字段（2026-12-08 接入）：钉钉字段存在但当前全员未填，
    # 全空时正常落盘为空字符串，供合同到期提醒引擎判断「待 HR 补录」。
    "sys05-nowContractEndTime",    # 现合同到期日
    "sys05-nowContractStartTime",  # 现合同起始日
    "sys05-firstContractEndTime",  # 首次合同到期日
    "sys05-contractType",          # 合同类型
    "sys05-contractPeriodType",    # 合同期限
]
STATUS_LIST = "2,3,5,-1"  # 钉钉在职状态：正常/试用/待转正等


def load_config() -> dict:
    return json.loads(CONFIG.read_text(encoding="utf-8"))


def api_call(url: str, params: dict | None = None, body: dict | None = None,
             headers: dict | None = None, method: str = "GET") -> dict:
    if params:
        url += "?" + urllib.parse.urlencode(params)
    data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
    h = {"Content-Type": "application/json"} if data else {}
    h.update(headers or {})
    req = urllib.request.Request(url, data=data, headers=h, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            result = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")[:800]
        raise RuntimeError(f"钉钉接口 HTTP {e.code}：{detail}") from e
    errcode = result.get("errcode")
    if errcode not in (0, None):
        raise RuntimeError(f"钉钉接口 errcode={errcode}：{result.get('errmsg')}")
    return result


def get_tokens(cfg: dict) -> tuple[str, str]:
    """返回 (旧版 access_token, 新版 accessToken)。"""
    cred = cfg["modes"]["api"]["credential_env"]
    key = os.environ.get(cred["app_key"])
    secret = os.environ.get(cred["app_secret"])
    if not key or not secret:
        raise RuntimeError(
            f"需要环境变量 {cred['app_key']} / {cred['app_secret']}；凭证不得写入配置文件"
        )
    eps = cfg["modes"]["api"]["endpoints"]
    v1 = api_call(eps["access_token"], {"appkey": key, "appsecret": secret})
    token_v1 = v1.get("access_token")
    if not token_v1:
        raise RuntimeError(f"未取得旧版 access_token：{v1}")
    v2 = api_call(eps["access_token_v2"],
                  body={"appKey": key, "appSecret": secret}, method="POST")
    token_v2 = v2.get("accessToken")
    if not token_v2:
        raise RuntimeError(f"未取得新版 accessToken：{v2}")
    return token_v1, token_v2


def query_onjob(cfg: dict, token_v1: str) -> list[str]:
    eps = cfg["modes"]["api"]["endpoints"]
    # 钉钉 queryonjob 的 size 上限为 50，传 100 会报 errcode=41 Invalid arguments:size
    size = min(50, int(cfg["modes"]["api"].get("query", {}).get("page_size_user", 100)))
    uids: list[str] = []
    offset = 0
    while True:
        data = api_call(eps["onjob_list"], {
            "access_token": token_v1,
            "status_list": STATUS_LIST,
            "offset": offset,
            "size": size,
        }, method="POST")
        result = data.get("result") or {}
        page = result.get("data_list") or []
        for emp in page:
            # 实际返回 data_list 为 userId 字符串数组，兼容对象形式
            if isinstance(emp, str):
                uid = emp.strip()
            elif isinstance(emp, dict):
                uid = str(emp.get("userid") or emp.get("userId") or "").strip()
            else:
                uid = ""
            if uid and uid not in uids:
                uids.append(uid)
        has_more = result.get("has_more")
        if has_more is None:
            has_more = (result.get("next_offset") is not None) or len(page) >= size
        if not has_more or not page:
            break
        offset += size
        if offset > 1000:
            raise RuntimeError("在职员工分页超过1000条，拒绝继续以防死循环")
    return uids


def field_value(emp: dict, code: str) -> str:
    for f in emp.get("fieldDataList") or []:
        if f.get("fieldCode") != code:
            continue
        for v in f.get("fieldValueList") or []:
            for key in ("label", "value"):
                val = str(v.get(key) or "").strip()
                if val:
                    return val
    return ""


def query_roster(cfg: dict, token_v2: str, uids: list[str]) -> list[dict]:
    if not uids:
        return []
    eps = cfg["modes"]["api"]["endpoints"]
    agent_id = int(cfg["modes"]["api"].get("agent_id") or 0)
    if not agent_id:
        raise RuntimeError("配置缺少 agent_id（企业内部应用 AgentId）")
    out: list[dict] = []
    batch = 100
    for i in range(0, len(uids), batch):
        chunk = uids[i:i + batch]
        data = api_call(eps["roster_query"], body={
            "userIdList": chunk,
            "fieldFilterList": FIELD_CODES,
            "appAgentId": agent_id,
        }, headers={"x-acs-dingtalk-access-token": token_v2}, method="POST")
        for emp in data.get("result") or []:
            uid = str(emp.get("userId") or "").strip()
            if not uid:
                continue
            join_date = field_value(emp, "sys00-confirmJoinTime")
            dept = field_value(emp, "sys00-mainDept") or field_value(emp, "sys00-dept")
            # 钉钉日期字段偶尔返回毫秒时间戳，统一转成 YYYY-MM-DD
            def date_val(code: str) -> str:
                v = field_value(emp, code)
                if not v:
                    return ""
                if v.isdigit() and len(v) >= 10:
                    try:
                        return datetime.fromtimestamp(int(v) / 1000).strftime("%Y-%m-%d")
                    except (ValueError, OSError, OverflowError):
                        return v
                return v[:10]

            out.append({
                "name": field_value(emp, "sys00-name"),
                "dept": dept,
                "emp_no": field_value(emp, "sys00-jobNumber"),
                "dingtalk_userid": uid,
                "join_date": join_date,
                "join_month": join_date[:7] if len(join_date) >= 7 else "",
                "contract_end_date": date_val("sys05-nowContractEndTime"),
                "contract_start_date": date_val("sys05-nowContractStartTime"),
                "first_contract_end_date": date_val("sys05-firstContractEndTime"),
                "contract_type": field_value(emp, "sys05-contractType"),
                "contract_period": field_value(emp, "sys05-contractPeriodType"),
                "source_ref": f"钉钉智能人事::花名册::{uid}",
            })
    return out


def official_userids() -> set[str]:
    if not OFFICIAL_CSV.exists():
        return set()
    with OFFICIAL_CSV.open(encoding="utf-8-sig", newline="") as fh:
        return {str(r.get("dingtalk_userid") or "").strip()
                for r in csv.DictReader(fh) if r.get("dingtalk_userid")}


def main() -> int:
    dry_run = "--dry-run" in sys.argv[1:]
    cfg = load_config()
    token_v1, token_v2 = get_tokens(cfg)
    uids = query_onjob(cfg, token_v1)
    employees = query_roster(cfg, token_v2, uids)
    if not employees:
        raise RuntimeError("花名册接口未返回任何员工，禁止用空名单覆盖现有名单")
    known = official_userids()
    new_people = [e for e in employees if e["dingtalk_userid"] not in known]
    with_end = [e for e in employees if e.get("contract_end_date")]
    payload = {
        "version": "2026-12-08-roster-02",
        "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "source": "钉钉智能人事 queryonjob + /v1.0/hrm/rosters/lists/query",
        "status_filter": STATUS_LIST,
        "count": len(employees),
        "new_vs_official": [e["name"] for e in new_people],
        "contract_field": {
            "code": "sys05-nowContractEndTime",
            "available": len(with_end) > 0,
            "filled": len(with_end),
            "empty": len(employees) - len(with_end),
            "note": ("已录入合同到期日" if with_end else
                     "钉钉字段存在但全员未填，需在智能人事补录「现合同到期日」后合同到期提醒才会生效"),
        },
        "employees": employees,
    }
    path = cfg["modes"]["api"].get("roster_file", "data/staging/dingtalk_roster.json")
    target = ROOT / path
    if not dry_run:
        STAGING.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"在职人数={len(employees)}，签字版名单外新员工={len(new_people)}")
    for e in new_people:
        print(f"  新增：{e['name']}｜{e['dept']}｜入职 {e['join_date']}｜{e['dingtalk_userid']}")
    print(("DRY-RUN 未写盘" if dry_run else f"已写入 {target}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
