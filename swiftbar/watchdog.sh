#!/bin/bash
#
# swiftbar-watchdog v2 — 只做进程存活检测与拉起（不再 AX 点击菜单，
# 点击+强杀的组合是幽灵状态项的成因之一）。
# 菜单内容异常 → 点菜单内「菜单异常？重启 SwiftBar」或手动重开 SwiftBar。
# 日志: ~/.cache/ai-daily/watchdog.log
#
CACHE="$HOME/.cache/ai-daily"
LOG="$CACHE/watchdog.log"
mkdir -p "$CACHE"

if ! pgrep -x SwiftBar >/dev/null; then
    echo "[$(date '+%F %T')] SwiftBar 未运行 → 已拉起" | tee -a "$LOG"
    open -a SwiftBar
fi
exit 0
