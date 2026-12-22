#!/bin/bash
# 财务系统定时同步入口。
# 规则（2026-12-03 调整）：
#   CRM：每天 17:00，同步 9 类实体。
#   钉钉考勤：每周一 09:00，抓取当月考勤；只生成待确认差异，不传 --apply。
#   钉钉人员台账：每周一 09:30，同步在职名单与离职状态草稿。
# 旧模式名 dingtalk-hourly / dingtalk-daily 保留为兼容别名。
set -uo pipefail

ROOT="/Users/aidiya/WorkBuddy/2026-11-28-20-57-41/financial-system"
LOG_DIR="$ROOT/logs"
CRED="$ROOT/config/sync_env.sh"
PY="/usr/bin/python3"
PATH="/usr/bin:/bin:/usr/sbin:/sbin"
MODE="${1:-check}"

mkdir -p "$LOG_DIR"
if [ -f "$CRED" ]; then
  set -a
  # shellcheck disable=SC1090
  source "$CRED"
  set +a
fi

log(){
  echo "[$(date '+%Y-%m-%d %H:%M:%S')] $*" >> "$LOG_DIR/scheduled_sync.log"
}

# 调度窗口：以自动化任务的 RRULE 为主，此处做防御性校验，避免误跑。
in_schedule(){
  local mode="$1" dow hour
  dow=$(date +%u)   # 1=周一 ... 7=周日
  hour=$(date +%H)  # 00..23，字符串比较避免 09 被当作八进制
  case "$mode" in
    crm)
      [ "$hour" = "17" ]
      ;;
    dingtalk-attendance|dingtalk-hourly)
      [ "$dow" = "1" ]
      ;;
    dingtalk-roster|dingtalk-daily)
      [ "$dow" = "1" ]
      ;;
    *)
      return 1
      ;;
  esac
}

if [ "$MODE" = "check" ]; then
  if [ -n "${CRM_USER:-}" ] && [ -n "${CRM_PASSWORD:-}" ]; then echo "CRM=已配置"; else echo "CRM=未配置"; fi
  if [ -n "${DINGTALK_APP_KEY:-}" ] && [ -n "${DINGTALK_APP_SECRET:-}" ]; then echo "DINGTALK=已配置"; else echo "DINGTALK=未配置"; fi
  exit 0
fi

if [ "$MODE" = "schedule" ]; then
  echo "当前时间：$(date '+%Y-%m-%d %H:%M:%S %A')"
  for m in crm dingtalk-attendance dingtalk-roster; do
    if in_schedule "$m"; then echo "${m}=当前符合"; else echo "${m}=当前不符合"; fi
  done
  exit 0
fi

# 兼容旧模式名，统一日志文件名。
case "$MODE" in
  dingtalk-hourly) MODE="dingtalk-attendance" ;;
  dingtalk-daily) MODE="dingtalk-roster" ;;
esac

LOCK="$LOG_DIR/.sync-${MODE}.lock"
if mkdir "$LOCK" 2>/dev/null; then
  trap 'rmdir "$LOCK" 2>/dev/null || true' EXIT
else
  log "$MODE 已有实例在运行，跳过本次"
  exit 0
fi

require_crm(){
  if [ -z "${CRM_USER:-}" ] || [ -z "${CRM_PASSWORD:-}" ]; then
    log "CRM 凭证未配置，跳过"
    exit 0
  fi
}

require_dingtalk(){
  if [ -z "${DINGTALK_APP_KEY:-}" ] || [ -z "${DINGTALK_APP_SECRET:-}" ]; then
    log "钉钉 AppKey/AppSecret 未配置，跳过（不影响 CRM 同步）"
    exit 0
  fi
}

run_step(){
  local label="$1"
  shift
  log "开始：$label"
  if "$@" >> "$LOG_DIR/${MODE}.log" 2>&1; then
    log "完成：$label"
  else
    local rc=$?
    log "失败：${label}（退出码 ${rc}）"
  fi
}

# 系统级兜底（launchd 调用）：自动化任务没跑起来时补跑，正常时几乎零开销。
# 背景（2026-12-15）：三个同步任务已在 WorkBuddy 自动化里按时执行（日志可证），
# 但它们依赖 WorkBuddy 在运行；而 launchd 里只有财务服务本身。
# 这里不新建重复调度，而是检查「今天/本周一该跑的跑了没」，没跑才补。
catchup_crm(){
  if ! in_schedule "crm"; then return 0; fi
  local today
  today=$(date +%Y-%m-%d)
  if grep -q "\[$today .*\] === CRM 定时同步结束 ===" "$LOG_DIR/scheduled_sync.log" 2>/dev/null; then
    return 0
  fi
  log "兜底：今天未见 CRM 同步完成记录，补跑"
  "$0" crm
}

catchup_dingtalk(){
  local today dow marker
  today=$(date +%Y-%m-%d); dow=$(date +%u)
  [ "$dow" = "1" ] || return 0
  marker=$(date +%H)
  if [ "$marker" \> "09" ]; then
    if ! grep -q "\[$today .*\] === 钉钉考勤定时同步结束 ===" "$LOG_DIR/scheduled_sync.log" 2>/dev/null; then
      log "兜底：今天未见钉钉考勤同步完成记录，补跑"
      "$0" dingtalk-attendance
    fi
  fi
  if [ "$marker" \> "09" ]; then
    if ! grep -q "\[$today .*\] === 钉钉人员台账定时同步结束 ===" "$LOG_DIR/scheduled_sync.log" 2>/dev/null; then
      log "兜底：今天未见钉钉台账同步完成记录，补跑"
      "$0" dingtalk-roster
    fi
  fi
}

case "$MODE" in
  catchup)
    catchup_crm
    catchup_dingtalk
    exit 0
    ;;
  crm)
    require_crm
    if ! in_schedule "crm"; then log "CRM 仅每天 17:00 执行，当前时间不符合，跳过"; exit 0; fi
    log "=== CRM 定时同步开始（每天 17:00，9 类实体） ==="
    run_step "CRM 9类实体同步" "$PY" "$ROOT/scripts/import_crm.py"
    log "=== CRM 定时同步结束 ==="
    ;;
  dingtalk-attendance)
    require_dingtalk
    if ! in_schedule "dingtalk-attendance"; then log "钉钉考勤仅每周一执行，今天非周一，跳过"; exit 0; fi
    local_period=$(date +%Y-%m)
    log "=== 钉钉考勤定时同步开始（周一 09:00，期间 ${local_period}，只生成待确认） ==="
    run_step "钉钉当月考勤抓取" "$PY" "$ROOT/scripts/sync_dingtalk.py" api "$local_period"
    log "=== 钉钉考勤定时同步结束 ==="
    ;;
  dingtalk-roster)
    require_dingtalk
    if ! in_schedule "dingtalk-roster"; then log "钉钉人员台账仅每周一执行，今天非周一，跳过"; exit 0; fi
    log "=== 钉钉人员台账定时同步开始（周一 09:30） ==="
    run_step "钉钉在职名单同步" "$PY" "$ROOT/scripts/sync_dingtalk_roster.py"
    run_step "钉钉离职状态同步" "$PY" "$ROOT/scripts/sync_dingtalk_resignation.py"
    log "=== 钉钉人员台账定时同步结束 ==="
    ;;
  *)
    log "未知同步模式：$MODE"
    echo "用法：$0 {crm|dingtalk-attendance|dingtalk-roster|schedule|check}" >&2
    exit 1
    ;;
esac
