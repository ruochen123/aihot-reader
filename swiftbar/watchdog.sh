#!/bin/bash
#
# swiftbar-watchdog v3 — 两层守护（不再 AX 点击菜单，避免幽灵状态项）：
#   1. 进程存活：死了 → 拉起
#   2. 落位检测：状态项坐标不可读（=未绘制到屏幕）→ 跑 swiftbar-restart.sh 全量重建
# 日志: ~/.cache/ai-daily/watchdog.log；自动重建每小时最多 2 次（防风暴）
#
CACHE="$HOME/.cache/ai-daily"
LOG="$CACHE/watchdog.log"
mkdir -p "$CACHE"

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

if ! pgrep -x SwiftBar >/dev/null; then
    log "SwiftBar 未运行 → 已拉起"
    open -a SwiftBar
    exit 0
fi

# 落位检测：坐标可读 = 已绘制；读不到 = 幽灵项
POS=$(osascript -e 'tell application "System Events" to tell process "SwiftBar"
    try
        return (item 1 of position of menu bar item 1 of menu bar 1) as text
    on error
        return "GHOST"
    end try
end tell' 2>/dev/null)

if [ "$POS" = "GHOST" ] || [ -z "$POS" ]; then
    STAMPS="$CACHE/restart-stamps"
    NOW=$(date +%s)
    touch "$STAMPS"
    awk -v cut="$((NOW - 3600))" '$1 > cut' "$STAMPS" > "$STAMPS.tmp" && mv "$STAMPS.tmp" "$STAMPS"
    if [ "$(wc -l < "$STAMPS" | tr -d ' ')" -ge 2 ]; then
        log "检测到幽灵状态项，但 1 小时内已重建 2 次，跳过"
        exit 0
    fi
    echo "$NOW" >> "$STAMPS"
    log "AUTO-RESTART：状态项未落位 → 全量重建"
    "$HOME/bin/swiftbar-restart.sh"
else
    log "健康（x=$POS）"
fi
exit 0
