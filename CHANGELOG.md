# 更新日志

> 由 sync.sh 维护：每次同步提交自动追加当日条目（新→旧）。

## 2026-12-26
- fix: 博主 slug 提升到循环头（纯 json 源博主的 NameError）——数字生命卡兹克接入完成
- feat: 博主动态 +数字生命卡兹克（官网 articles.json 文章目录源，json 源类型）

## 2026-12-22
- feat: 观察名单 +全链哨兵 Sentinel（攻防一体网络安全 Agent，蓝队向）

## 2026-12-21
- feat: 日报页安全追踪按分类聚合排序（自主渗透→工具扫描→防护→Skill）+ 分类 chip 标注，与菜单/trends 语言一致
- sync: update from running system
- feat: Linux 适配——install-linux.sh（systemd user timers + Argos 插件 + 优雅降级）；生成器平台分支（notify-send/xbar 参数剥离）；README Linux 前置说明；focus.json 纳入交付与回流

## 2026-12-20
- fix: 趋势排行行元组解包顺序错位（cat/repo/pushed 错位导致链接与文案全错）——对齐 append 顺序
- feat: 安全追踪按分类分组（自主渗透 Agent/安全工具与扫描/防护/Skill 插件）——菜单分类子菜单 + 趋势排行分类标注
- fix: 升级脚本收敛（守卫+HTTPS:443+节流清理统一），token 支持恢复入库
- feat: 观察名单 +2（TSec 黑客松系）——BreachWeave（一等奖 1/613）/BUUCTF_Agent，均活跃维护
- fix: 看门狗识别会话级场景损坏（CC 时钟不可读）→ 停止一切处置避免状态栏周期闪动，静默等待注销/重登录恢复
- fix: 看门狗 v4——三连读判定过滤瞬态误读 + 场景健康性基准（时钟可读=被实时活动顶位，安静让位不重启）+ 分级处置（Dock 重绘→全量重建）；每日全量重建 4x→1x（08:05）

## 2026-12-19
- fix: 仓库 watchdog plist 路径补齐（同上例，模板同步修正）

## 2026-12-18
- feat: 趋势页新增「安全项目 · 增量排行」——本期（3 天）星标增量降序 + 总星标 + 活跃灯，纯本地计算；每期抓取按日期累积星标历史（120 天封顶），为未来 30 天趋势图积累数据
- fix: 升级脚本 URL 显式 :443（免疫全局 insteadOf 的 SSH 重写）+ 升级后清更新检查节流（升级行即时消失）
- sync: update from running system
- release: v1.1.0
- sync: update from running system
- sync: update from running system
- sync: update from running system
- sync: update from running system
- sync: update from running system
- fix: 恢复被旧版归档部署覆盖的修复（更新系统/哨兵 neutral-404 等）——根因：归档测试用 git archive HEAD 部署时 HEAD 落后于 ~/bin，install.sh 将旧版覆盖回本机；此后归档测试前必须先 sync

## 2026-12-17
- fix: 看门狗 v3——新增落位检测（AX 只读坐标，无点击无幽灵风险）：状态项未绘制到屏幕即自动跑 swiftbar-restart.sh 完整序列；定时重建任务统一改用同一脚本（此前缺 killall Dock 导致每次定时重建后状态项未落位）
- fix: 升级引导补全——install.sh 烘焙用户 clone 位置到升级脚本(__SRC__)；老安装缺脚本时生成器自动自举，按钮永不失效
- fix: 哨兵误报修复——日报 08:00 发布，此前查询当天必 404 属预期节奏；sentinel 对当天日期的 404 不计失败（ neutral 处理），消除每晚的假'接口异常：日报'报警

## 2026-12-16
- feat: 观察名单 +4（SecSkills Agent 区块 + Vista_AX 横评新贵，16 项目）；新增每日 00:08 安全数据补拉任务（避开配额高峰）并入库
- feat: 观察名单 +4（横评新贵）——Gatyusha 喀秋莎(规则内①)/LuaN1aoAgent 鸾鸟/WindFtsy(②③)/dsh-pentest-tianji(④)，均出自 Vista_AX 九工具 GLM-5.3 统一横评；Lyan 因 172 天未维护落选
- feat: 安全追踪迭代——移除已归档 CAI，新增 SecSkills Agent 区块精选 5 个（Strix 80.7k/Shannon 54.6k/PentAGI 36.3k/OWASP Nettacker/CyberStrike），全部 90 天内活跃

## 2026-12-15
- feat: 观察名单 +ARTEX（BaaRai/ARTEX，自主 AI 渗透 Agent）
- fix: 安全追踪部分失败不再丢项目——失败的仓库沿用上期数据（增量为0不误报），仅计入 errors 提示；端到端验证注入必挂仓库其余项目无损
- refactor: ponytail 审查——删除 3 个死函数；修复菜单快路径藏 4 个同步网络请求的真回归(29s→0s)；重启按钮改调 swiftbar-restart.sh 并纳入交付；对抗套件常驻 tests/
- docs: 修正「热点消失」根因——macOS26 iPhone 实时活动占位+溢出隐藏第三方状态项（推翻此前会话级损坏误诊）；附官方关闭路径

## 2026-12-14
- fix: 幽灵状态项治理——swiftbar-refresh 改优雅退出（osascript quit 替代 killall）；watchdog v2 降为纯进程存活拉起（AX 点击菜单+强杀组合是幽灵项成因），待用户注销/重启清场后再评估恢复
- fix: sitemap 追踪改增量 diff 语义——构建型站点的 lastmod 是假信号，改为已知URL集合对比、只报新增页面（首跑播种基线）；修复首跑 blob=None 崩溃
- feat: 博主追踪支持 sitemap 类型——新增 MakerJackie Skills 精选站（279 页知识库，sitemap lastmod 增量，/skills/ 路径过滤）；现有博主 3 位
- feat: 博主动态追踪——歸藏/花叔 RSS 文章 + GitHub 新仓库（配置驱动 ~/bin/bloggers.json，可增删博主）；菜单「博主动态」子菜单 + bloggers.html 页面，6h 更新零 token
- fix: 哨兵观测断层——快速路径成功也记录哨兵（此前快速路径焐热缓存后，构建路径不再真拉，失败计数永远无法清零，⚠ 常挂）
- fix: 消除开机首看的日报延迟——后台构建内容落地后主动触发菜单重渲染（仅真实变更时触发，变更跳写保证无刷新循环）；开机序列变为：快路径首渲(昨日)→后台拉新(秒级)→自动重渲染(今日)

## 2026-12-13
- feat: 接口哨兵——唯一取数咽喉记录八族健康(HTTP码/连续失败/schemaVersion指纹)，上游变更(406/429/结构破坏/版本跳变)主动报警：系统通知(每族24h去重)+菜单⚠角标与异常行；修复并发原子写 tmp 冲突(pid+线程号唯一化)
- fix: 状态栏改纯文字「热点」——macOS26 状态栏不渲染符号附件（AX title 实证）；helpers 移出插件目录
- fix: 状态栏标题改「:sparkles: 热点」——macOS26 状态栏对符号附件渲染不可靠，文字兜底永显；helpers 移出插件目录（open-page/watchdog 不再被当插件每小时误执行）
- fix: sync.sh 跟随插件改名 1h；watchdog 显式 exit 0
- fix: SwiftBar 增量损坏复发（当日第二次），自愈频率从每日 1 次升为 4 次（08/12/18/22 点 05 分）
- docs+build: README/架构文档补齐数据治理与自愈机制说明；仓库收入 swiftbar-refresh plist；install.sh 安装双 launchd 任务
- fix: 图标改用 :symbol: 内联管线（状态栏同款，已被证实可用）+ sfcolor web 命名色（裸 hex 在 webColor 解析不可靠）；分区靛蓝单色系、安全子项绿/橙/红语义色
- style: 菜单图标回归（10分区 SF Symbol）+ 安全追踪苹果语义色活性圆点（circle.fill 绿/橙/红 per 子项，附图例行）——先前灰行根因为 SwiftBar 增量损坏（有自愈），sfimage 无辜
- fix: 定位大面积灰行根因——SwiftBar 2.1.1 增量菜单更新损坏渲染（源码 configureAction 证实输出侧无死行）；菜单加「重启 SwiftBar」一键自愈 + launchd 每日 08:05 全量重建
- style: HTML 注入克制 accent 系统（分区 accent 签+计数、kicker、快讯点、卡片标签、★星数前景强调）；菜单回退纯文字分区（sfimage 渲染不可控且与灰行相关），所有子行保证有动作（含额度重置行），修复无链接条目灰行兜底
- style: 菜单全面 SF Symbol 化（9分区 flame/sparkles/bolt/brain/shippingbox/newspaper/doc.text/lightbulb/shield/arrow.clockwise）+ 活信息优先排序（热榜→要点→快讯→分类）；HTML 去 emoji 极简化（分区纯字排+计数、安全元信息转纯文本、活性点 ●◐○）
- fix+feat: 本地数据治理 housekeep——事件页/缓存14天、通知哨兵30天、发现候选池封顶200；修复发现引擎新仓库富化时 info=None 崩溃（双信源重构引入）
- docs: 镜像/事件线/分类/趋势特性与预算说明
- feat: 深度挖掘 aihot 潜力——精选全集镜像(5345条/2015起, snapshot+changes)接入全史分片搜索；热榜Top10事件时间线本地页；分类时间线页；本地趋势分析(公司热度/分类/周趋势)
- chore: 清理机制验证标记，规范日志措辞
- chore: 新增 CHANGELOG.md（git 历史生成存量）+ sync.sh 提交自动记入更新日志
- chore: sync.sh 新增提交自动记入更新日志机制（本次为该机制的首个提交）
- aihot-reader: AI 热点菜单栏阅读器
- chore: ignore __pycache__
- chore: add sync.sh（本地运行版一键模板化同步回仓库）
- perf: 菜单快路径(零写盘/限网) + 后台构建(flock互斥+并行抓取+变更跳写) + open-page 纯shell先行开页；附19项对抗性审查通过
- fix: 恢复菜单「刷新安全数据」入口 + 显示上次检查日期
- feat: 安全项目发现——14天日报安全条目打捞+原文溯源提仓库+限额富化+候选页(discover.html)/菜单入口
- feat: 发现引擎双信源——新闻溯源 + GitHub 主题探索(周更,5查询限额内)；新闻候选加 AI 相关性过滤(仅看 repo+描述)
- docs: 发现引擎双信源说明
- feat: 观察名单+Pojun/sapper-v2；GitHub探索查询加强 AI 攻防方向（8 查询周更）
- docs: 新增架构深度说明 docs/architecture.md
- feat: 搜索索引按月分片+懒加载——内嵌仅14天全量（体积恒定），历史分片script标签按需回溯，孤儿分片自动清理
- docs: 索引分片懒加载设计说明
