#!/bin/bash
#
# swiftbar-watchdog — 读取 SwiftBar 菜单真实渲染状态（辅助访问），
# 检测增量更新损坏（总项塌陷 / 可点数塌陷）并自动全量重建。
# 防风暴：每小时最多自动重启 2 次。日志: ~/.cache/ai-daily/watchdog.log
#
CACHE="$HOME/.cache/ai-daily"
LOG="$CACHE/watchdog.log"
mkdir -p "$CACHE"

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

# SwiftBar 没跑就直接拉起
if ! pgrep -x SwiftBar >/dev/null; then
    open -a SwiftBar
    log "SwiftBar 未运行 → 已拉起"
    exit 0
fi

# 读菜单：优先免点击（SwiftBar 预构建）；读不到再点击展开（屏幕闪现 ~0.5s）
read_menu() {
osascript <<'AS' 2>/dev/null
tell application "System Events"
  tell process "SwiftBar"
    set sbar to menu bar item 1 of menu bar 1
    set total to 0
    try
      set total to count of menu items of menu 1 of sbar
    end try
    if total is 0 then
      click sbar
      delay 0.4
    end if
    set total to count of menu items of menu 1 of sbar
    set en to 0
    set dis to 0
    repeat with mi in menu items of menu 1 of sbar
      try
        if enabled of mi then
          set en to en + 1
        else
          set dis to dis + 1
        end if
      end try
    end repeat
    key code 53
    return (total as text) & "," & (en as text) & "," & (dis as text)
  end tell
end tell
AS
}

OUT=$(read_menu)
TOTAL=$(echo "$OUT" | cut -d, -f1)
EN=$(echo "$OUT" | cut -d, -f2)
DIS=$(echo "$OUT" | cut -d, -f3)

if [ -z "$TOTAL" ] || [ "$TOTAL" = "0" ]; then
    log "读取失败（AX 不可用或菜单未构建），跳过本次检测"
    exit 0
fi

# 健康基线：总项 ~40 / 可点 ~23。损坏特征：行数塌陷或可点数塌陷。
if [ "$TOTAL" -lt 30 ] || [ "$EN" -lt 18 ]; then
    # 防风暴：过去 1 小时内最多自动重启 2 次（epoch 戳文件）
    STAMPS="$CACHE/restart-stamps"
    NOW=$(date +%s)
    touch "$STAMPS"
    awk -v cut="$((NOW - 3600))" '$1 > cut' "$STAMPS" > "$STAMPS.tmp" && mv "$STAMPS.tmp" "$STAMPS"
    if [ "$(wc -l < "$STAMPS" | tr -d ' ')" -ge 2 ]; then
        log "检测到损坏(总项=$TOTAL 可点=$EN)但 1 小时内已重启 2 次，跳过（等待下个周期）"
        exit 0
    fi
    echo "$NOW" >> "$STAMPS"
    log "AUTO-RESTART：检测到损坏（总项=$TOTAL 可点=$EN 灰=$DIS）→ 全量重建"
    killall SwiftBar 2>/dev/null
    sleep 2
    open -a SwiftBar
else
    log "健康（总项=$TOTAL 可点=$EN 灰=$DIS）"
fi

# 日志轮转
[ -f "$LOG" ] && [ "$(stat -f %z "$LOG")" -gt 100000 ] && tail -500 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"

exit 0
