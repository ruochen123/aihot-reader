# aihot-reader · AI 热点菜单栏阅读器

在 macOS 菜单栏一眼看尽 AI 圈：**实时热榜、每日日报、周报/月报回顾、各家 AI 产品额度重置日历、AI 安全项目追踪**——全部内容同步归档为阅读级本地网页，支持全文搜索、已读/稍后读。数据来自 [aihot.news](https://aihot.news) 与 GitHub 公开接口，**零 token、零账号、零上传**。

## 特性

- 🌡️ **实时热榜**：热度 Top10 事件（约 5 分钟级更新），点开直达事件页
- 📰 **每日日报**：每天 08:00 自动上线，菜单栏图标显示未读条数，点开自动清除
- 🗓️ **周报 / 月报**：周一、每月 1 日的周期回顾，自动归档
- 🔔 **早报通知**：macOS 原生通知（08:15/08:45/09:15 三重兜底 + 关机补查，每天最多一条）
- ⏱️ **额度重置日历**：Codex / Claude / Antigravity / Grok Bot 近期 reset 事件
- 🔐 **安全项目追踪**：自定义 GitHub 项目清单，3 天周期，星标增量 + 活跃度状态
- 🔎 **安全项目发现（双信源雷达）**：📣 新闻溯源——打捞最近 14 天日报安全条目、顺原文提取仓库（正在被讨论）；🔎 GitHub 探索——每周主题搜索 ai-security / llm-security / red-teaming 等方向的活跃仓库（正在崛起）。按热度×提及×活跃排序生成候选页（`discover.html`），附可复制的观察名单 JSON——**发现全自动，入选人工**；新闻候选带 AI 相关性过滤（仅看 repo+描述），每期限额（溯源 8 篇 / 富化 6 仓 / 搜索 5 查询周更），GitHub 匿名 API 无忧
- 📚 **本地归档**：`~/Documents/AI日报` 下的自包含 HTML，按月分组、每天附头条
- 🔍 **全史搜索**：精选全集本地镜像（5300+ 条、2015 年至今，snapshot+changes 日增量同步），按月分片懒加载，可搜到 API 也查不到的内容
- 🧵 **事件时间线**：热榜 Top10 事件本地渲染（AI 综述 + 全部报道时间线）
- 🗂 **分类时间线**：最近 7 天全量精选按分类浏览（含未进日报条目）
- 📊 **趋势洞察**：公司热度/分类分布/周收录量，纯本地计算零 API
- ✅ **已读 / 稍后读**：点过标灰、仅看未读、跨页面稍后读列表（存浏览器 localStorage）
- ♻️ **数据治理**：事件页/缓存 14 天回收、通知哨兵 30 天、发现候选池封顶 200——归档永久保留，缓存类稳态不膨胀
- 🩺 **自愈机制**：看门狗每 10 分钟读取菜单真实渲染状态（辅助访问），检测到行数/可点数塌陷即自动全量重建并记日志（每小时最多 2 次防风暴）；菜单内一键「重启 SwiftBar」；launchd 每天 4 次定时重建。宿主 bug 详见架构文档踩坑记录
- 🎛️ **毛玻璃 UI**：深浅色自适应、SF Symbol 图标、卡片式排版

## 架构

> 深度版（各层设计动机、缓存/TTL 预算表、发现引擎、性能实测、演进史）：[docs/architecture.md](docs/architecture.md)

```
aihot.news API ──┐
GitHub API ──────┴─▶ aihot-report.py
                        ├─ 菜单快路径 --swiftbar：只读缓存渲染，零写盘，<100ms
                        │    └─ 派生后台 --build：flock 互斥 + 全并行抓取 + 变更跳写
                        ├─▶ ~/Documents/AI日报/*.html   阅读页/归档/搜索
                        └─▶ SwiftBar 菜单（30 分钟 + refreshOnOpen 即点即新）
launchd（08:15/45 + 09:15）─▶ --notify ─▶ macOS 原生通知（哨兵去重）
```

分层设计：**数据层/阅读层纯 Python + curl + HTML，可移植；仅触达层（SwiftBar/launchd/osascript）绑定 macOS**。

**性能设计**（实测，M 系列 + 正常网络）：

| 交互 | 耗时 | 手段 |
|---|---|---|
| 点开菜单（缓存热） | ~55ms | 快路径零写盘、零网络 |
| 点开菜单（TTL 全过期） | ~0.2s | 只同步等 1 个热榜短抓取（3s 超时），其余用旧值 |
| 点「打开今日日报」 | ~0.14s | 纯 shell，浏览器先行，清角标后台化 |
| 后台构建 | 异步 | 8 路 curl 并行（原为串行）、内容未变跳写、14 天前条目索引只留标题控增长 |

## 快速开始

前置：macOS 13+、Python ≥ 3.10、curl、[SwiftBar](https://swiftbar.app)（`brew install --cask swiftbar`）

```bash
git clone https://github.com/ruochen123/aihot-reader.git
cd aihot-reader
./install.sh          # 幂等，可重复执行
```

装完菜单栏出现 ✨ 图标即成功。建议在 SwiftBar 设置里勾选 **Launch SwiftBar on login**。

## 每天的样子

```
08:05  SwiftBar 菜单全量重建（自愈例检）
08:00  日报发布 → 08:15 macOS 通知弹出（头条 + 条数）
任意时刻  菜单栏 ✨N → 悬停分区速览 / 打开今日日报（角标清除）
阅读中   点标题标灰已读 · ☆ 稍后读 · 仅看未读
回头看   归档首页：搜索 / 稍后读列表 / 周·月报 / 按月翻历史
```

## 自定义

- **刷新频率**：插件文件名即周期，默认 `ai-daily.1h.sh`（每小时，降低 SwiftBar 增量渲染损坏的触发频率）——改成 `ai-daily.30m.sh` / `ai-daily.2h.sh` 即换周期，改完点菜单「立即刷新」
- **安全追踪清单**：编辑 `~/bin/ai-security-projects.json`（name / repo / description）
- **条目分类 emoji**：`aihot-report.py` 顶部 `EMOJI` 字典
- **菜单栏图标**：标题行 `:sparkles:` 换任意 [SF Symbol](https://developer.apple.com/sf-symbols/) 名

## API 预算

aihot.news 限额：**每 IP 每小时 150 次**（与浏览器访问共享）。本工具日常用量：

| 数据 | 缓存 | 用量 |
|---|---|---|
| 日报 | 30 分钟 | ~48/天 |
| 热榜 | 15 分钟 | ~4/小时峰值 |
| 额度重置 | 24 小时 | 4/天 |
| 周报/月报 | 6 小时 | ~8/天 |
| 安全追踪 | 3 天 | 10 次/3 天 |

## SwiftBar 协议踩坑记录（2.1.1 源码验证）

给写 SwiftBar 插件的人，都是实测踩出来的：

1. **`submenu=` 参数不存在**——子菜单只能用行首 `--` 缩进（xbar 风格）
2. **首个 `---` 之前只放 1 行**——多行标题会被每 5 秒轮播；带 `href` 的标题行被轮到时，点击图标 = 打开链接而非展开菜单
3. **状态栏标题行不认 `sfimage=`**——它只作用于菜单项；标题行放 SF Symbol 要用 `:symbol.name:` 语法（`symbolize` 默认开启）
4. **参数必须在 `|` 之后**——漏写管道符时 `href=…` 会被当正文，菜单项失去动作而渲染成灰色禁用态
5. 不带引号的参数值在**第一个空格处截断**（解析器支持 `"引号值"`）

## 卸载

```bash
launchctl unload ~/Library/LaunchAgents/com.ai.daily-notify.plist
rm ~/Library/LaunchAgents/com.ai.daily-notify.plist
rm -rf ~/bin/swiftbar ~/bin/ai-daily-report.py ~/bin/ai-security-projects.json
rm -rf ~/Documents/AI日报 ~/.cache/ai-daily      # 如需清数据
```

## 致谢

- [AIHOT](https://aihot.news)（[开源引擎](https://github.com/KKKKhazix/AIHOT)）— 数据源，匿名免费 API
- [SwiftBar](https://swiftbar.app) — 菜单栏宿主

## License

MIT
