#!/bin/bash
#
# swiftbar-restart — SwiftBar 菜单栏完整重建（实测可靠序列）
# 背景：macOS 26 上 SwiftBar 重启后状态项可能不渲染（占位但不绘制），
# 退出→重启 ControlCenter→启动→重启 Dock 的组合可稳定恢复。
# 菜单内「菜单异常？重启 SwiftBar」与每日定时任务均调用本脚本。
#
osascript -e 'tell application "SwiftBar" to quit' >/dev/null 2>&1
sleep 2
killall ControlCenter >/dev/null 2>&1
sleep 4
open -a /Applications/SwiftBar.app
sleep 12
killall Dock >/dev/null 2>&1
exit 0
