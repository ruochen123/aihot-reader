#!/bin/bash
# 打开日报页（若是今日日报则后台清除菜单栏未读角标）
# 顺序原则：浏览器先出现（瞬时），清角标/刷新菜单放后台
P="$1"
D=$(basename "$P" .html)
CACHE="$HOME/.cache/ai-daily"
mkdir -p "$CACHE"
/usr/bin/open "$P"
(
  TODAY=$(TZ=Asia/Shanghai date +%F)
  if [ "$D" = "$TODAY" ]; then
    printf '{"opened":"%s"}\n' "$TODAY" > "$CACHE/read-state.tmp"
    mv "$CACHE/read-state.tmp" "$CACHE/read-state.json"
  fi
  /usr/bin/open "swiftbar://refreshplugin?name=ai-daily" 2>/dev/null
) >/dev/null 2>&1 &
