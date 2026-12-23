#!/bin/bash
# 安装/重装「财务系统自动更新」定时任务（每 5 分钟检查一次 GitHub 远端）
set -euo pipefail
ROOT="/Users/aidiya/WorkBuddy/2026-11-28-20-57-41/financial-system"
LABEL="com.aidiya.finance-auto-update"
PLIST_SRC="$ROOT/deploy/$LABEL.plist"
PLIST_DST="$HOME/Library/LaunchAgents/$LABEL.plist"
UID_NUM=$(id -u)

chmod +x "$ROOT/scripts/finance-auto-update.sh"
mkdir -p "$ROOT/logs"
cp "$PLIST_SRC" "$PLIST_DST"

launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST_DST"
launchctl enable "gui/$UID_NUM/$LABEL" 2>/dev/null || true

echo "自动更新任务已安装：$PLIST_DST"
echo "每 5 分钟检查一次远端；有新提交才拉取并重启服务。"
echo "更新日志：$ROOT/logs/auto_update.log"
echo ""
echo "=== 立即跑一次自检 ==="
"$ROOT/scripts/finance-auto-update.sh" && echo "自检通过：当前已是最新版本，无异常"
