#!/bin/bash
#
# sync.sh — 把本机运行中的文件同步回仓库（模板化 + 提交）
# 用法：
#   ./sync.sh "修复了xx"       # 模板化 + commit
#   ./sync.sh -p "修复了xx"    # 模板化 + commit + push
#
set -euo pipefail
cd "$(dirname "$0")"

PUSH=0
[ "${1:-}" = "-p" ] && { PUSH=1; shift; }
MSG="${1:-sync: update from running system}"

BIN="$HOME/bin"
PY="$(head -1 "$BIN/ai-daily-report.py" | sed 's|^#!||')"

# 本地实例 → 仓库模板（路径替换为占位符）
sed "s|$PY|__PYTHON__|g"                "$BIN/ai-daily-report.py"               > aihot-report.py
sed -e "s|$PY|__PYTHON__|g"            "$BIN/swiftbar/ai-daily.30m.sh"         > swiftbar/ai-daily.30m.sh
sed -e "s|$PY|__PYTHON__|g"            "$BIN/swiftbar/open-page.sh"            > swiftbar/open-page.sh
cp                                        "$BIN/ai-security-projects.json"       config/ai-security-projects.json
sed -e "s|$HOME|__HOME__|g" \
    -e "s|$PY|__PYTHON__|g"            "$HOME/Library/LaunchAgents/com.ai.daily-notify.plist" > launchd/com.ai.daily-notify.plist

# 防呆：不允许把未模板化的真实路径带进仓库
if grep -rq "$HOME" --include="*.py" --include="*.sh" --include="*.plist" .; then
    echo "✗ 检测到残留真实路径，已中止（请检查上方 sed 规则）"
    git checkout -- aihot-report.py swiftbar/ launchd/ config/ 2>/dev/null || true
    exit 1
fi

if git diff --quiet && git diff --cached --quiet; then
    echo "· 本地与仓库无差异，无需提交"
else
    git add -A
    git commit -m "$MSG"
    echo "✓ 已提交: $MSG"
fi

if [ $PUSH -eq 1 ]; then
    git push
    echo "✓ 已推送"
else
    echo "· 未推送（加 -p 参数可同时 push）"
fi
