#!/bin/bash
#
# aihot-reader 安装脚本（macOS）
# 用法：./install.sh [--prefix ~/bin]
# 幂等：重复执行安全（覆盖文件、重载 launchd）
#
set -euo pipefail

PREFIX="${2:-$HOME/bin}"
PLUGIN_DIR="$PREFIX/swiftbar"
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"

# ── 前置检查 ────────────────────────────────────────────────────────────────
PYTHON=""
for c in /opt/homebrew/bin/python3 /usr/local/bin/python3 "$(command -v python3 2>/dev/null || true)"; do
    [ -x "$c" ] || continue
    if "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' 2>/dev/null; then
        PYTHON="$c"; break
    fi
done
[ -z "$PYTHON" ] && { echo "✗ 找不到 Python ≥ 3.10（dict|None 语法需要）"; exit 1; }
command -v curl >/dev/null || { echo "✗ 需要 curl"; exit 1; }
echo "✓ Python: $PYTHON"

# ── 安装文件（替换路径占位符）──────────────────────────────────────────────
mkdir -p "$PLUGIN_DIR"

sed -e "s|__PYTHON__|$PYTHON|g" "$SRC_DIR/aihot-report.py"        > "$PREFIX/ai-daily-report.py"
sed -e "s|__PYTHON__|$PYTHON|g" "$SRC_DIR/swiftbar/ai-daily.1h.sh" > "$PLUGIN_DIR/ai-daily.1h.sh"
sed -e "s|__PYTHON__|$PYTHON|g" "$SRC_DIR/swiftbar/open-page.sh"    > "$PREFIX/open-page.sh"
sed -e "s|__PYTHON__|$PYTHON|g" "$SRC_DIR/swiftbar/watchdog.sh"      > "$PREFIX/watchdog.sh"
sed -e "s|__PYTHON__|$PYTHON|g" "$SRC_DIR/swiftbar/swiftbar-restart.sh" > "$PREFIX/swiftbar-restart.sh"
sed -e "s|__PYTHON__|$PYTHON|g" "$SRC_DIR/swiftbar/security-backfill.sh" > "$PREFIX/security-backfill.sh"
cp "$SRC_DIR/config/ai-security-projects.json" "$PREFIX/ai-security-projects.json"
cp "$SRC_DIR/config/bloggers.json" "$PREFIX/bloggers.json"
cp "$SRC_DIR/config/focus.json" "$PREFIX/focus.json" 2>/dev/null || true
cp "$SRC_DIR/VERSION" "$PREFIX/VERSION"
sed -e "s|__SRC__|$SRC_DIR|g" "$SRC_DIR/swiftbar/swiftbar-upgrade.sh" > "$PREFIX/swiftbar-upgrade.sh"
chmod +x "$PREFIX/ai-daily-report.py" "$PLUGIN_DIR/ai-daily.1h.sh" "$PREFIX/open-page.sh" "$PREFIX/watchdog.sh" "$PREFIX/swiftbar-restart.sh"
chmod +x "$PREFIX/swiftbar-upgrade.sh"
echo "✓ 已安装到 $PREFIX （插件在 $PLUGIN_DIR ）"

# ── launchd 早报通知（08:15/08:45/09:15 + 开机补查）────────────────────────
for name in daily-notify swiftbar-refresh swiftbar-watchdog security-refresh; do
    PLIST_SRC="$SRC_DIR/launchd/com.ai.$name.plist"
    PLIST_DST="$HOME/Library/LaunchAgents/com.ai.$name.plist"
    sed -e "s|__HOME__|$HOME|g" -e "s|__PYTHON__|$PYTHON|g" "$PLIST_SRC" > "$PLIST_DST"
    launchctl unload "$PLIST_DST" 2>/dev/null || true
    launchctl load "$PLIST_DST"
    echo "✓ 已加载 com.ai.$name"
done

# ── SwiftBar 关联 ───────────────────────────────────────────────────────────
if [ -d /Applications/SwiftBar.app ]; then
    defaults write com.ameba.SwiftBar PluginDirectory -string "$PLUGIN_DIR"
    echo "✓ SwiftBar 插件目录已指向 $PLUGIN_DIR"
else
    echo "⚠ 未检测到 SwiftBar：brew install --cask swiftbar 或从 swiftbar.app 下载后重跑本脚本"
fi

# ── 首次数据回填 ────────────────────────────────────────────────────────────
echo "· 回填最近 7 天归档…"
"$PYTHON" "$PREFIX/ai-daily-report.py" --backfill 7
echo "✓ 完成。归档在 ~/Documents/AI日报，菜单栏点 ✨ 查看"
echo "  建议：SwiftBar → Preferences → 勾选 Launch SwiftBar on login"
