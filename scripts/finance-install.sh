#!/bin/bash
# 安装/重装财务系统常驻服务（ macOS 用户级守护，开机自启 + 崩溃自拉起）
set -euo pipefail
ROOT="/Users/aidiya/WorkBuddy/2026-11-28-20-57-41/financial-system"
LABEL="com.aidiya.finance-system"
PLIST_SRC="$ROOT/deploy/$LABEL.plist"
PLIST_DST="$HOME/Library/LaunchAgents/$LABEL.plist"
UID_NUM=$(id -u)

chmod +x "$ROOT/scripts/finance-server.sh" "$ROOT/scripts/finance-status.sh" "$ROOT/scripts/finance-restart.sh"
mkdir -p "$ROOT/logs"
cp "$PLIST_SRC" "$PLIST_DST"
echo "已安装守护配置：$PLIST_DST"

# 接管端口：停掉此前临时启动的本系统服务，避免守护进程抢不到端口
OLD_PID=$(lsof -ti tcp:8765 2>/dev/null | head -1 || true)
if [ -n "$OLD_PID" ]; then
  OLD_CMD=$(ps -p "$OLD_PID" -o command= 2>/dev/null || true)
  case "$OLD_CMD" in
    *finance-system*|*server.py*)
      kill "$OLD_PID" 2>/dev/null || true
      echo "已停止临时服务（进程 $OLD_PID），交由守护进程接管"
      ;;
    *)
      echo "端口 8765 被其他程序占用：$OLD_CMD"
      exit 1
      ;;
  esac
fi

# 已加载则先卸载，避免重复
launchctl bootout "gui/$UID_NUM/$LABEL" 2>/dev/null || true
launchctl bootstrap "gui/$UID_NUM" "$PLIST_DST"
launchctl enable "gui/$UID_NUM/$LABEL" 2>/dev/null || true
echo "守护进程已加载，正在启动…"
sleep 2
curl -s -o /dev/null -w "本机 HTTP %{http_code}\n" --max-time 5 http://127.0.0.1:8765/
curl -s -o /dev/null -w "局域网 HTTP %{http_code}\n" --max-time 5 http://192.168.1.185:8765/
