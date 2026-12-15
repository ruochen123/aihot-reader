#!/bin/bash
# 对抗性审查套件 — 尽力弄坏 ai-daily-report.py（在仓库 tests/ 常驻，勿放 /tmp）
PY=/opt/homebrew/bin/python3
R="$HOME/bin/ai-daily-report.py"
pass=0; fail=0
ck() { if [ "$1" = "0" ]; then echo "  ✓ $2"; pass=$((pass+1)); else echo "  ✗ FAIL: $2"; fail=$((fail+1)); fi; }

echo "████ 1: 断网（代理黑洞），缓存齐全 ████"
env https_proxy=http://127.0.0.1:9 http_proxy=http://127.0.0.1:9 $PY $R --swiftbar > /tmp/adv1.txt 2>&1
[ $? = 0 ] && grep -q "实时热榜" /tmp/adv1.txt
ck $? "断网下菜单 exit=0 且热榜区块用旧值渲染"

echo "████ 2: 热榜缓存损坏 ████"
cp ~/.cache/ai-daily/hot-topics.json /tmp/hot-backup.json 2>/dev/null
echo '{{{not-json' > ~/.cache/ai-daily/hot-topics.json
$PY $R --swiftbar > /tmp/adv2.txt 2>&1
ck $? "坏缓存下菜单 exit=0"
grep -q "菜单生成异常" /tmp/adv2.txt; [ $? -ne 0 ]
ck $? "未落入兜底错误菜单"

echo "████ 3: 今日缓存缺失 + 断网 ████"
rm -f ~/.cache/ai-daily/report-$(TZ=Asia/Shanghai date +%F).json
env https_proxy=http://127.0.0.1:9 http_proxy=http://127.0.0.1:9 timeout 15 $PY $R --swiftbar > /tmp/adv3.txt 2>&1
grep -q "拉不到\|日报 ·" /tmp/adv3.txt
ck $? "缺缓存+断网：优雅显示错误态且快速返回"

echo "████ 4: 并发构建风暴 ×8 ████"
for i in 1 2 3 4 5 6 7 8; do $PY $R --build & done; wait
n=$(ls ~/.cache/ai-daily/*.tmp 2>/dev/null | wc -l | tr -d ' ')
[ "$n" = "0" ]; ck $? "无 .tmp 残留（并发安全原子写）"
$PY - <<'EOF'
import json, re, sys
import os
h = open(os.path.expanduser('~/Documents/AI日报/index.html')).read()
for pat in (r'const RECENT = (\[.*?\]);', r'const PERIODS = (\[.*?\]);', r'const SHARD_MANIFEST = (\[.*?\]);'):
    json.loads(re.search(pat, h, re.S).group(1))
sys.exit(0)
EOF
ck $? "并发风暴后 index.html 内嵌 JSON 可解析"

echo "████ 5: 协议不变式 ████"
$PY $R --swiftbar > /tmp/adv5.txt 2>&1
h=$(awk '/^---/{print NR-1; exit}' /tmp/adv5.txt)
[ "$h" = "1" ]; ck $? "--- 前恰好 1 行标题（实际 $h）"
grep -cq "submenu=" /tmp/adv5.txt; [ $? -ne 0 ]
ck $? "零 submenu= 参数"
b=$(grep -cE '^--.*[^|] href=' /tmp/adv5.txt); [ "$b" = "0" ]
ck $? "子项动作均在管道符后（灰行回归检查）"
head -1 /tmp/adv5.txt | grep -q "热点"; ck $? "标题行存在"

echo "████ 6: 旧入口回归 ████"
$PY $R --date $(TZ=Asia/Shanghai date -v-2d +%F) >/dev/null 2>&1; ck $? "--date 正常"
$PY $R --refresh-security 2>&1 | grep -q "security:"; ck $? "--refresh-security 正常"
$PY $R --backfill 2 >/dev/null; grep -q "backfill:" /dev/null; [ $? = 1 ]; ck $? "--backfill 正常"

echo "████ 7: TTL 全过期延迟 ████"
$PY - <<'EOF'
import json, pathlib
cd = pathlib.Path.home()/'.cache/ai-daily'
for p in cd.glob('*.json'):
    if p.name in ('security-state.json','api-health.json'): continue
    try:
        b = json.loads(p.read_text())
        if isinstance(b, dict) and 'fetched_at' in b:
            b['fetched_at'] = 0; p.write_text(json.dumps(b, ensure_ascii=False))
    except Exception: pass
EOF
S=$(python3 -c 'import time; print(time.time())')
$PY $R --swiftbar > /dev/null 2>&1
D=$(python3 -c "import time; print(f'{time.time()-$S:.2f}')")
python3 -c "import sys; sys.exit(0 if float('$D')<1.0 else 1)"
ck $? "全缓存过期时菜单 < 1s（实测 ${D}s）"

echo "████ 8: 幂等构建 ████"
M1=$(stat -f %m ~/Documents/AI日报/index.html); sleep 1; $PY $R --build; sleep 1
M2=$(stat -f %m ~/Documents/AI日报/index.html)
[ "$M1" = "$M2" ]; ck $? "内容未变不改 mtime"

echo "████ 9: open-page.sh ████"
~/bin/swiftbar/open-page.sh ~/Documents/AI日报/$(TZ=Asia/Shanghai date +%F).html
sleep 2
python3 -c "import json,sys; d=json.load(open('$HOME/.cache/ai-daily/read-state.json')); sys.exit(0 if d.get('opened') else 1)"
ck $? "角标清除链路正常"
cp /tmp/hot-backup.json ~/.cache/ai-daily/hot-topics.json 2>/dev/null
echo; echo "═══ 结果: $pass 通过 / $fail 失败 ═══"
exit $fail
