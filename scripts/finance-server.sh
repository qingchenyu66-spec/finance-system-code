#!/bin/bash
# 财务经营系统常驻服务入口：由 launchd 托管，开机自启、退出自动拉起。
# 使用系统自带 Python 3.9（已验证可加载服务代码且不依赖 WorkBuddy 目录）。
set -euo pipefail
ROOT="/Users/aidiya/WorkBuddy/2026-11-28-20-57-41/financial-system"
cd "$ROOT"
exec /usr/bin/python3 "$ROOT/server.py" 8765
