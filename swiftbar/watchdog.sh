#!/bin/bash
#
# swiftbar-watchdog v4 — 两层守护 + 分级处置（不 AX 点击菜单，无幽灵风险）
#   检测：进程存活；状态项坐标可读性（只读属性，不点击）
#   判定：单次读不到 ≠ 故障（实时活动进出/AX 抖动常致瞬态误读）
#         连续 3 次（间隔 ~12s）读不到才判定为真·未落位
#   处置（最轻优先）：
#     第一步 killall Dock（菜单栏层重绘，通常已足够）
#     仍读不到 → swiftbar-restart.sh 全量重建（退出→CC 重启→启动→Dock）
#   防风暴：恢复类动作每小时最多 4 次
# 日志: ~/.cache/ai-daily/watchdog.log（轮转 100KB）
#
CACHE="$HOME/.cache/ai-daily"
LOG="$CACHE/watchdog.log"
STAMPS="$CACHE/restart-stamps"
mkdir -p "$CACHE"

log() { echo "[$(date '+%F %T')] $*" >> "$LOG"; }

read_pos() {
osascript -e 'tell application "System Events" to tell process "SwiftBar"
    try
        return (item 1 of position of menu bar item 1 of menu bar 1) as text
    on error
        return "GHOST"
    end try
end tell' 2>/dev/null
}

# 0) 进程存活
if ! pgrep -x SwiftBar >/dev/null; then
    log "SwiftBar 未运行 → 已拉起"
    open -a SwiftBar
    exit 0
fi

# 1) 三连读判定（单次瞬态误读直接放行）
G=0
for i in 1 2 3; do
    P=$(read_pos)
    [ "$P" != "GHOST" ] && break
    G=$((G + 1))
    [ $i -lt 3 ] && sleep 12
done
if [ "$G" -lt 3 ]; then
    exit 0   # 健康：安静退出，不写日志（避免日志噪音）
fi

# 2) 防风暴：过去 1 小时恢复动作 ≤ 4 次
NOW=$(date +%s)
touch "$STAMPS"
awk -v cut="$((NOW - 3600))" '$1 > cut' "$STAMPS" > "$STAMPS.tmp" && mv "$STAMPS.tmp" "$STAMPS"
if [ "$(wc -l < "$STAMPS" | tr -d ' ')" -ge 4 ]; then
    log "连读 3 次未落位，但 1 小时内已恢复 4 次 → 等待下个周期"
    exit 0
fi
echo "$NOW" >> "$STAMPS"

# 3) 场景健康性基准：ControlCenter 时钟可读 = 菜单栏场景正常，
#    我们不在 = 被实时活动/溢出顶位（重启无法解决，安静等待让位）
CLOCK=$(osascript -e 'tell application "System Events" to tell process "ControlCenter"
    try
        return (item 1 of position of menu bar item 1 of menu bar 1) as text
    on error
        return "GHOST"
    end try
end tell' 2>/dev/null)
if [ "$CLOCK" != "GHOST" ] && [ "$CLOCK" -gt 500 ]; then
    NOW2=$(date '+%F %T')
    LAST=$(tail -1 "$LOG" 2>/dev/null)
    case "$LAST" in *"顶位"*) ;; *) log "状态项未落位但场景正常 → 疑似被实时活动/溢出顶位，等待让位（非故障）" ;; esac
    exit 0
fi

# 场景本身损坏（CC 时钟也不可读）：任何处置（Dock/全量重建）都无法修复，
# 且每次处置都会让状态栏闪动 → 停止一切处置，静默等待注销/重登录恢复
if [ "$CLOCK" = "GHOST" ]; then
    LAST=$(tail -1 "$LOG" 2>/dev/null)
    case "$LAST" in *"场景损坏"*) ;; *) log "场景损坏：跳过处置，等待注销/重登录恢复" ;; esac
    exit 0
fi

# 4) 场景异常才进入分级处置：先 Dock 重绘（轻），确认无效再全量重建（重）
log "状态项连续 3 次未落位且场景异常 → 第一步：Dock 重绘"
killall Dock >/dev/null 2>&1
sleep 5
P=$(read_pos)
if [ "$P" != "GHOST" ]; then
    log "Dock 重绘后落位恢复（x=$P）✓"
    exit 0
fi
log "Dock 无效 → 第二步：全量重建"
"$HOME/bin/swiftbar-restart.sh"
sleep 5
P=$(read_pos)
if [ "$P" != "GHOST" ]; then
    log "全量重建后落位恢复（x=$P）✓"
else
    log "重建后仍未落位（可能被实时活动顶位/刘海溢出）→ 下个周期再观察"
fi

# 日志轮转 100KB
[ -f "$LOG" ] && [ "$(stat -f %z "$LOG")" -gt 100000 ] && tail -400 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
exit 0
