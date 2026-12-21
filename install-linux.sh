#!/bin/bash
#
# aihot-reader Linux 安装
# 菜单栏：GNOME 需 Argos 扩展（BitBar 兼容）；其他桌面可用任意 BitBar 兼容工具
# 定时：systemd user timers（早报通知 + 安全数据刷新）
# 数据层与 macOS 完全一致（同一份生成器）
#
set -euo pipefail
SRC_DIR="$(cd "$(dirname "$0")" && pwd)"
PREFIX="$HOME/bin"
PYTHON="${PYTHON:-$(command -v python3)}"
[ -x "$PYTHON" ] || { echo "✗ 需要 python3 ≥ 3.10"; exit 1; }
"$PYTHON" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' || {
    echo "✗ Python 版本需 ≥ 3.10"; exit 1; }
command -v curl >/dev/null || { echo "✗ 需要 curl"; exit 1; }

mkdir -p "$PREFIX" "$HOME/.config/aihot-reader"

# ── 生成器 + 配置（数据层平台无关）──
sed -e "s|__PYTHON__|$PYTHON|g" "$SRC_DIR/aihot-report.py" > "$PREFIX/ai-daily-report.py"
cp "$SRC_DIR/config/ai-security-projects.json" "$PREFIX/ai-security-projects.json"
cp "$SRC_DIR/config/bloggers.json" "$PREFIX/bloggers.json"
cp "$SRC_DIR/config/focus.json" "$PREFIX/focus.json" 2>/dev/null || true
cp "$SRC_DIR/VERSION" "$PREFIX/VERSION"
chmod +x "$PREFIX/ai-daily-report.py"
echo "✓ 生成器: $PREFIX/ai-daily-report.py"

# ── 菜单栏插件（BitBar/Argos 兼容格式；无 SwiftBar 时可被任意兼容工具运行）──
mkdir -p "$HOME/.local/share/argos"
sed -e "s|__PYTHON__|$PYTHON|g" "$SRC_DIR/swiftbar/ai-daily.1h.sh" > "$HOME/.local/share/argos/aihot.1h.arg"
chmod +x "$HOME/.local/share/argos/aihot.1h.arg"
echo "✓ 插件: ~/.local/share/argos/aihot.1h.arg（GNOME 装 Argos 扩展即可用）"

# ── systemd user：早报通知 + 安全数据每日刷新 ──
U="$HOME/.config/systemd/user"
mkdir -p "$U"
cat > "$U/aihot-notify.service" <<EOF
[Unit]
Description=aihot-reader morning notification

[Service]
Type=oneshot
Environment=AIHOT_PLATFORM=linux
ExecStart=$PYTHON $PREFIX/ai-daily-report.py --notify
EOF
cat > "$U/aihot-notify.timer" <<EOF
[Unit]
Description=aihot morning notify (08:15/08:45/09:15)

[Timer]
OnCalendar=*-*-* 08:15,08:45,09:15
Persistent=true

[Install]
WantedBy=timers.target
EOF
cat > "$U/aihot-security.service" <<EOF
[Unit]
Description=aihot security data refresh

[Service]
Type=oneshot
Environment=AIHOT_PLATFORM=linux
ExecStart=$PYTHON $PREFIX/ai-daily-report.py --refresh-security
EOF
cat > "$U/aihot-security.timer" <<EOF
[Unit]
Description=aihot security daily refresh

[Timer]
OnCalendar=*-*-* 00:08:00
Persistent=true

[Install]
WantedBy=timers.target
EOF
if command -v systemctl >/dev/null 2>&1; then
    systemctl --user daemon-reload
    systemctl --user enable --now aihot-notify.timer aihot-security.timer
    echo "✓ 定时器: aihot-notify.timer / aihot-security.timer"
else
    echo "⚠ 未检测到 systemd——通知/定时不可用（其余功能不受影响）"
fi

# ── 回填最近 7 天归档 ──
"$PYTHON" "$PREFIX/ai-daily-report.py" --backfill 7
echo "✓ 完成。归档: ~/Documents/AI日报；菜单栏插件按所用工具放置（Argos: ~/.local/share/argos）"
