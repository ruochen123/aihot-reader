#!/bin/bash
# 打开日报页（若是今日日报则清除菜单栏未读角标）并刷新菜单
P="$1"
D=$(basename "$P" .html)
__PYTHON__ "$HOME/bin/ai-daily-report.py" --mark-opened "$D" 2>/dev/null
/usr/bin/open "$P"
/usr/bin/open "swiftbar://refreshplugin?name=ai-daily" 2>/dev/null
