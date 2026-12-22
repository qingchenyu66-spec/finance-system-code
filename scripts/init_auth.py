#!/usr/bin/env python3
"""初始化财务系统账号：生成 config/users.json（密码以 salt + PBKDF2 哈希存储）。

用法：
    python3 scripts/init_auth.py                     # 仅当 users.json 不存在时创建
    AUTH_INIT_PASSWORD='你的密码' python3 scripts/init_auth.py --force   # 强制重建全部账号
"""
from __future__ import annotations

import hashlib
import json
import os
import secrets
import sys
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
USERS = ROOT / "config" / "users.json"

DEFAULT_ACCOUNTS = [
    ("admin", "系统管理员", "admin"),
    ("cashier", "出纳", "cashier"),
    ("accountant", "会计", "accountant"),
    ("wangchunyu", "王春宇（媒介后期）", "media"),
    ("ceo", "CEO", "ceo"),
    ("vp", "副总裁", "vp"),
]


def hash_password(password: str, salt: str) -> str:
    return hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("ascii"), 200000).hex()


def make_user(username: str, display_name: str, role: str, password: str) -> dict:
    salt = secrets.token_hex(16)
    now = datetime.now().isoformat(timespec="seconds")
    return {
        "username": username,
        "display_name": display_name,
        "role": role,
        "active": True,
        "salt": salt,
        "password_hash": hash_password(password, salt),
        "created_at": now,
        "password_changed_at": now,
    }


def main() -> int:
    if USERS.exists() and "--force" not in sys.argv:
        print(f"{USERS} 已存在，未覆盖。如需重建并重置全部密码，请加 --force")
        return 0
    password = os.environ.get("AUTH_INIT_PASSWORD", "Aidiya@2026")
    data = {
        "version": "2026-11-30-auth-01",
        "note": "密码以 salt + PBKDF2-SHA256(200000) 哈希存储，不保存明文。初始密码请在首次登录后修改。",
        "users": [make_user(u, n, r, password) for u, n, r in DEFAULT_ACCOUNTS],
    }
    USERS.parent.mkdir(parents=True, exist_ok=True)
    USERS.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"已创建 {len(data['users'])} 个账号：{USERS}")
    print(f"初始密码：{password}（请首次登录后立即修改）")
    for u in data["users"]:
        print(f"  {u['username']:<12} {u['display_name']:<18} role={u['role']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
