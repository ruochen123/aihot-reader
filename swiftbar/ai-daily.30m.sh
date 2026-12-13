#!/bin/bash
#
# AI 热点 · 本地阅读器 —— SwiftBar 菜单栏插件（30 分钟刷新）
#
# <swiftbar.title>AI 热点 · 本地阅读器</swiftbar.title>
# <swiftbar.version>2.0</swiftbar.version>
# <swiftbar.author>ruochen123</swiftbar.author>
# <swiftbar.desc>热榜 · 日报 · 周月报 · 额度重置 · 安全追踪｜本地归档全文搜索｜零 token</swiftbar.desc>
# <swiftbar.about>在菜单栏一眼看尽 AI 圈：5 分钟级实时热榜、每日 08:00 日报、周报/月报回顾、Codex/Claude/Grok 额度重置日历、AI 安全项目追踪（3 天周期）。全部内容同步归档到 ~/Documents/AI日报 的阅读级网页，支持本地全文搜索与前后日导航。数据匿名拉取 aihot.news 与 GitHub 公开接口，零 token、零账号、零上传。</swiftbar.about>
# <swiftbar.refreshOnOpen>true</swiftbar.refreshOnOpen>
#
exec __PYTHON__ "$HOME/bin/ai-daily-report.py" --swiftbar
