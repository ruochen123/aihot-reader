#!/bin/bash
# GitHub 配额重置后补拉安全追踪（每日 00:08，避开白天用量高峰）
__PYTHON__ "$HOME/bin/ai-daily-report.py" --refresh-security >> "$HOME/.cache/ai-daily/backfill.log" 2>&1
open "swiftbar://refreshplugin?name=ai-daily" >/dev/null 2>&1
exit 0
