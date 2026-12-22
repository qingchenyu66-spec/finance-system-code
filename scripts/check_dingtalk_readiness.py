#!/usr/bin/env python3
"""钉钉接入完整自检：静态自检（无需凭证）+ 在线权限探测（需凭证）。

用法：
    python3 scripts/check_dingtalk_readiness.py              # 静态自检
    python3 scripts/check_dingtalk_readiness.py --online      # 静态 + 在线探测
在线探测需环境变量 DINGTALK_APP_KEY / DINGTALK_APP_SECRET。

输出每项的状态与建议，不修改任何数据。
"""
from __future__ import annotations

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
DRAFT = ROOT / "data" / "staging" / "dingtalk_resignation_draft.json"
LEDGER = ROOT / "config" / "employee_ledger.json"

# 系统计划的接口清单：键 → (用途, 所需权限, 是否需要智能人事应用)
REQUIRED_ENDPOINTS = {
    "access_token": ("获取应用凭证", "无（AppKey/AppSecret 本身）", False),
    "att_columns": ("考勤列定义", "企业考勤数据权限", False),
    "att_column_value": ("考勤列值（出勤/迟到/加班等）", "企业考勤数据权限 + 智能统计报表", False),
    "leave_status": ("请假数据（事假/病假/年假）", "企业考勤数据权限", False),
    "smart_report_enabled": ("智能统计报表开关探测", "企业考勤数据权限", False),
    "dept_list": ("部门列表（通讯录）", "通讯录部门读权限", False),
    "dept_users": ("部门用户列表（通讯录）", "通讯录成员读权限", False),
    "resignation_info": ("离职状态与最后工作日", "智能人事个人信息读权限", True),
    "onjob_list": ("在职员工列表（动态名单来源）", "智能人事个人信息读权限", True),
    "access_token_v2": ("新版 accessToken", "无（AppKey/AppSecret 本身）", False),
    "roster_query": ("花名册姓名/部门/入职日期（新员工识别）", "智能人事个人信息读权限", True),
}


def ok(cond: bool) -> str:
    return "通过" if cond else "未通过"


def static_check() -> list[dict]:
    results: list[dict] = []
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [{"item": "配置可读取", "status": "未通过", "detail": str(e)}]

    results.append({"item": "钉钉配置可读取", "status": "通过",
                    "detail": f"版本 {cfg.get('version')}"})

    ep = cfg["modes"]["api"].get("endpoints", {})
    for key, (purpose, perm, need_hrm) in REQUIRED_ENDPOINTS.items():
        exists = key in ep and bool(ep.get(key))
        results.append({
            "item": f"接口登记：{key}",
            "status": ok(exists),
            "detail": f"{purpose}｜需权限：{perm}" + ("｜需智能人事应用" if need_hrm else ""),
        })

    # 统一工作日配置
    months = (cfg.get("required_workdays") or {}).get("months") or {}
    results.append({"item": "统一法定工作日配置", "status": ok(len(months) >= 7),
                    "detail": f"已登记 {len(months)} 个月：{months}"})

    # 凭证环境变量（静态只提示，不算失败）
    env = cfg["modes"]["api"]["credential_env"]
    key_set = bool(os.environ.get(env["app_key"]))
    sec_set = bool(os.environ.get(env["app_secret"]))
    results.append({"item": "凭证环境变量", "status": "通过" if (key_set and sec_set) else "待提供",
                    "detail": f"{env['app_key']}={'已设置' if key_set else '未设置'}, "
                              f"{env['app_secret']}={'已设置' if sec_set else '未设置'}"})

    # 台账与草稿
    ledger_exists = LEDGER.exists()
    results.append({"item": "人员在职台账", "status": ok(ledger_exists),
                    "detail": f"{LEDGER.name}" + (f"（{len(json.loads(LEDGER.read_text(encoding='utf-8')).get('records', []))} 人）" if ledger_exists else "")})
    results.append({"item": "离职草稿文件", "status": "待抓取" if not DRAFT.exists() else "已存在",
                    "detail": "运行离职同步器后生成" if not DRAFT.exists() else str(DRAFT.name)})

    # 动态人员名单（防漏新入职员工）
    roster_path = ROOT / cfg["modes"]["api"].get("roster_file", "data/staging/dingtalk_roster.json")
    if roster_path.exists():
        try:
            roster = json.loads(roster_path.read_text(encoding="utf-8"))
            results.append({
                "item": "钉钉动态人员名单", "status": "通过",
                "detail": f"{roster.get('count', 0)} 人在职，"
                          f"签字版外新员工：{'、'.join(roster.get('new_vs_official') or []) or '无'}",
            })
        except (OSError, ValueError) as e:
            results.append({"item": "钉钉动态人员名单", "status": "未通过", "detail": str(e)})
    else:
        results.append({"item": "钉钉动态人员名单", "status": "待同步",
                        "detail": "运行 sync_dingtalk_roster.py 生成；缺失时仍按签字版固定名单，会漏掉新员工"})

    return results


def online_check() -> list[dict]:
    """在线探测各接口权限；凭证缺失则明确返回。"""
    results: list[dict] = []
    try:
        cfg = json.loads(CONFIG.read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        return [{"item": "在线探测", "status": "未通过", "detail": str(e)}]
    env = cfg["modes"]["api"]["credential_env"]
    key = os.environ.get(env["app_key"])
    secret = os.environ.get(env["app_secret"])
    if not key or not secret:
        return [{"item": "在线探测", "status": "跳过",
                 "detail": f"缺少环境变量 {env['app_key']} / {env['app_secret']}，无法在线验证"}]
    ep = cfg["modes"]["api"]["endpoints"]

    def call(url, params=None, headers=None, method="GET", body=None):
        full = url + ("?" + urllib.parse.urlencode(params) if params else "")
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        h = {"Content-Type": "application/json"} if data else {}
        h.update(headers or {})
        req = urllib.request.Request(full, data=data, headers=h, method=method)
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))

    try:
        tok_data = call(ep["access_token"], {"appkey": key, "appsecret": secret})
        token = tok_data.get("access_token")
        if not token:
            return [{"item": "在线探测", "status": "未通过", "detail": "取 access_token 失败"}]
        results.append({"item": "access_token", "status": "通过", "detail": "凭证有效"})
    except Exception as e:
        return [{"item": "在线探测", "status": "未通过", "detail": f"取 token 失败：{e}"}]

    # 考勤列定义
    try:
        data = call(ep["att_columns"], {"access_token": token}, method="POST")
        cols = (data.get("result") or {}).get("columns") or []
        results.append({"item": "企业考勤数据权限", "status": "通过" if cols else "未通过",
                        "detail": f"取得 {len(cols)} 个考勤列定义"})
    except Exception as e:
        results.append({"item": "企业考勤数据权限", "status": "未通过", "detail": str(e)[:200]})

    # 离职信息（智能人事）
    try:
        headers = {"x-acs-dingtalk-access-token": token}
        data = call(ep["resignation_info"], {"userIdList": ["__probe__"]}, headers=headers, method="GET")
        results.append({"item": "智能人事个人信息读权限", "status": "通过",
                        "detail": "接口可调用"})
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "ignore")[:200]
        results.append({"item": "智能人事个人信息读权限",
                        "status": "未通过" if "corpNotOpenHrm" in body else "待确认",
                        "detail": f"HTTP {e.code} {body}"})
    except Exception as e:
        msg = str(e)[:200]
        results.append({"item": "智能人事个人信息读权限", "status": "未通过", "detail": msg})

    # 新版 token + 动态名单（新入职员工识别链路）
    token_v2 = ""
    try:
        tok2 = call(ep["access_token_v2"], body={"appKey": key, "appSecret": secret}, method="POST")
        token_v2 = tok2.get("accessToken") or ""
        results.append({"item": "新版 accessToken", "status": "通过" if token_v2 else "未通过",
                        "detail": "新版花名册接口所需凭证"})
    except Exception as e:
        results.append({"item": "新版 accessToken", "status": "未通过", "detail": str(e)[:200]})

    onjob_ids: list[str] = []
    try:
        d = call(ep["onjob_list"], {
            "access_token": token, "status_list": "2,3,5,-1", "offset": 0, "size": 50,
        }, method="POST")
        raw_ids = (d.get("result") or {}).get("data_list") or []
        onjob_ids = [str(x).strip() for x in raw_ids if str(x).strip()]
        results.append({"item": "在职员工列表", "status": "通过" if onjob_ids else "未通过",
                        "detail": f"取得 {len(onjob_ids)} 个 userId"})
    except Exception as e:
        results.append({"item": "在职员工列表", "status": "未通过", "detail": str(e)[:200]})

    if token_v2 and onjob_ids:
        try:
            d = call(ep["roster_query"], body={
                "userIdList": onjob_ids[:10],
                "fieldFilterList": ["sys00-name", "sys00-confirmJoinTime", "sys00-mainDept"],
                "appAgentId": int(cfg["modes"]["api"].get("agent_id") or 0),
            }, headers={"x-acs-dingtalk-access-token": token_v2}, method="POST")
            people = d.get("result") or []
            results.append({"item": "花名册姓名/入职日期", "status": "通过" if people else "未通过",
                            "detail": f"抽样 {len(people)} 人，可读取姓名与入职时间"})
        except Exception as e:
            results.append({"item": "花名册姓名/入职日期", "status": "未通过", "detail": str(e)[:200]})

    return results


def main() -> int:
    online = "--online" in sys.argv[1:]
    print(f"钉钉接入自检 · {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    print("=" * 60)
    static = static_check()
    print("\n【静态自检】（无需凭证）")
    for r in static:
        print(f"  [{r['status']:5s}] {r['item']}：{r['detail']}")
    if online:
        dyn = online_check()
        print("\n【在线探测】（需凭证）")
        for r in dyn:
            print(f"  [{r['status']:5s}] {r['item']}：{r['detail']}")
    else:
        print("\n（在线探测已跳过；加 --online 并配置凭证可验证权限）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
