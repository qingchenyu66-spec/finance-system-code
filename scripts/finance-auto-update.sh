#!/bin/bash
# 财务系统自动更新：检查 GitHub 远端是否有同事的新提交，有则拉取并重启本地服务。
# 由 launchd 每 5 分钟静默触发；也可手动执行。
# 安全策略：只做快进合并；本地有未提交改动或分叉时跳过，绝不强行覆盖。
set -uo pipefail

ROOT="/Users/aidiya/WorkBuddy/2026-11-28-20-57-41/financial-system"
LOG="$ROOT/logs/auto_update.log"
UID_NUM=$(id -u)
LABEL="com.aidiya.finance-system"

cd "$ROOT" || exit 1
mkdir -p "$ROOT/logs"

log() {
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG"
}

# 1. 拉取远端引用（不改动工作区）
if ! FETCH_OUT=$(git fetch origin --quiet 2>&1); then
  log "ERROR: git fetch 失败（检查网络 / GitHub 钥匙串凭据）: $FETCH_OUT"
  exit 1
fi

LOCAL=$(git rev-parse HEAD)
REMOTE=$(git rev-parse origin/main)

# 无新提交则静默退出
if [ "$LOCAL" = "$REMOTE" ]; then
  exit 0
fi

# 2. 本地有未提交改动则停止，避免覆盖本地调整
# 排除本自动更新机制自身的三个文件（未入库时不应阻断更新）
DIRTY=$(git status --porcelain -- \
  . \
  ':!scripts/finance-auto-update.sh' \
  ':!scripts/finance-auto-update-install.sh' \
  ':!deploy/com.aidiya.finance-auto-update.plist')
if [ -n "$DIRTY" ]; then
  log "WARN: 检测到远端有新提交，但本地有未提交改动，已跳过自动更新。请人工处理："
  log "$DIRTY"
  exit 1
fi

# 3. 快进合并（只接受线性历史，防止分叉覆盖）
if ! MERGE_OUT=$(git merge --ff-only origin/main 2>&1); then
  log "ERROR: 无法快进合并，本地与远端历史分叉，需人工处理: $MERGE_OUT"
  exit 1
fi

NEW_COMMIT=$(git log -1 --oneline)
log "已同步远端更新 -> $NEW_COMMIT，正在重启本地服务…"

# 4. 重启 launchd 托管的服务（保持端口 8765 由守护进程接管）
if ! KICK_OUT=$(launchctl kickstart -k "gui/$UID_NUM/$LABEL" 2>&1); then
  log "ERROR: 服务重启失败: $KICK_OUT"
  exit 1
fi

sleep 3
HTTP_CODE=$(curl -s -o /dev/null -w "%{http_code}" --max-time 5 http://127.0.0.1:8765/ || true)
if [ "$HTTP_CODE" = "200" ]; then
  log "OK: 服务已重启，健康检查 HTTP 200"
else
  log "ERROR: 服务重启后健康检查异常，HTTP $HTTP_CODE（查看 logs/launchd.err.log）"
  exit 1
fi
