#!/bin/bash
# 一键重启：由 launchd 负责拉起，不依赖任何终端窗口
set -euo pipefail
UID_NUM=$(id -u)
ROOT="/Users/aidiya/WorkBuddy/2026-11-28-20-57-41/financial-system"

launchctl kickstart -k "gui/$UID_NUM/com.aidiya.finance-system"
sleep 2
curl -s -o /dev/null -w "重启后本机 HTTP %{http_code}\n" --max-time 5 http://127.0.0.1:8765/
tail -n 5 "$ROOT/logs/launchd.err.log" 2>/dev/null || true
