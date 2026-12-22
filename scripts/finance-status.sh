#!/bin/bash
# 一键体检：守护进程 / 端口 / 本机与局域网 HTTP / 最近日志
ROOT="/Users/aidiya/WorkBuddy/2026-11-28-20-57-41/financial-system"
UID_NUM=$(id -u)

echo "=== 守护进程 ==="
INFO=$(launchctl print "gui/$UID_NUM/com.aidiya.finance-system" 2>/dev/null || true)
if [ -z "$INFO" ]; then
  echo "未加载——请在自己终端运行 finance-install.sh 完成一次安装"
else
  echo "$INFO" | grep -E 'state =|pid =|program =' | head -5
fi

echo "=== 端口 8765 ==="
lsof -nP -iTCP:8765 -sTCP:LISTEN || echo "端口未监听"

echo "=== HTTP 检查 ==="
curl -s -o /dev/null -w "本机      %{http_code}\n" --max-time 3 http://127.0.0.1:8765/ || true
curl -s -o /dev/null -w "局域网    %{http_code}\n" --max-time 3 http://192.168.1.185:8765/ || true

echo "=== 最近日志 ==="
tail -n 8 "$ROOT/logs/launchd.err.log" 2>/dev/null || echo "暂无日志"
