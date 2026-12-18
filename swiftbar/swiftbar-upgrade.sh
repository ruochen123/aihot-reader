#!/bin/bash
#
# swiftbar-upgrade — aihot-reader 升级：拉取仓库最新代码并重新部署
# 菜单「🆕 升级」行与用户手动执行共用。日志: ~/.cache/ai-daily/upgrade.log
#
set -e
SRC="${AIREADER_SRC:-__SRC__}"
REPO_URL="https://github.com:443/ruochen123/aihot-reader.git"
LOG="$HOME/.cache/ai-daily/upgrade.log"
mkdir -p "$(dirname "$LOG")"
{
  echo "[$(date '+%F %T')] 升级开始"
  if [ -d "$SRC/.git" ]; then
    git -C "$SRC" pull --ff-only https://github.com:443/ruochen123/aihot-reader.git main
  else
    git clone --depth 1 "$REPO_URL" "$SRC"
    SRC="$SRC"  # 首次克隆后 install.sh 从克隆目录安装
  fi
  bash "$SRC/install.sh"
  rm -f "$HOME/.cache/ai-daily/update-state.json"  # 清节流：升级后升级行立即消失
  open "swiftbar://refreshplugin?name=ai-daily" 2>/dev/null || true
  osascript -e 'display notification "升级完成，菜单已刷新" with title "AI 热点 · 升级"' 2>/dev/null || true
  echo "[$(date '+%F %T')] 升级完成"
} >> "$LOG" 2>&1
