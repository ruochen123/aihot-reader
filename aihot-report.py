#!__PYTHON__
"""AI HOT 本地阅读器（菜单栏 + HTML 归档）。

一条链路三件事：
  1. 取数 —— aihot.news 公开 API + GitHub（全部匿名、零 token、带磁盘缓存）
  2. 页面 —— ~/Documents/AI日报/ 下的自包含 HTML（日报/周报/月报/归档/搜索）
  3. 菜单 —— --swiftbar 输出 SwiftBar 协议文本（单行标题 + `--` 子项，勿用 submenu=）

用法：
  ai-daily-report.py --swiftbar          # 菜单栏模式（SwiftBar 每 30 分钟调）
  ai-daily-report.py --backfill 7        # 回填最近 N 天归档
  ai-daily-report.py --date 2026-12-01   # 生成指定日期页面
  ai-daily-report.py --refresh-security  # 强制刷新安全追踪
"""
import argparse
import fcntl
import html
import json
import os
import re
import subprocess
import threading
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

# ── 常量 ─────────────────────────────────────────────────────────────────────

UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36")

# 可选 GitHub token（零权限）：~/.config/aihot-reader/gh-token
# 仅用于提高 api.github.com 配额（60→5000/小时）；缺失/失效则优雅回退匿名。
def _gh_token() -> str:
    try:
        return (Path.home() / ".config" / "aihot-reader" / "gh-token").read_text().strip()
    except Exception:
        return ""
API = "https://aihot.news/api/v1"

CACHE_DIR = Path.home() / ".cache" / "ai-daily"
ARCHIVE_DIR = Path.home() / "Documents" / "AI日报"
ERROR_LOG = CACHE_DIR / "errors.log"

SECURITY_CONFIG = Path.home() / "bin" / "ai-security-projects.json"
SECURITY_STATE = CACHE_DIR / "security-state.json"
SECURITY_TTL = 3 * 86400

TTL = {  # 秒；注意 API 限额：每 IP 每小时 150 次（与浏览器共享）
    "today": 1800,      # 今天日报 30 分钟
    "hot": 900,         # 热榜 15 分钟（官方约 5 分钟刷新）
    "resets": 86400,    # 额度重置每天
    "period": 21600,    # 周报/月报 latest 指针 6 小时
}
RESET_PRODUCTS = [("codex", "Codex"), ("claude", "Claude"),
                  ("antigravity", "Antigravity"), ("grok-bot", "Grok Bot")]

# 博主动态（RSS + GitHub 新仓库，配置见 ~/bin/bloggers.json，可自行增删博主）
BLOGGERS_CONFIG = Path.home() / "bin" / "bloggers.json"
# 我的关注（关键词过滤，纯本地计算；配置见 ~/bin/focus.json）
FOCUS_CONFIG = Path.home() / "bin" / "focus.json"
BLOGGERS_TTL = 6 * 3600


# ── 基础工具 ─────────────────────────────────────────────────────────────────

def beijing_now() -> datetime:
    return datetime.now(timezone(timedelta(hours=8)))


def beijing_date(offset_days: int = 0) -> str:
    return (beijing_now() + timedelta(days=offset_days)).strftime("%Y-%m-%d")


def log_error(scope: str, exc) -> None:
    """错误只记文件，绝不让菜单/页面生成崩掉。"""
    try:
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        if ERROR_LOG.exists() and ERROR_LOG.stat().st_size > 200_000:
            ERROR_LOG.unlink()
        with open(ERROR_LOG, "a") as f:
            f.write(f"[{datetime.now().isoformat(timespec='seconds')}] {scope}: {exc!r}\n")
    except Exception:
        pass


def atomic_write(path: Path, text: str) -> None:
    """先写临时文件再替换；tmp 名含 pid+线程号，并发写同一目标不会互相踩踏。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(f"{path.suffix}.{os.getpid()}.{threading.get_ident()}.tmp")
    tmp.write_text(text)
    tmp.replace(path)


CHANGED: set = set()  # 本次构建中内容发生变化的页面（用于触发菜单重渲染）


def write_if_changed(path: Path, text: str) -> bool:
    """内容未变则跳过写盘（省 IO，也让构建幂等安静）。变更会记入 CHANGED。"""
    try:
        if path.exists() and path.read_text() == text:
            return False
    except Exception:
        pass
    atomic_write(path, text)
    CHANGED.add(path.name)
    return True


def http_get_json(url: str):
    # -w 附带 HTTP 状态码（哨兵需要区分 406/429/403 等上游变更类型）
    headers = ["-H", f"User-Agent: {UA}"]
    tok = _gh_token()
    if tok and "api.github.com" in url:
        headers += ["-H", f"Authorization: Bearer {tok}"]  # token 绝不发往第三方站点
    r = subprocess.run(
        ["curl", "-sf", "--compressed", *headers,
         "--connect-timeout", "8", "--max-time", "20", "-w", "\n%{http_code}", url],
        capture_output=True, text=True, timeout=30)
    body, _, code = (r.stdout or "").rpartition("\n")
    if r.returncode != 0 or not body.strip():
        sentinel_record(url, code or "net", None)
        return None
    try:
        data = json.loads(body)
    except json.JSONDecodeError:
        sentinel_record(url, code or "?", None)
        return None
    sentinel_record(url, code, data)
    return data


# ── 接口哨兵：在唯一取数咽喉上记录健康状态，上游变更主动报警 ────────────────
# 检测三类变更：HTTP 异常（406/429/403…）、schemaVersion 跳变、响应结构破坏。
# 报警双通道：系统通知（每族 24h 去重）+ 菜单状态行 ⚠（被动可见）。

API_HEALTH = CACHE_DIR / "api-health.json"
UPDATE_REPO = "ruochen123/aihot-reader"
UPDATE_STATE = CACHE_DIR / "update-state.json"


def read_local_version() -> str:
    try:
        return (Path.home() / "bin" / "VERSION").read_text().strip()
    except Exception:
        return "0.0.0"


def _vtuple(v: str):
    try:
        return tuple(int(x) for x in re.findall(r"\d+", v)[:3])
    except Exception:
        return (0, 0, 0)


def check_update() -> dict | None:
    """每 12h 对比一次远端仓库 VERSION（api.github.com 通道，配额无忧）。"""
    st = {}
    try:
        st = json.loads(UPDATE_STATE.read_text())
    except Exception:
        st = {}
    if time.time() - st.get("checked_at", 0) < 43200:
        return {"remote": st.get("remote"), "local": st.get("local")} \
            if st.get("available") else None
    local = read_local_version()
    remote = ""
    try:
        import base64
        d = http_get_json(f"https://api.github.com/repos/{UPDATE_REPO}/contents/VERSION")
        if d:
            remote = base64.b64decode(d["content"]).decode().strip()
    except Exception:
        remote = ""
    if not remote:
        # 远端获取失败（限流/网络）→ 1 小时后重试，而非等满 12h 节流
        st["checked_at"] = time.time() - 39600
        try:
            atomic_write(UPDATE_STATE, json.dumps(st, ensure_ascii=False))
        except Exception:
            pass
        return None
    st = {"checked_at": time.time(), "remote": remote, "local": local,
          "available": _vtuple(remote) > _vtuple(local),
          "notified_version": st.get("notified_version", "")}
    if st["available"] and st["remote"] != st.get("notified_version"):
        st["notified_version"] = st["remote"]
        try:
            subprocess.run(["osascript", "-e",
                            f'display notification "菜单栏「热点」→ 点「升级 v{st["remote"]}" 一键完成" '
                            f'with title "AI 热点 · 新版本 v{st["remote"]}"'], timeout=15)
        except Exception as e:
            log_error("update:notify", e)
    try:
        atomic_write(UPDATE_STATE, json.dumps(st, ensure_ascii=False))
    except Exception as e:
        log_error("update:save", e)
    return {"remote": st["remote"], "local": local} if st["available"] else None
ALERT_REAFTER = 86400


def _family(url: str) -> str:
    for key, fam in (("/dailies", "日报"), ("/hot-topics", "热榜"),
                     ("/weeklies", "周报"), ("/monthlies", "月报"),
                     ("-resets", "额度重置"), ("/selected", "精选镜像"),
                     ("/stories", "事件"), ("/items", "条目")):
        if key in url:
            return fam
    return "其他"


def _validate(family: str, data) -> tuple[bool, str]:
    """结构校验：返回 (ok, 原因)。None 数据在 http 层已记，这里查形状与版本。"""
    if not isinstance(data, dict):
        return False, "响应不是对象"
    ver = data.get("schemaVersion")
    if family != "其他" and ver is None:
        return False, "缺 schemaVersion"
    checks = {
        "日报": lambda: isinstance(data.get("report"), dict) and isinstance(data["report"].get("sections"), list),
        "周报": lambda: isinstance(data.get("report"), dict) and data["report"].get("week"),
        "月报": lambda: isinstance(data.get("report"), dict) and data["report"].get("month"),
        "热榜": lambda: isinstance(data.get("items"), list),
        "额度重置": lambda: "events" in data,
        "精选镜像": lambda: "items" in data or "changes" in data,
        "事件": lambda: isinstance(data.get("story"), dict),
        "条目": lambda: isinstance(data.get("items"), list),
    }
    fn = checks.get(family)
    if fn and not fn():
        return False, "结构不符合已知 schema"
    return True, ""


def sentinel_record(url: str, status: str, data) -> None:
    family = _family(url)
    if family == "其他":
        return  # 只哨 aihot 八族，GitHub 在安全板块有自己的降级提示
    try:
        health = json.loads(API_HEALTH.read_text())
    except Exception:
        health = {}
    fam = health.get(family) or {"failures": 0}

    ok, reason = (True, "") if data is not None else (False, f"HTTP {status}")
    # 日报 08:00 发布——此前查询当天必然 404，属预期节奏而非故障，不计失败
    neutral = (not ok and family == "日报" and status == "404"
               and f"/dailies/{beijing_date()}" in url)

    # 版本追踪：base_version = 部署时兼容的基线；跳到从未见过的版本 → 报警；
    # 回到基线 → 兼容性恢复，静默清除跳变标记
    if data is not None:
        vok, vreason = _validate(family, data)
        if not vok:
            ok, reason = False, vreason
        ver = data.get("schemaVersion")
        if ver is not None:
            base = fam.get("base_version")
            seen = set(fam.get("schemas_seen") or [])
            if base is None:
                fam["base_version"] = base = ver  # 首次接触即基线
            if ver != base and ver not in seen:
                ok, reason = False, f"schemaVersion {base}→{ver}"
                fam["schema_changed"] = reason
            seen.add(ver)
            fam["schemas_seen"] = sorted(seen)
            fam["schema_seen"] = ver

    if ok and not neutral:
        fam.update({"failures": 0, "last_ok": time.time(), "last_status": status})
        if fam.get("schema_changed") and fam.get("schema_seen") == fam.get("base_version"):
            fam["schema_changed"] = ""  # 回到基线 = 兼容性恢复
    elif neutral:
        fam["last_status"] = "404(今日尚未发布)"
    else:
        fam["failures"] = fam.get("failures", 0) + 1
        fam["last_fail"] = time.time()
        fam["last_status"] = status
        fam["last_reason"] = reason

    health[family] = fam
    try:
        atomic_write(API_HEALTH, json.dumps(health, ensure_ascii=False, indent=1))
    except Exception as e:
        log_error("sentinel:save", e)


def degraded_families(min_failures: int = 2) -> list[str]:
    try:
        health = json.loads(API_HEALTH.read_text())
    except Exception:
        return []
    return [fam for fam, st in health.items()
            if st.get("failures", 0) >= min_failures or st.get("schema_changed")]


def sentinel_alert_if_degraded() -> None:
    """后台构建尾部调用：对降级族发系统通知（每族 24h 最多一次）。"""
    bad = degraded_families(3)  # 通知阈值高于菜单角标
    if not bad:
        return
    health = json.loads(API_HEALTH.read_text())
    now = time.time()
    for fam in bad:
        st = health.get(fam) or {}
        if now - st.get("alerted_at", 0) < ALERT_REAFTER:
            continue
        st["alerted_at"] = now
        detail = st.get("last_reason") or f"连续失败 {st.get('failures')} 次"
        try:
            subprocess.run(["osascript", "-e",
                            f'display notification "{sb_trunc(sb_clean(detail), 60)}" '
                            f'with title "AI 热点 · {fam}接口异常" '
                            f'subtitle "菜单可能有区块缺失，其余功能不受影响"'],
                           timeout=15)
            log_error(f"sentinel:{fam}", Exception(detail))  # 报警同时进 errors.log
        except Exception as e:
            log_error(f"sentinel:notify:{fam}", e)
    try:
        atomic_write(API_HEALTH, json.dumps(health, ensure_ascii=False, indent=1))
    except Exception as e:
        log_error("sentinel:save", e)


def cached_json(url: str, cache_name: str, ttl: int, online: bool = True):
    """带磁盘缓存的 GET；网络失败时沿用旧缓存（stale 好过空）。"""
    cache = CACHE_DIR / cache_name
    blob = None
    if cache.exists():
        try:
            blob = json.loads(cache.read_text())
        except Exception:
            blob = None
    if blob and (not online or time.time() - blob.get("fetched_at", 0) < ttl):
        return blob["data"]
    if not online:
        return blob["data"] if blob else None
    data = http_get_json(url)
    if data is not None:
        try:
            atomic_write(cache, json.dumps({"fetched_at": time.time(), "data": data},
                                           ensure_ascii=False))
        except Exception as e:
            log_error(f"cache:{cache_name}", e)
        return data
    return blob["data"] if blob else None


# ── 阅读状态（菜单栏未读角标用；页面内的已读/稍后读存浏览器 localStorage）────

def read_state() -> dict:
    try:
        return json.loads((CACHE_DIR / "read-state.json").read_text())
    except Exception:
        return {}


def mark_opened(date: str) -> None:
    """通过菜单打开「今日日报」时清除未读角标。"""
    if date != beijing_date():
        return
    try:
        atomic_write(CACHE_DIR / "read-state.json", json.dumps({"opened": date}))
    except Exception as e:
        log_error("mark_opened", e)


# ── 条目取值（日报/周报/月报/热榜共用 schema）────────────────────────────────

def item_source(it: dict) -> str:
    src = it.get("source") or {}
    return src.get("name", "") if isinstance(src, dict) else ""


def item_url(it: dict) -> str:
    links = it.get("links") or {}
    if isinstance(links, dict):
        return links.get("original") or links.get("aihot") or ""
    return ""


# ── 数据源 ───────────────────────────────────────────────────────────────────

def fetch_report(date: str):
    """某天日报。今天缓存 30 分钟，往期永久（原始 JSON 落盘，搜索索引也用它）。"""
    raw_cache = CACHE_DIR / f"report-{date}.json"
    ttl = TTL["today"] if date == beijing_date() else 10**9
    data = cached_json(f"{API}/dailies/{date}", f"report-{date}.json", ttl)
    return (data or {}).get("report") or None


def fetch_period(kind: str):
    """最新周报/月报（kind: weekly|monthly）。返回 report 或 None。"""
    data = cached_json(f"{API}/{kind}s/latest", f"{kind}-latest.json", TTL["period"])
    return (data or {}).get("report") or None


def period_key(report: dict) -> str:
    return report.get("week") or report.get("month") or ""


def fetch_hot():
    return cached_json(f"{API}/hot-topics", "hot-topics.json", TTL["hot"])


def fetch_security(force: bool = False):
    """GitHub 安全项目追踪，3 天周期；失败沿用旧状态。"""
    state = None
    if SECURITY_STATE.exists():
        try:
            state = json.loads(SECURITY_STATE.read_text())
        except Exception:
            state = None
    if state and not force and time.time() - state.get("fetched_at", 0) < SECURITY_TTL:
        return state

    try:
        with open(SECURITY_CONFIG) as f:
            projects = json.load(f)["projects"]
    except Exception:
        return state

    prev = {s["repo"]: s for s in (state or {}).get("current", [])}
    if not prev:  # 首次迁移：以旧 morning-briefing 快照为基线
        try:
            with open(Path.home() / "bin" / "ai-security-snapshot.json") as f:
                prev = {s["repo"]: s for s in json.load(f)}
        except Exception:
            pass

    def fetch_one(p):
        repo = p["repo"]
        d = http_get_json(f"https://api.github.com/repos/{repo}")
        if not d or "stargazers_count" not in d:
            raise RuntimeError(repo)
        release = "N/A"
        rr = http_get_json(f"https://api.github.com/repos/{repo}/releases/latest")
        if rr:
            release = rr.get("tag_name", "N/A")
        return {"repo": repo, "stars": d["stargazers_count"], "forks": d["forks_count"],
                "issues": d["open_issues_count"], "pushed": d["pushed_at"][:10], "release": release}

    results, errors = [], []
    with ThreadPoolExecutor(max_workers=8) as ex:
        for p, fut in ((p, ex.submit(fetch_one, p)) for p in projects):
            try:
                results.append(fut.result())
            except Exception as e:
                errors.append(p["repo"])
                log_error(f"security:{p['repo']}", e)

    if not results:
        if state:
            state["stale"] = True
        return state
    # 部分失败：失败项目沿用上期数据（星标不变=增量为0），绝不从追踪中蒸发
    ok_repos = {r["repo"] for r in results}
    merged = list(results) + [prev[p["repo"]] for p in projects
                              if p["repo"] not in ok_repos and p["repo"] in prev]
    state = {"fetched_at": time.time(), "current": merged,
             "prev": list(prev.values()), "errors": errors}
    # 按日期累积星标历史（同日覆盖，保留 120 天）——趋势页 30 天图的数据源
    try:
        hist_path = CACHE_DIR / "security-history.json"
        hist = {}
        if hist_path.exists():
            hist = json.loads(hist_path.read_text())
        today = beijing_date()
        hist[today] = {r["repo"]: r["stars"] for r in merged}
        cutoff = (datetime.strptime(today, "%Y-%m-%d") - timedelta(days=120)).strftime("%Y-%m-%d")
        hist = {d: s for d, s in hist.items() if d >= cutoff}
        atomic_write(hist_path, json.dumps(hist, ensure_ascii=False))
    except Exception as e:
        log_error("security:history", e)
    try:
        atomic_write(SECURITY_STATE, json.dumps(state, ensure_ascii=False, indent=2))
    except Exception as e:
        log_error("security:save", e)
    return state


# ── 安全项目发现：从最近 14 天日报的安全相关条目自动挖 GitHub 候选 ───────────
# 原则：发现全自动，入选必须人工——页面只推荐 + 给可复制 JSON，不写观察名单。

SEC_KEYWORDS = (
    "安全", "漏洞", "攻击", "渗透", "红队", "蓝队", "防御", "越狱", "恶意",
    "security", "vulnerab", "exploit", "pentest", "red team", "redteam",
    "ctf", "cve-", "guardrail", "prompt injection", "提示注入", "jailbreak",
    "malware", "backdoor", "0day", "zero-day", "武器化",
)
GITHUB_RE = None  # 编译在下方 import re 后
DISCOVER_CACHE = CACHE_DIR / "discover-candidates.json"
DISCOVER_PAGE = ARCHIVE_DIR / "discover.html"
DISCOVER_WINDOW = 14        # 扫最近 N 天日报
DISCOVER_ENRICH_CAP = 6     # 每次构建最多富化 N 个候选（GitHub 匿名限额保护）
DISCOVER_TTL = 7 * 86400    # 候选元数据 7 天重查

# 信源二：GitHub 主题搜索（匿名搜索限额 10 次/分钟，每周 5 次远低于限额）
GH_SEARCH_TTL = 7 * 86400
GH_SEARCH_CACHE = CACHE_DIR / "discover-search.json"
GH_SEARCH_QUERIES = [       # 想调方向改这里即可
    "topic:ai-security", "topic:llm-security", "topic:red-teaming",
    "ai pentest agent", "ai red team", "offensive security agent",
    "autonomous pentest", "prompt injection scanner",
]
GH_MIN_STARS, GH_MAX_STARS = 150, 60000   # 太小=未验证，太大=早已人尽皆知
GH_ACTIVE_DAYS = 90                      # 最近 N 天内有过推送才算"活着"
GH_PATH_BLOCKLIST = {"topics", "orgs", "features", "explore", "about",
                     "settings", "site", "blog", "notifications", "sponsors",
                     "marketplace", "apps", "globals", "enterprise"}


def _extract_repos(texts):
    import re
    repos = set()
    for text in texts:
        for m in re.finditer(r"github\.com/([A-Za-z0-9][A-Za-z0-9_.-]*)/([A-Za-z0-9_.-]+)",
                             text or ""):
            owner, repo = m.group(1), m.group(2).rstrip(".")
            if owner.lower() in GH_PATH_BLOCKLIST or repo.lower() in {"security.md", "readme.md"}:
                continue
            repos.add(f"{owner}/{repo}")
    return repos


def collect_candidates():
    """扫最近 14 天日报（含快讯），安全相关条目里提取 GitHub 仓库。
    返回 (候选 {repo: [mention...]}, 待溯源文章 [ {u,d,t} ])——条目链接通常指向
    博客/新闻原文而非仓库，仓库链接往往藏在文章正文里，需要二级抓取。"""
    cands, articles = {}, []
    for i in range(DISCOVER_WINDOW):
        d = beijing_date(-i)
        try:
            r = json.loads((CACHE_DIR / f"report-{d}.json").read_text())["data"]["report"]
        except Exception:
            continue
        entries = [it for sec in (r.get("sections") or []) for it in (sec.get("items") or [])]
        entries += r.get("flashes") or []
        entries += r.get("highlights") or []
        for it in entries:
            text = " ".join([it.get("title") or "", it.get("summary") or ""]).lower()
            if not any(k in text for k in SEC_KEYWORDS):
                continue
            url = item_url(it)
            mention = {"d": d, "t": (it.get("title") or "")[:70], "u": url}
            direct = _extract_repos([url, it.get("summary") or "", it.get("title") or ""])
            for repo in direct:
                cands.setdefault(repo, []).append(mention)
            if not direct and url.startswith("http") and "x.com" not in url and "twitter.com" not in url:
                articles.append(mention)  # 正文里可能藏着仓库链接，交给二级抓取
    return cands, articles


def _fetch_article_repos(articles: list, state: dict, cap: int = 8):
    """顺着原文抓正文提 GitHub 仓库（每期最多 cap 篇，抓过的 URL 永久记住不重抓）。"""
    fetched = state.setdefault("_articles", {})
    todo = [a for a in articles if a["u"] not in fetched][:cap]
    if not todo:
        return {}
    found = {}

    def grab(a):
        try:
            return a, (_curl_text(a["u"], max_time=12) or "")
        except Exception:
            return a, ""

    with ThreadPoolExecutor(max_workers=4) as ex:
        for a, body in ex.map(grab, todo):
            fetched[a["u"]] = True
            if body:
                for repo in _extract_repos([body]):
                    found.setdefault(repo, []).append(a)
    if len(fetched) > 200:  # 防无限增长：只留最近 200 条 URL 记录
        state["_articles"] = dict(list(fetched.items())[-200:])
    return found


def github_search_candidates():
    """信源二：GitHub 主题搜索，周更。返回 {repo: {stars,pushed,description}}，origin=gh。"""
    try:
        blob = json.loads(GH_SEARCH_CACHE.read_text())
        if time.time() - blob.get("fetched_at", 0) < GH_SEARCH_TTL:
            return blob["results"]
    except Exception:
        pass
    results = {}
    for q in GH_SEARCH_QUERIES:
        d = http_get_json("https://api.github.com/search/repositories"
                          f"?q={q.replace(' ', '+')}&sort=stars&order=desc&per_page=10")
        for it in (d or {}).get("items") or []:
            stars = it.get("stargazers_count") or 0
            pushed = (it.get("pushed_at") or "")[:10]
            try:
                active = (beijing_now().replace(tzinfo=None)
                          - datetime.strptime(pushed, "%Y-%m-%d")).days <= GH_ACTIVE_DAYS
            except ValueError:
                active = False
            if not (GH_MIN_STARS <= stars <= GH_MAX_STARS and active):
                continue
            repo = it.get("full_name") or ""
            if repo:
                results[repo] = {"stars": stars, "pushed": pushed,
                                 "description": it.get("description") or "", "origin": "gh"}
    try:
        atomic_write(GH_SEARCH_CACHE, json.dumps({"fetched_at": time.time(),
                                                  "results": results}, ensure_ascii=False))
    except Exception as e:
        log_error("discover:search-save", e)
    return results


def enrich_candidates(cands: dict, articles: list):
    """双信源合流（新闻溯源 + GitHub 探索）+ 补元数据；每期限额保护匿名 API。"""
    state = {}
    try:
        state = json.loads(DISCOVER_CACHE.read_text())
    except Exception:
        state = {}

    found = _fetch_article_repos(articles, state)
    for repo, ms in found.items():
        if repo in cands:
            cands[repo] = ms + cands[repo]
        else:
            cands[repo] = ms

    watchlist = set()
    try:
        with open(SECURITY_CONFIG) as f:
            watchlist = {p["repo"].lower() for p in json.load(f)["projects"]}
    except Exception:
        pass

    fetched = 0
    # GitHub 探索结果自带元数据：直接入池，不占富化限额
    gh = github_search_candidates()
    for repo, info in gh.items():
        if repo.lower() in watchlist:
            continue
        existing = state.get(repo)
        if existing and "stars" in existing:
            existing.update({k: info[k] for k in ("stars", "pushed", "description")})
            existing["origin"] = "news+gh" if existing.get("origin") != "gh" else "gh"
        else:
            state[repo] = {"checked_at": time.time(), **info,
                           "mentions": (cands.get(repo) or [])[:5]}
    for repo, mentions in cands.items():
        if repo.lower() in watchlist:
            continue
        info = state.get(repo)
        if info is None or info.get("dead") or time.time() - info.get("checked_at", 0) > DISCOVER_TTL:
            if fetched >= DISCOVER_ENRICH_CAP:
                continue
            fetched += 1
            d = http_get_json(f"https://api.github.com/repos/{repo}")
            if d is None or "stargazers_count" not in d:
                state[repo] = {"dead": True, "checked_at": time.time()}
                continue
            info = {"checked_at": time.time(), "stars": d["stargazers_count"],
                    "pushed": (d.get("pushed_at") or "")[:10],
                    "description": d.get("description") or "",
                    "mentions": mentions[:5], "origin": "news"}
            state[repo] = info
        elif "origin" not in info:
            info["origin"] = "news"
        info["mentions"] = mentions[:5]  # info 此时必为 state 中的实际条目
    for info in state.values():  # 历史条目补 origin（字段晚于首版引入）
        if "stars" in info and not info.get("origin"):
            info["origin"] = "news"
    try:
        atomic_write(DISCOVER_CACHE, json.dumps(state, ensure_ascii=False, indent=1))
    except Exception as e:
        log_error("discover:save", e)
    return state


def build_discover_page():
    """生成 discover.html；无候选时不生成（页面与菜单入口一起消失）。"""
    cands, articles = collect_candidates()
    state = enrich_candidates(cands, articles)
    ranked = []
    AI_TERMS = ("ai", "llm", "agent", "gpt", "claude", "gemini", "prompt", "model",
                "anthropic", "openai", "大模型", "智能体")
    for repo, info in state.items():
        if info.get("dead") or "stars" not in info:
            continue
        # 新闻溯源的候选要求仓库本身与 AI 相关：只看 repo 路径 + GitHub 描述。
        # 不看提及文章标题——AIHOT 的标题天然都带 AI，看了等于没滤。
        # （GitHub 探索信源的查询词已限定 AI 方向，免滤）
        if info.get("origin") == "news":
            text = (repo + " " + (info.get("description") or "")).lower()
            if not any(t in text for t in AI_TERMS):
                continue
        try:
            fresh = (beijing_now().replace(tzinfo=None)
                     - datetime.strptime(info["pushed"], "%Y-%m-%d")).days <= 30
        except ValueError:
            fresh = False
        score = info["stars"] + 40 * len(info.get("mentions") or []) + (30 if fresh else 0)
        ranked.append((score, repo, info))
    ranked.sort(reverse=True)
    ranked = ranked[:12]
    if not ranked:
        try:
            DISCOVER_PAGE.unlink()
        except Exception:
            pass
        return 0

    e = html.escape
    parts = [
        '<nav class="top"><a href="index.html">归档</a><span class="grow"></span></nav>',
        '<header class="hero"><p class="kicker">DISCOVERY</p>'
        '<h1>安全项目发现</h1></header>',
        '<div class="lead"><p>两条雷达合流：<b>📣 新闻溯源</b>——打捞最近 14 天 AIHOT 日报中的安全条目、'
        '顺原文提取 GitHub 仓库（代表"正在被讨论"）；<b>GitHub 探索</b>——每周主题搜索 '
        'ai-security / llm-security / red-teaming 等方向的活跃上升仓库（代表"正在崛起"）。'
        '按热度 × 提及 × 活跃度排序。<b>发现是自动的，入选是人工的</b>——看好哪个，展开它的 '
        'JSON 追加到 <code>~/bin/ai-security-projects.json</code> 的 <code>projects</code> 数组，'
        '下个周期（或点菜单「刷新安全数据」）即纳入追踪。</p></div>',
    ]
    ORIGIN_BADGE = {"news": "新闻溯源", "gh": "GitHub 探索", "news+gh": "双信源"}
    for rank, (score, repo, info) in enumerate(ranked, 1):
        chips = [f'<span class="chip">★ {info["stars"]}</span>']
        if info.get("pushed"):
            chips.append(f'<span class="chip">推送 {info["pushed"]}</span>')
        if info.get("origin"):
            chips.append(f'<span class="chip">{ORIGIN_BADGE.get(info["origin"], "")}</span>')
        n_mention = len(info.get("mentions") or [])
        if n_mention:
            chips.append(f'<span class="chip">提及 {n_mention} 次</span>')
        mentions = "".join(
            f'<li><a class="d" href="{e(m.get("u") or "#")}">{m.get("d", "")[5:]}</a>'
            f'<span class="h">{e(m.get("t") or "")}</span></li>'
            for m in (info.get("mentions") or []))
        snippet = (f'{{"name": "{repo.split("/")[1]}", "repo": "{repo}", '
                   f'"url": "https://github.com/{repo}", "description": ""}}')
        parts.append(
            f'<div class="item"><span class="num">{rank}</span><div class="body">'
            f'<a class="t" href="https://github.com/{e(repo)}">{e(repo)}</a>'
            f'<div class="meta">{"".join(chips)}</div>'
            + (f'<p>{e(info.get("description") or "")}</p>' if info.get("description") else "")
            + (f'<ul class="days">{mentions}</ul>' if mentions else "")
            + f'<details style="margin-top:.5rem;font-size:.8rem;color:var(--muted)">'
              f'<summary>复制为观察名单条目</summary><pre style="user-select:all">{e(snippet)}</pre></details>'
            + "</div></div>")
    parts.append("<footer>候选每期最多富化 6 个新仓库、元数据 7 天重查，GitHub 匿名限额内无忧 · "
                 "由后台构建自动更新</footer>")
    write_if_changed(DISCOVER_PAGE, _page("安全项目发现", "".join(parts)))
    return len(ranked)


# ── 博主动态：RSS 文章 + GitHub 新仓库（配置驱动，零 token）────────────────

def _curl_text(url: str, max_time: int = 20) -> str | None:
    """抓原始文本（RSS/sitemap/文章正文）；失败返回 None。"""
    r = subprocess.run(
        ["curl", "-sfL", "--compressed", "-H", f"User-Agent: {UA}",
         "--connect-timeout", "8", "--max-time", str(max_time), url],
        capture_output=True, text=True, timeout=max_time + 10)
    return r.stdout if r.returncode == 0 else None


def _parse_feed(xml_text: str, limit: int = 10) -> list:
    """极简 RSS2.0/Atom 解析，返回 [{t,u,d}]。"""
    import xml.etree.ElementTree as ET
    from email.utils import parsedate_to_datetime
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return []
    items: list = []

    def _date(s: str) -> str:
        s = (s or "").strip()
        try:
            return parsedate_to_datetime(s).strftime("%m/%d")
        except Exception:
            pass
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00")).strftime("%m/%d")
        except Exception:
            return s[:10] if len(s) >= 10 else ""

    for it in root.iter():
        tag = it.tag.rsplit("}", 1)[-1]
        if tag != "item" and tag != "entry":
            continue
        title = link = date = ""
        for ch in it:
            ctag = ch.tag.rsplit("}", 1)[-1]
            if ctag == "title":
                title = (ch.text or "").strip()
            elif ctag == "link":
                link = (ch.get("href") or ch.text or "").strip()
            elif ctag in ("pubDate", "published", "updated", "date"):
                date = date or _date(ch.text)
        if title:
            items.append({"t": title, "u": link, "d": date})
        if len(items) >= limit:
            break
    return items


def _parse_sitemap(xml_text: str, filter_sub: str = "", limit: int = 6) -> list:
    """sitemap.xml → 按最近更新排序的页面条目 [{t,u,d}]。"""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(xml_text)
    except Exception:
        return []
    out = []
    for el in root.iter():
        if el.tag.rsplit("}", 1)[-1] != "url":
            continue
        loc = last = ""
        for ch in el:
            ctag = ch.tag.rsplit("}", 1)[-1]
            if ctag == "loc":
                loc = (ch.text or "").strip()
            elif ctag == "lastmod":
                last = (ch.text or "").strip()[:10]
        if loc and (not filter_sub or filter_sub in loc):
            seg = [s for s in loc.rstrip("/").split("/") if s]
            title = (seg[-1] if seg else loc).replace("-", " ").strip()
            out.append({"t": title, "u": loc, "d": last})
    out.sort(key=lambda x: x.get("d", ""), reverse=True)
    return out[:limit]


def cached_sitemap(url: str, cache_name: str, ttl: int, filter_sub: str = "",
                   limit: int = 6, online: bool = True):
    """sitemap 增量追踪：对比已知 URL 集合，只报新增页面（构建型站点
    的 lastmod 全是构建日期，按时间排序是假信号）。首跑播种基线。"""
    cache = CACHE_DIR / cache_name
    blob = {}
    try:
        blob = json.loads(cache.read_text()) or {}
    except Exception:
        blob = {}
    if blob and (not online or time.time() - blob.get("fetched_at", 0) < ttl):
        return blob.get("items") or []
    if not online:
        return blob.get("items") or []
    current = _parse_sitemap(_curl_text(url, max_time=25) or "",
                             filter_sub, limit=500)
    known = set(blob.get("known") or [])
    if not current:
        return blob.get("items") or []
    if not known:  # 首跑播种：展示最近的几页作初始内容，全部记为已知
        items = current[:limit]
    else:
        items = [it for it in current if it["u"] not in known]
    known.update(it["u"] for it in current)
    try:
        atomic_write(cache, json.dumps(
            {"fetched_at": time.time(), "items": items, "known": sorted(known)},
            ensure_ascii=False))
    except Exception as e:
        log_error(f"sitemap:{cache_name}", e)
    return items


def cached_feed(url: str, cache_name: str, ttl: int, limit: int = 10, online: bool = True):
    cache = CACHE_DIR / cache_name
    blob = None
    try:
        blob = json.loads(cache.read_text())
    except Exception:
        blob = None
    if blob and (not online or time.time() - blob.get("fetched_at", 0) < ttl):
        return blob.get("items") or []
    if not online:
        return blob.get("items") or []
    items = _parse_feed(_curl_text(url) or "", limit)
    if items:
        try:
            atomic_write(cache, json.dumps({"fetched_at": time.time(), "items": items},
                                           ensure_ascii=False))
        except Exception as e:
            log_error(f"feed:{cache_name}", e)
        return items
    return blob.get("items") or []


def fetch_bloggers(online: bool = True) -> list:
    try:
        with open(BLOGGERS_CONFIG) as f:
            bloggers = json.load(f)["bloggers"]
    except Exception as e:
        log_error("bloggers:config", e)
        return []
    out = []
    for b in bloggers:
        gh_user = b.get("github", "")
        entry = {"name": b["name"], "site": b.get("site", ""), "note": b.get("note", ""),
                 "posts": [], "repos": []}
        if b.get("rss"):
            slug = gh_user or b["name"]
            entry["posts"] = cached_feed(b["rss"], f"blogger-{slug}.json",
                                         BLOGGERS_TTL, limit=6, online=online)
        if b.get("sitemap"):
            slug2 = gh_user or b["name"]
            entry["posts"] = entry["posts"] or cached_sitemap(
                b["sitemap"], f"blogger-sm-{slug2}.json", BLOGGERS_TTL,
                filter_sub=b.get("path_filter", ""), limit=6, online=online)
        if b.get("json"):
            slug2 = slug or b["name"]
            catalog = cached_json(b["json"], f"blogger-json-{slug2}.json",
                                  BLOGGERS_TTL, online=online) or []
            if not isinstance(catalog, list):
                catalog = catalog.get("articles") or []
            mapped = []
            for it in catalog:
                title = it.get("文章标题") or it.get("title") or ""
                link = it.get("文章链接") or it.get("url") or ""
                date = (it.get("发布时间") or it.get("date") or "")[:10]
                if title and link:
                    mapped.append({"t": title, "u": link, "d": date})
            mapped.sort(key=lambda x: x["d"], reverse=True)
            entry["posts"] = entry["posts"] or mapped[:6]
        if gh_user:
            repos = cached_json(f"https://api.github.com/users/{gh_user}/repos"
                                f"?sort=pushed&per_page=15",
                                f"blogger-gh-{gh_user}.json", BLOGGERS_TTL,
                                online=online) or []
            for r in repos:
                pushed = (r.get("pushed_at") or "")[:10]
                try:
                    if (beijing_now().replace(tzinfo=None)
                            - datetime.strptime(pushed, "%Y-%m-%d")).days <= 30:
                        entry["repos"].append({"n": r.get("name", ""),
                                               "s": r.get("stargazers_count", 0),
                                               "d": pushed,
                                               "desc": (r.get("description") or "")[:60],
                                               "u": r.get("html_url") or ""})
                except ValueError:
                    pass
        out.append(entry)
    return out


def render_bloggers_html(bloggers: list) -> str:
    e = html.escape
    body = ['<nav class="top"><a href="index.html">归档</a><span class="grow"></span></nav>',
            '<header class="hero"><p class="kicker">BLOGGERS</p>'
            '<h1>👤 博主动态</h1></header>',
            '<div class="lead"><p>关注的 AI 设计类博主：最新文章（RSS）与 GitHub 新动态。'
            '清单在 <code>~/bin/bloggers.json</code>，可自行增删。</p></div>']
    for b in bloggers:
        if not (b.get("posts") or b.get("repos")):
            continue
        body.append(f'<h2 class="sec">{e(b["name"])}<span class="n">'
                    f'{len(b.get("posts") or [])}+{len(b.get("repos") or [])}</span></h2>')
        if b.get("note"):
            body.append(f'<p style="margin:.2rem 0 .4rem;font-size:.82rem;color:var(--muted)">{e(b["note"])}</p>')
        for it in b.get("posts") or []:
            url, title = it.get("u") or "", e(it.get("t") or "")
            tt = f'<a class="t" href="{e(url)}">{title}</a>' if url else f'<span class="t">{title}</span>'
            d = f'<span class="chip">{e(it.get("d") or "")}</span>' if it.get("d") else ""
            body.append(f'<div class="item"><span class="num">·</span><div class="body">{tt}'
                        + (f'<div class="meta">{d}</div>' if d else "") + "</div></div>")
        for r in b.get("repos") or []:
            body.append(f'<div class="item"><span class="num">⌥</span><div class="body">'
                        f'<a class="t" href="{e(r.get("u") or "#")}">{e(r.get("n") or "")}</a>'
                        f'<div class="meta"><span class="chip">★ {r.get("s", 0)}</span>'
                        f'<span class="chip">推送 {e(r.get("d") or "")}</span></div>'
                        + (f"<p>{e(r.get('desc') or '')}</p>" if r.get("desc") else "")
                        + "</div></div>")
    body.append("<footer>每 6 小时更新 · RSS + GitHub 公开接口</footer>")
    write_if_changed(ARCHIVE_DIR / "bloggers.html", _page("博主动态", "".join(body)))
    return True


def bloggers_menu_lines(bloggers: list) -> list:
    rows: list = []
    for b in bloggers:
        for it in (b.get("posts") or [])[:3]:
            title = sb_trunc(sb_clean(f"{b['name']} · {it.get('t', '')}"), 56)
            url = it.get("u") or ""
            if url:
                rows.append(f"--{title} | href={url}")
        for r in (b.get("repos") or [])[:2]:
            title = sb_trunc(sb_clean(f"{b['name']} 新仓库 {r.get('n', '')} ★{r.get('s', 0)}"), 56)
            url = r.get("u") or ""
            if url:
                rows.append(f"--{title} | href={url}")
    if not rows:
        return []
    lines = [f"博主动态 · {len(rows)} | size=13"]
    lines.extend(rows[:10])
    page = ARCHIVE_DIR / "bloggers.html"
    if page.exists():
        lines.append(f"--打开博主动态 | bash=/usr/bin/open param1={page} terminal=false")
    return lines


# ── 菜单快路径：只读缓存渲染，零写盘，至多一次短超时网络 ────────────────────
# 原则：点击菜单的延迟预算 < 400ms。页面构建是慢路径，交给后台 --build。

def _cache_blob(name: str):
    try:
        return json.loads((CACHE_DIR / name).read_text())
    except Exception:
        return None


def read_cache(name: str):
    blob = _cache_blob(name)
    return blob["data"] if blob else None


def quick_fetch_json(url: str, timeout: int = 4):
    """菜单路径专用的短超时抓取。成功必须记入哨兵——否则快速路径焐热缓存后，
    构建路径不再真拉，一次网络故障留下的失败计数将永远无法清零。"""
    try:
        r = subprocess.run(
            ["curl", "-sf", "--compressed", "-H", f"User-Agent: {UA}",
             "--connect-timeout", "3", "--max-time", str(timeout), url],
            capture_output=True, text=True, timeout=timeout + 2)
        if r.returncode == 0 and r.stdout.strip():
            data = json.loads(r.stdout)
            sentinel_record(url, "200", data)
            return data
    except Exception:
        pass
    return None


def fast_latest_report():
    """菜单用：缓存优先（今天过期也先用旧值，后台构建负责换新）；完全没有才快速联网一次。"""
    for off in (0, -1):
        d = beijing_date(off)
        blob = _cache_blob(f"report-{d}.json")
        if blob:
            return (blob.get("data") or {}).get("report") or None, d
    for off in (0, -1):
        d = beijing_date(off)
        data = quick_fetch_json(f"{API}/dailies/{d}")
        if data and data.get("report"):
            try:
                atomic_write(CACHE_DIR / f"report-{d}.json",
                             json.dumps({"fetched_at": time.time(), "data": data}, ensure_ascii=False))
            except Exception as e:
                log_error(f"fast:report-{d}", e)
            return data["report"], d
    return None, beijing_date()


def fast_hot():
    """菜单用：热榜是唯一值得同步等的新鲜数据；过期就快速抓一次，失败用旧值。"""
    blob = _cache_blob("hot-topics.json")
    if blob and time.time() - blob.get("fetched_at", 0) < TTL["hot"]:
        return blob["data"]
    data = quick_fetch_json(f"{API}/hot-topics")
    if data is not None:
        try:
            atomic_write(CACHE_DIR / "hot-topics.json",
                         json.dumps({"fetched_at": time.time(), "data": data}, ensure_ascii=False))
        except Exception as e:
            log_error("fast:hot", e)
        return data
    return blob["data"] if blob else None


# ── 后台构建：互斥锁 + 全并行抓取 + 变更跳写 ────────────────────────────────

def spawn_build() -> None:
    """派生后台构建（立即返回）。flock 保证同时只有一个真正干活。"""
    try:
        subprocess.Popen([sys.executable, os.path.realpath(__file__), "--build"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         start_new_session=True)
    except Exception as e:
        log_error("spawn_build", e)


def build_all() -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    lock = open(CACHE_DIR / "build.lock", "w")
    try:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        return  # 已有构建在跑，直接退出
    try:
        with ThreadPoolExecutor(max_workers=8) as ex:
            f_day = ex.submit(fetch_report, beijing_date())
            f_yday = ex.submit(fetch_report, beijing_date(-1))
            f_hot = ex.submit(fetch_hot)
            f_wk = ex.submit(fetch_period, "weekly")
            f_mo = ex.submit(fetch_period, "monthly")
            f_sec = ex.submit(fetch_security)
            f_res = [ex.submit(cached_json, f"{API}/{s}-resets/recent",
                               f"resets-{s}.json", TTL["resets"]) for s, _ in RESET_PRODUCTS]
        report, date = f_day.result(), beijing_date()
        if not report:
            report, date = f_yday.result(), beijing_date(-1)
        if report:
            write_daily_page(report, date)   # 内部 fetch_security/fetch_period 均命中刚热的缓存
        write_period_page("weekly")
        write_period_page("monthly")
        try:
            sync_selected()                  # 精选镜像（snapshot 分页续传/changes 日增量）
        except Exception as e2:
            log_error("selected", e2)
        try:
            build_story_pages()              # 热榜 Top10 事件时间线（依赖 f_hot 已热）
        except Exception as e2:
            log_error("stories", e2)
        try:
            build_categories_page()
        except Exception as e2:
            log_error("categories", e2)
        try:
            build_trends_page(read_selected() or [])
        except Exception as e2:
            log_error("trends", e2)
        try:
            build_discover_page()            # 先发现后索引，归档页才能带上入口
        except Exception as e2:
            log_error("discover", e2)
        try:
            _b = fetch_bloggers()
            if _b:
                render_bloggers_html(_b)
        except Exception as e2:
            import traceback as _tb
            log_error("bloggers", _tb.format_exc())
        # 内容有变化 → 让 SwiftBar 立刻重渲染菜单（否则要等下个整点周期）。
        # 仅在 SwiftBar 运行时触发；变更跳写保证不会形成刷新循环。
        if CHANGED and subprocess.run(["pgrep", "-x", "SwiftBar"],
                                      capture_output=True).returncode == 0:
            subprocess.Popen(["open", "swiftbar://refreshplugin?name=ai-daily"],
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             start_new_session=True)
        try:
            housekeep()
        except Exception as e2:
            log_error("housekeep", e2)
        try:
            sentinel_alert_if_degraded()
        except Exception as e2:
            log_error("sentinel:alert", e2)
        write_index()
    except Exception as e:
        log_error("build", e)
    finally:
        try:
            fcntl.flock(lock, fcntl.LOCK_UN)
        except Exception:
            pass


# ── 精选全集镜像（/selected snapshot+changes，覆盖 2017 至今全部精选条目）─────

SELECTED_STATE = CACHE_DIR / "selected-state.json"
SNAPSHOT_PAGE_CAP = 10          # 每次构建最多拉 10 页（1000/页），跨构建续传
SELECTED_SYNC_TTL = 86400       # changes 增量每天一次
SELECTED_STALE_RESET = 7 * 86400  # changes 连续失败 7 天 → 重做 snapshot

CATEGORY_SLUGS = [("ai-models", "模型发布/更新"), ("ai-products", "产品发布/更新"),
                  ("industry", "行业动态"), ("paper", "论文研究"), ("tip", "技巧与观点")]
CATEGORIES_TTL = 43200          # 分类页数据 12 小时
STORY_TTL = 86400               # 事件页每天随热榜刷新


def sync_selected():
    """镜像同步状态机：首启 snapshot 分页（跨构建续传）→ 完成 后转 changes 日增量。
    返回镜像条目列表（可能为 None/部分）。minimal 字段恰好匹配分片"老条目仅标题"设计。"""
    st = {}
    try:
        st = json.loads(SELECTED_STATE.read_text())
    except Exception:
        pass
    if st.get("changes_failed_at") and time.time() - st["changes_failed_at"] > SELECTED_STALE_RESET:
        st = {}  # changes 连续失败超 7 天，重做 snapshot
    by_id = {x["id"]: x for x in st.get("items") or []}

    try:
        if st.get("nextPage"):
            page, pulled = st["nextPage"], 0
            while pulled < SNAPSHOT_PAGE_CAP:
                d = http_get_json(f"{API}/selected/snapshot?limit=1000&fields=minimal&page={page}")
                if not d:
                    break
                for it in d.get("items") or []:
                    by_id[it["id"]] = it
                pulled += 1
                if not d.get("hasMore") or not d.get("nextPage"):
                    st["cursor"], st["nextPage"] = d.get("cursor"), None
                    st["synced_at"] = time.time()
                    break
                page = d["nextPage"]
            else:
                st["nextPage"] = page  # 未拉完，下个构建继续
        elif st.get("cursor") is None:
            d = http_get_json(f"{API}/selected/snapshot?limit=1000&fields=minimal")
            if d:
                for it in d.get("items") or []:
                    by_id[it["id"]] = it
                if d.get("hasMore") and d.get("nextPage"):
                    st["nextPage"] = d["nextPage"]
                else:
                    st["cursor"], st["synced_at"] = d.get("cursor"), time.time()
        elif time.time() - st.get("synced_at", 0) > SELECTED_SYNC_TTL:
            d = http_get_json(f"{API}/selected/changes?cursor={st['cursor']}&limit=100")
            if d:
                for ch in d.get("changes") or []:
                    item = ch.get("item") or {}
                    op = (ch.get("op") or ch.get("type") or "").lower()
                    cid = ch.get("id") or item.get("id")
                    if ch.get("deleted") or op in ("delete", "removed"):
                        by_id.pop(cid, None)
                    elif item.get("id"):
                        by_id[item["id"]] = {**by_id.get(item["id"], {}), **item}
                st["cursor"] = d.get("cursor") or st["cursor"]
                st["synced_at"] = time.time()
                st["changes_failed_at"] = 0
            else:
                st["changes_failed_at"] = time.time()
    except Exception as e:
        log_error("selected:sync", e)

    st["items"] = list(by_id.values())
    try:
        atomic_write(SELECTED_STATE, json.dumps(st, ensure_ascii=False))
    except Exception as e:
        log_error("selected:save", e)
    return st.get("items") or None


def read_selected():
    try:
        return json.loads(SELECTED_STATE.read_text()).get("items") or None
    except Exception:
        return None


# ── 事件时间线（热榜 Top10 的 story 本地化）───────────────────────────────────

def _story_fname(sid: str) -> str:
    return f"story-{sid[:8]}"


def build_story_pages() -> int:
    """为当前热榜 Top10 拉取 story 并渲染本地事件页；返回生成数。"""
    hot = read_cache("hot-topics.json") or {}
    n = 0
    for it in hot.get("items") or []:
        sid = it.get("storyPublicId") or ""
        if not sid:
            continue
        data = cached_json(f"{API}/stories/{sid}", f"{_story_fname(sid)}.json", STORY_TTL)
        story = (data or {}).get("story")
        if not story:
            continue
        write_if_changed(ARCHIVE_DIR / f"{_story_fname(sid)}.html", render_story(story))
        n += 1
    return n


def render_story(story: dict) -> str:
    e = html.escape
    reports = story.get("reports") or []
    body = ['<nav class="top"><a href="index.html">归档</a><span class="grow"></span></nav>',
            '<header class="hero"><p class="kicker">STORY · 事件时间线</p>'
            f'<h1>{e(story.get("title") or "")}</h1></header>']
    if story.get("digest"):
        body.append(f'<div class="lead"><p>{e(story["digest"]).replace(chr(10), "<br>")}</p></div>')
    chips = []
    if story.get("sourceCount"):
        chips.append(f'<span class="chip">📣 {story["sourceCount"]} 源</span>')
    if story.get("reportCount"):
        chips.append(f'<span class="chip">{story["reportCount"]} 篇报道</span>')
    if story.get("firstReportAt"):
        chips.append(f'<span class="chip">{story["firstReportAt"][:10]} → '
                     f'{(story.get("latestAt") or "")[:10]}</span>')
    if chips:
        body.append(f'<div class="meta" style="margin:1rem 0">{"".join(chips)}</div>')
    body.append(f'<h2 class="sec">报道时间线<span class="n">{len(reports)}</span></h2>')
    for rp in reports:
        url, title = item_url(rp), e(rp.get("title") or "")
        t = (f'<a class="t" href="{e(url)}">{title}</a>' if url
             else f'<span class="t">{title}</span>')
        chips = []
        if rp.get("publishedAt"):
            chips.append(f'<span class="chip">{rp["publishedAt"][:16].replace("T", " ")}</span>')
        if item_source(rp):
            chips.append(f'<span class="chip">{e(item_source(rp))}</span>')
        summary = e((rp.get("summary") or "").strip())
        body.append(
            f'<div class="item" data-id="{e(rp.get("id", ""))}"><span class="num">·</span>'
            f'<div class="body">{t}'
            + (f'<div class="meta">{"".join(chips)}</div>' if chips else "")
            + (f"<p>{summary}</p>" if summary else "")
            + "</div></div>")
    web = ((story.get("links") or {}).get("aihot")) or "https://aihot.news"
    body.append(f'<footer>数据来自 <a href="{e(web)}">aihot.news</a> 事件页 · 每天随热榜刷新</footer>')
    return _page(f"事件 · {(story.get('title') or '')[:30]}", "".join(body))


# ── 分类时间线页（/items 7 天窗口）───────────────────────────────────────────

def build_categories_page() -> bool:
    sections = []
    for slug, label in CATEGORY_SLUGS:
        data = cached_json(f"{API}/items?category={slug}&window=7d&mode=selected&limit=100",
                           f"cat-{slug}.json", CATEGORIES_TTL)
        items = [it for it in ((data or {}).get("items") or [])
                 if not (it.get("title") or "").startswith("http")]
        sections.append((label, items))
    if not any(items for _, items in sections):
        try:
            (ARCHIVE_DIR / "categories.html").unlink()
        except Exception:
            pass
        return False
    e = html.escape
    parts = ['<nav class="top"><a href="index.html">归档</a><span class="grow"></span></nav>',
             '<header class="hero"><p class="kicker">CATEGORIES</p>'
             '<h1>分类时间线 <span class="date">最近 7 天全列表</span></h1></header>',
             '<div class="lead"><p>不进日报的精选条目也在这里——按分类看最近 7 天的全部精选，'
             '与日报互补（日报是编辑精选，本页是全量时间线）。每 12 小时更新。</p></div>']
    for label, items in sections:
        if not items:
            continue
        parts.append(f'<h2 class="sec">{label}<span class="n">{len(items)}</span></h2>')
        for it in items:
            url, title = item_url(it), e(it.get("title") or "")
            t = (f'<a class="t" href="{e(url)}">{title}</a>' if url
                 else f'<span class="t">{title}</span>')
            chips = []
            if it.get("publishedAt"):
                chips.append(f'<span class="chip">{it["publishedAt"][:10]}</span>')
            if item_source(it):
                chips.append(f'<span class="chip">{e(item_source(it))}</span>')
            summary = e((it.get("summary") or "").strip())
            parts.append(
                f'<div class="item" data-id="{e(it.get("id", ""))}"><span class="num">·</span>'
                f'<div class="body">{t}'
                + (f'<div class="meta">{"".join(chips)}</div>' if chips else "")
                + (f"<p>{summary}</p>" if summary else "")
                + "</div></div>")
    write_if_changed(ARCHIVE_DIR / "categories.html", _page("分类时间线", "".join(parts)))
    return True


# ── 本地趋势分析（镜像的免费衍生品）─────────────────────────────────────────

COMPANY_ALIASES = [
    ("OpenAI", ("openai", "chatgpt", "codex", "gpt-")), ("Anthropic", ("anthropic", "claude")),
    ("Google", ("google", "gemini", "deepmind")), ("Meta", (" meta", "llama", "facebook")),
    ("xAI", ("xai", "grok")), ("DeepSeek", ("deepseek",)), ("Mistral", ("mistral",)),
    ("腾讯", ("腾讯", "混元")), ("阿里·通义", ("阿里", "qwen", "通义")),
    ("字节·豆包", ("字节", "豆包", "doubao")), ("月之暗面·Kimi", ("kimi", "月之暗面")),
    ("智谱·GLM", ("智谱", "glm-")), ("MiniMax", ("minimax",)),
    ("微软", ("微软", "microsoft", "copilot")), ("英伟达", ("nvidia", "英伟达")),
]


def build_trends_page(items) -> bool:
    if not items or len(items) < 100:
        return False
    today0 = datetime.strptime(beijing_date(), "%Y-%m-%d")

    def days_ago(s):
        try:
            return (today0 - datetime.strptime((s or "")[:10], "%Y-%m-%d")).days
        except ValueError:
            return 9999

    recent = [i for i in items if 0 <= days_ago(i.get("publishedAt")) <= 30]
    # 公司热度（标题提及，30 天）
    company_rows = []
    for name, keys in COMPANY_ALIASES:
        n = sum(1 for i in recent if any(k in (i.get("title") or "").lower() for k in keys))
        if n:
            company_rows.append((name, n))
    company_rows.sort(key=lambda x: -x[1])
    cmax = max((n for _, n in company_rows), default=1)
    # 分类分布（30 天）
    cat_cn = dict((slug, label) for slug, label in CATEGORY_SLUGS)
    cat_rows = {}
    for i in recent:
        c = cat_cn.get(i.get("category")) or i.get("category") or "其他"
        cat_rows[c] = cat_rows.get(c, 0) + 1
    cat_rows = sorted(cat_rows.items(), key=lambda x: -x[1])
    # 周趋势（12 周）
    weeks = {}
    for i in items:
        d = days_ago(i.get("publishedAt"))
        if 0 <= d < 84:
            weeks[(d // 7)] = weeks.get(d // 7, 0) + 1
    wk_rows = [(f"{7 * w} 天内", n) for w, n in sorted(weeks.items())]
    wmax = max((n for _, n in wk_rows), default=1)
    # 安全项目排行：本期（3 天）星标增量 + 总星标
    sec_rank_html = ""
    try:
        st = json.loads(SECURITY_STATE.read_text())
        projects = {}
        try:
            with open(SECURITY_CONFIG) as f:
                projects = {p["repo"]: p for p in json.load(f)["projects"]}
        except Exception:
            pass
        prev_s = {s["repo"]: s["stars"] for s in st.get("prev", [])}
        CAT_CN = {"agent": "自主渗透", "tool": "工具扫描", "defense": "防护",
                  "skill": "Skill", "other": "其他"}
        rank = []
        for c in st.get("current") or []:
            diff = c["stars"] - prev_s.get(c["repo"], c["stars"])
            days = (beijing_now().replace(tzinfo=None)
                    - datetime.strptime(c["pushed"], "%Y-%m-%d")).days
            dot = "●" if days <= 3 else ("◐" if days <= 14 else "○")
            cat = CAT_CN.get(projects.get(c["repo"], {}).get("category"), "其他")
            rank.append((diff, c["stars"], dot, c["repo"], c["pushed"], cat))
        rank.sort(key=lambda x: (-x[0], -x[1]))
        if rank:
            e = html.escape
            rows = "".join(
                f'<li><a class="r-t" href="https://github.com/{e(repo)}">{dot} '
                f'{e(projects.get(repo, {}).get("name") or repo.split("/")[0])}</a>'
                f'<div class="r-m"><span class="chip">{cat}</span> ★ {stars}'
                + (f' <b style="color:var(--accent)">+{diff}</b>' if diff > 0 else "")
                + f' · 推送 {pushed}</div></li>'
                for diff, stars, dot, repo, pushed, cat in rank)
            sec_rank_html = ('<ul id="results" style="margin-top:.4rem">' + rows + "</ul>"
                             + '<p class="search-meta">按本期（3 天）星标增量排序 · 总星标降序兜底</p>')
    except Exception as e:
        log_error("trends:security-rank", e)

    if not company_rows and not cat_rows:
        return False

    def bars(rows, mx, unit="条"):
        out = []
        for label, n in rows:
            out.append(
                f'<div style="display:flex;align-items:center;gap:.7rem;padding:.3rem 0">'
                f'<span style="flex:none;width:6.5rem;font-size:.85rem;color:var(--muted)">{label}</span>'
                f'<span style="height:.65rem;border-radius:99px;background:var(--accent);'
                f'width:{max(3, int(n * 100 / mx))}%"></span>'
                f'<span style="font-size:.8rem;color:var(--muted)">{n} {unit}</span></div>')
        return "".join(out)

    span = ""
    dates = sorted((i.get("publishedAt") or "")[:10] for i in items if i.get("publishedAt"))
    if dates:
        span = f"{dates[0]} → {dates[-1]}"
    body = ('<nav class="top"><a href="index.html">归档</a><span class="grow"></span></nav>'
            '<header class="hero"><p class="kicker">TRENDS · 本地计算</p>'
            '<h1>趋势洞察</h1></header>'
            f'<div class="lead"><p>基于本地精选镜像（{len(items)} 条 · {span}）计算，'
            '零 API 成本。公司热度按标题提及统计（30 天窗口）。</p></div>'
            + ('<h2 class="sec">公司热度 · 30 天</h2>' + bars(company_rows, cmax) if company_rows else "")
            + ('<h2 class="sec">分类分布 · 30 天</h2>' + bars(cat_rows, max(n for _, n in cat_rows)) if cat_rows else "")
            + ('<h2 class="sec">周收录量 · 12 周</h2>' + bars(wk_rows, wmax) if wk_rows else "")
            + ('<h2 class="sec">🔐 安全项目 · 增量排行</h2>' + sec_rank_html if sec_rank_html else "")
            + '<footer>镜像由 /selected snapshot+changes 维护，每日增量同步</footer>')
    write_if_changed(ARCHIVE_DIR / "trends.html", _page("趋势洞察", body))
    return True




CSS = """
:root { color-scheme: light dark;
  --bg:#F7F5F1; --fg:#1C1B19; --muted:#75726C; --card:#FFFFFF; --glow:#E08A3C;
  --line:#E6E2DA; --accent:#4657D5; --accent-soft:#EEF0FC; --chip:rgb(28 27 25 / .05); }
@media (prefers-color-scheme: dark) {
  :root { --bg:#131315; --fg:#EDEBE7; --muted:#93908A; --card:#1C1C1F; --glow:#5B6AE0;
          --line:#2B2B2F; --accent:#8FA0FF; --accent-soft:#232433; --chip:rgb(237 235 231 / .07); } }
* { box-sizing:border-box; }
html { -webkit-text-size-adjust:100%; }
body { margin:0; color:var(--fg);
  background:
    radial-gradient(72rem 46rem at 88% -12%, color-mix(in srgb, var(--accent) 8%, transparent), transparent 62%),
    radial-gradient(56rem 40rem at -12% 18%, color-mix(in srgb, var(--glow) 7%, transparent), transparent 58%),
    var(--bg);
  background-attachment:fixed;
  font:16px/1.85 -apple-system,"PingFang SC","Hiragino Sans GB","Segoe UI",sans-serif;
  font-feature-settings:"tnum"; }
main { max-width:46rem; margin:0 auto; padding:0 1.25rem 5rem; }
a { color:var(--accent); text-decoration:none; }
a:hover { text-decoration:underline; text-underline-offset:3px; }

/* 毛玻璃（macOS 风格：半透明 + 背景模糊 + 细线描边） */
.glass { background:color-mix(in srgb, var(--card) 76%, transparent);
  backdrop-filter:blur(22px) saturate(150%); -webkit-backdrop-filter:blur(22px) saturate(150%);
  border:1px solid color-mix(in srgb, var(--line) 80%, transparent);
  box-shadow:0 1px 2px rgb(0 0 0 / .03), 0 8px 28px -14px rgb(0 0 0 / .08); }

/* 顶部导航 */
nav.top { position:sticky; top:0; z-index:9; display:flex; gap:.9rem; align-items:center;
  padding:.65rem 0; margin-bottom:2rem; font-size:.82rem; color:var(--muted);
  background:color-mix(in srgb, var(--bg) 68%, transparent);
  backdrop-filter:blur(18px) saturate(160%); -webkit-backdrop-filter:blur(18px) saturate(160%);
  border-bottom:1px solid var(--line); }
nav.top .grow { flex:1; }

/* 头部 */
header.hero { margin:2.6rem 0 0; }
.kicker { font-size:.78rem; letter-spacing:.14em; color:var(--accent); margin:0 0 .5rem; font-weight:600; }
h1 { font:600 clamp(1.6rem,4.5vw,2.1rem)/1.3 ui-serif,"Songti SC","Noto Serif CJK SC",Georgia,serif;
  margin:0; }
h1 .date { color:var(--muted); font-weight:500; }
.lead { margin:1.1rem 0 0; }
.lead .headline { font:600 1.05rem/1.6 ui-serif,"Songti SC",serif; margin:0 0 .3rem; }
.lead p { margin:0; color:var(--muted); font-size:.92rem; }

/* 分区 */
h2.sec { display:flex; align-items:baseline; gap:.55rem; margin:2.8rem 0 .4rem;
  font-size:.8rem; font-weight:600; letter-spacing:.1em; color:var(--fg); }
h2.sec::before { content:""; flex:none; width:.5rem; height:.5rem; border-radius:1.5px;
  background:var(--accent); transform:translateY(-.12em); }
h2.sec .n { color:var(--accent); font-weight:600; }
h2.sec::after { content:""; flex:1; border-top:1px solid var(--line); transform:translateY(-.3em); }
h2.sec .n { font-weight:400; letter-spacing:0; }

/* 条目 */
.item { display:flex; gap:.8rem; padding:1rem 0; border-bottom:1px solid var(--line); }
.item:last-child { border-bottom:none; }
.item .num { flex:none; width:1.6rem; text-align:right; color:var(--muted);
  font:500 .8rem/1.9 ui-monospace,"SF Mono",Menlo,monospace; }
.item .body { flex:1; min-width:0; }
.item .t { font-weight:600; font-size:1rem; color:var(--fg); }
.item .t:hover { color:var(--accent); }
.meta { display:flex; flex-wrap:wrap; gap:.4rem; margin-top:.45rem; }
.chip { font-size:.72rem; line-height:1; padding:.28em .6em; border-radius:99px;
  background:var(--chip); color:var(--muted); white-space:nowrap; }
.chip.story { background:var(--accent-soft); color:var(--accent); }
.chip.story:hover { text-decoration:underline; }
.item p { margin:.45rem 0 0; font-size:.88rem; color:var(--muted); }
.stars { color:var(--accent); }
/* 已读 / 稍后读 / 仅看未读 */
.item.read .t { color:var(--muted); font-weight:400; }
.item.read .num { opacity:.4; }
body.hide-read .item.read { display:none; }
button.star, #unreadOnly, #backup, #restore { font:inherit; font-size:.72rem; line-height:1;
  padding:.32em .75em; border-radius:99px; border:1px solid var(--line);
  background:var(--chip); color:var(--muted); cursor:pointer; }
button.star { margin-top:.5rem; }
button.star.on { border-color:var(--accent); color:var(--accent); }
#unreadOnly { font-size:.78rem; }
#unreadOnly.on { background:var(--accent-soft); color:var(--accent); border-color:var(--accent); }

/* 快讯 */
ul.flashes { list-style:none; margin:.4rem 0 0; padding:0; }
ul.flashes li { display:flex; gap:.6rem; padding:.6rem 0; border-bottom:1px solid var(--line);
  font-size:.9rem; }
ul.flashes li:last-child { border-bottom:none; }
ul.flashes .dot { color:var(--accent); }
ul.flashes .src { color:var(--muted); font-size:.75rem; white-space:nowrap; }

/* 归档首页 */
.period-cards { display:grid; grid-template-columns:repeat(auto-fit,minmax(15rem,1fr));
  gap:.9rem; margin:1rem 0 0; }
.period-card { display:block; padding:1rem 1.1rem; border-radius:14px; color:var(--fg); }
.period-card:hover { text-decoration:none; border-color:color-mix(in srgb, var(--accent) 55%, transparent); }
.period-card .k { font-size:.75rem; letter-spacing:.1em; color:var(--accent); font-weight:600; }
.period-card .h { font:600 .95rem/1.5 ui-serif,"Songti SC",serif; margin:.3rem 0 0; }
#search { width:100%; margin-top:2.2rem; padding:.7rem 1rem; font:inherit; font-size:.92rem;
  color:var(--fg); background:transparent; border:none;
  border-radius:12px; outline:none; }
#search:focus { border-color:var(--accent); }
.search-meta { font-size:.75rem; color:var(--muted); margin:.4rem 0 0; }
#results { list-style:none; padding:0; margin:.6rem 0 0; }
#results li { padding:.75rem 0; border-bottom:1px solid var(--line); }
#results .r-t { font-weight:600; font-size:.95rem; }
#results .r-m { color:var(--muted); font-size:.78rem; margin-top:.15rem; }
h3.month { margin:2.4rem 0 .2rem; font-size:.85rem; letter-spacing:.08em; color:var(--muted); }
ul.days { list-style:none; padding:0; margin:0; }
ul.days li { display:flex; gap:1rem; align-items:baseline; padding:.55rem 0;
  border-bottom:1px solid var(--line); font-size:.92rem; }
ul.days .d { flex:none; width:5.2rem; color:var(--accent); }
ul.days .h { color:var(--muted); font-size:.85rem; overflow:hidden;
  text-overflow:ellipsis; white-space:nowrap; }

footer { margin-top:3.2rem; font-size:.78rem; color:var(--muted); }
"""


# ── HTML：渲染 ───────────────────────────────────────────────────────────────

PAGE_JS = """
(function(){try{
var KR='aihot_read',KS='aihot_star',KF='aihot_filter';
var get=function(k){return new Set(JSON.parse(localStorage.getItem(k)||'[]'))};
var set=function(k,s){localStorage.setItem(k,JSON.stringify(Array.from(s)))};
var read=get(KR),star=get(KS);
var nav=document.querySelector('nav.top');
var items=Array.prototype.slice.call(document.querySelectorAll('.item[data-id]'));
try {
  var bk=document.createElement('button'); bk.id='backup'; bk.textContent='备份状态';
  bk.onclick=function(){
    var data={read:localStorage.getItem('aihot_read')||'[]',star:localStorage.getItem('aihot_star')||'[]',exported:new Date().toISOString()};
    var blob=new Blob([JSON.stringify(data,null,1)],{type:'application/json'});
    var a=document.createElement('a'); a.href=URL.createObjectURL(blob);
    a.download='aihot-readstate-'+new Date().toISOString().slice(0,10)+'.json';
    document.body.appendChild(a); a.click(); a.remove();
  };
  var imp=document.createElement('input'); imp.type='file'; imp.accept='.json'; imp.style.display='none';
  imp.onchange=function(){
    var f=imp.files[0]; if(!f) return;
    var rd=new FileReader();
    rd.onload=function(){
      try{
        var d=JSON.parse(rd.result);
        if(d.read) localStorage.setItem('aihot_read',d.read);
        if(d.star) localStorage.setItem('aihot_star',d.star);
        location.reload();
      }catch(e){alert('文件无效');}
    };
    rd.readAsText(f);
  };
  var rs=document.createElement('button'); rs.id='restore'; rs.textContent='恢复状态';
  rs.onclick=function(){ imp.click(); };
  if(nav){ nav.appendChild(bk); nav.appendChild(rs); nav.appendChild(imp); }
}catch(e){}

if(nav&&items.length){
  var b=document.createElement('button');b.id='unreadOnly';b.textContent='仅看未读';
  if(localStorage.getItem(KF)==='1'){document.body.classList.add('hide-read');b.classList.add('on');}
  b.onclick=function(){var on=localStorage.getItem(KF)!=='1';
    localStorage.setItem(KF,on?'1':'0');document.body.classList.toggle('hide-read',on);
    b.classList.toggle('on',on);};
  nav.appendChild(b);
}
items.forEach(function(el){
  var id=el.getAttribute('data-id');if(!id)return;
  el.classList.toggle('read',read.has(id));
  var t=el.querySelector('a.t');
  if(t)t.addEventListener('click',function(){read.add(id);set(KR,read);el.classList.add('read');});
  var body=el.querySelector('.body');
  if(body){
    var s=document.createElement('button');s.className='star'+(star.has(id)?' on':'');
    s.textContent=star.has(id)?'★ 稍后读':'☆ 稍后读';
    s.onclick=function(){if(star.has(id)){star.delete(id);s.classList.remove('on');s.textContent='☆ 稍后读';}
      else{star.add(id);s.classList.add('on');s.textContent='★ 稍后读';}set(KS,star);};
    var meta=body.querySelector('.meta');
    if(meta)body.insertBefore(s,meta);else body.appendChild(s);
  }
});
}catch(e){}})();
"""


def _page(title: str, body: str) -> str:
    return ("<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            f"<title>{html.escape(title)}</title><style>{CSS}</style></head>"
            f"<body><main>{body}</main><script>{PAGE_JS}</script></body></html>")


def _topnav(left_right: list[str]) -> str:
    return ('<nav class="top"><a href="index.html">归档</a><span class="grow"></span>'
            + "".join(left_right) + "</nav>")


def _sections_html(report: dict) -> tuple[str, int]:
    """分类条目区块（日报/周报/月报共用），返回 (html, 条数)。"""
    e = html.escape
    parts, idx = [], 0
    for sec in report.get("sections") or []:
        items = sec.get("items") or []
        if not items:
            continue
        label = sec.get("label", "")
        parts.append(f'<h2 class="sec">{e(label)}'
                     f'<span class="n">{len(items)}</span></h2>')
        for it in items:
            idx += 1
            url, title = item_url(it), e(it.get("title", ""))
            t = (f'<a class="t" href="{e(url)}">{title}</a>' if url
                 else f'<span class="t">{title}</span>')
            chips = []
            if item_source(it):
                chips.append(f'<span class="chip">{e(item_source(it))}</span>')
            if ((it.get("links") or {}).get("aihot")):
                chips.append(f'<a class="chip story" href="{e(it["links"]["aihot"])}">事件脉络</a>')
            summary = e((it.get("summary") or "").strip())
            parts.append(
                f'<div class="item" data-id="{e(it.get("id", ""))}"><span class="num">{idx}</span>'
                f'<div class="body">{t}'
                + (f'<div class="meta">{"".join(chips)}</div>' if chips else "")
                + (f"<p>{summary}</p>" if summary else "")
                + "</div></div>")
    return "".join(parts), idx


def _flashes_html(report: dict) -> tuple[str, int]:
    e = html.escape
    flashes = report.get("flashes") or []
    if not flashes:
        return "", 0
    rows = []
    for f in flashes:
        url, title = item_url(f), e(f.get("title", ""))
        t = f'<a href="{e(url)}">{title}</a>' if url else title
        src = f'<span class="src">{e(item_source(f))}</span>' if item_source(f) else ""
        rows.append(f'<li><span class="dot">·</span><span>{t}</span>{src}</li>')
    return (f'<h2 class="sec">快讯<span class="n">{len(flashes)}</span></h2>'
            f'<ul class="flashes">{"".join(rows)}</ul>'), len(flashes)


def _security_html(state) -> str:
    e = html.escape
    projects = {}
    try:
        with open(SECURITY_CONFIG) as f:
            projects = {p["repo"]: p for p in json.load(f)["projects"]}
    except Exception:
        pass
    rows, total_new = [], 0
    prev = {s["repo"]: s["stars"] for s in state.get("prev", [])}
    CAT_ORDER = {"agent": 0, "tool": 1, "defense": 2, "skill": 3}
    CAT_CN = {"agent": "自主渗透", "tool": "工具扫描", "defense": "防护",
              "skill": "Skill", "other": "其他"}
    cat_of = lambda r: projects.get(r, {}).get("category", "other")
    # 按分类聚合排序（自主渗透 → 工具扫描 → 防护 → 其他），组内按星标降序
    cur_sorted = sorted(state.get("current", []),
                        key=lambda c: (CAT_ORDER.get(cat_of(c["repo"]), 9), -c["stars"]))
    for cur in cur_sorted:
        repo = cur["repo"]
        proj = projects.get(repo, {})
        name, url = proj.get("name", repo), proj.get("url") or f"https://github.com/{repo}"
        diff = cur["stars"] - prev.get(repo, cur["stars"])
        total_new += diff
        days = (beijing_now().replace(tzinfo=None)
                - datetime.strptime(cur["pushed"], "%Y-%m-%d")).days
        status = "●" if days <= 3 else ("◐" if days <= 14 else "○")
        cat_cn = CAT_CN.get(cat_of(repo), "其他")
        meta = (f'<span class="chip">{cat_cn}</span>'
                + f'<b style="color:var(--fg)">★ {cur["stars"]}</b>'
                + (f' <b class="stars">+{diff}</b>' if diff > 0 else "")
                + f' · fork {cur["forks"]} · issues {cur["issues"]} · 推送 {cur["pushed"]}')
        if cur.get("release") and cur["release"] != "N/A":
            meta += f' · {e(cur["release"])}' 
        desc = e(proj.get("description", ""))
        rows.append(
            f'<div class="item"><span class="num">{status}</span><div class="body">'
            f'<a class="t" href="{e(url)}">{e(name)}</a>'
            f'<div class="meta">{meta}</div>'
            + (f"<p>{desc}</p>" if desc else "")
            + "</div></div>")
    checked = datetime.fromtimestamp(state.get("fetched_at", 0)).strftime("%m/%d")
    note = (f"共 {len(rows)} 个项目 · 本期新增 {total_new} stars · {checked} 检查 · 每 3 天更新"
            + (f" · ⚠️ {len(state['errors'])} 个拉取失败" if state.get("errors") else ""))
    return (f'<h2 class="sec">安全项目追踪<span class="n">{len(rows)}</span></h2>'
            + "".join(rows) + f'<footer style="margin-top:.6rem">{note}</footer>')


def render_daily(report: dict, date: str, security_state=None) -> str:
    e = html.escape
    prev_d = (datetime.strptime(date, "%Y-%m-%d") - timedelta(days=1)).strftime("%Y-%m-%d")
    nav = []
    if (ARCHIVE_DIR / f"{prev_d}.html").exists():
        nav.append(f'<a href="{prev_d}.html">‹ 前一天</a>')
    body = [_topnav(nav),
            f'<header class="hero"><p class="kicker">AI HOT DAILY</p>'
            f'<h1>AI 热点日报 <span class="date">{date.replace("-", ".")}</span></h1></header>']
    lead = report.get("lead") or {}
    if lead.get("leadParagraph") or lead.get("title"):
        body.append('<div class="lead">'
                    + (f'<p class="headline">{e(lead["title"])}</p>' if lead.get("title") else "")
                    + (f"<p>{e(lead.get('leadParagraph', ''))}</p>" if lead.get("leadParagraph") else "")
                    + "</div>")
    highlights = report.get("highlights") or []
    if highlights:
        body.append(f'<h2 class="sec">今日要点<span class="n">{len(highlights)}</span></h2>')
        for it in highlights:
            url, title = item_url(it), e(it.get("title", ""))
            t = (f'<a class="t" href="{e(url)}">{title}</a>' if url
                 else f'<span class="t">{title}</span>')
            body.append(f'<div class="item" data-id="{e(it.get("id", ""))}"><span class="num">·</span>'
                        f'<div class="body">{t}</div></div>')
    sec_html, n_sec = _sections_html(report)
    flash_html, n_flash = _flashes_html(report)
    body.append(sec_html)
    if security_state and security_state.get("current"):
        body.append(_security_html(security_state))
    body.append(flash_html)
    web = (report.get("links") or {}).get("aihot") or f"https://aihot.news/daily/{date}"
    gen = (report.get("generatedAt") or "")[:16].replace("T", " ")
    body.append(f"<footer>共 {n_sec + n_flash} 条 · 数据来自 "
                f'<a href="https://aihot.news">aihot.news</a> · <a href="{e(web)}">网页版</a>'
                + (f" · 生成于 {gen}" if gen else "") + "</footer>")
    return _page(f"AI 日报 · {date}", "".join(body))


def render_period(report: dict, kind: str) -> str:
    e = html.escape
    key = period_key(report)
    word = "周报" if kind == "weekly" else "月报"
    body = [_topnav([]),
            f'<header class="hero"><p class="kicker">AI HOT {"WEEKLY" if kind == "weekly" else "MONTHLY"}</p>'
            f'<h1>AI 热点{word} <span class="date">{key}</span></h1></header>']
    if report.get("headline") or report.get("overview"):
        body.append('<div class="lead">'
                    + (f'<p class="headline">{e(report["headline"])}</p>' if report.get("headline") else "")
                    + (f"<p>{e(report.get('overview', ''))}</p>" if report.get("overview") else "")
                    + "</div>")
    sec_html, n = _sections_html(report)
    body.append(sec_html)
    web = (report.get("links") or {}).get("aihot") or ""
    body.append(f"<footer>共 {n} 条 · {report.get('periodStart', '')} ~ {report.get('periodEnd', '')}"
                f' · 数据来自 <a href="https://aihot.news">aihot.news</a>'
                + (f' · <a href="{e(web)}">网页版</a>' if web else "") + "</footer>")
    return _page(f"AI {word} · {key}", "".join(body))


INDEX_JS = """
const RECENT = __RECENT_DATA__;          // 最近 14 天全量（含摘要），内嵌
const PERIODS = __PERIOD_DATA__;         // 最新周报/月报条目，内嵌
const SHARD_MANIFEST = __SHARD_MANIFEST__; // 更早月份分片清单 [{m,n}]，新→旧，按需加载
window.SEARCH_SHARDS = window.SEARCH_SHARDS || {};
const loaded = new Set();
const box = document.getElementById('search');
const out = document.getElementById('results');
const meta = document.getElementById('search-meta');

function dataset() {
  let all = RECENT.concat(PERIODS);
  for (const m of loaded) all = all.concat(window.SEARCH_SHARDS[m] || []);
  return all;
}
function loadNextShard() {
  const next = SHARD_MANIFEST.find(s => !loaded.has(s.m));
  if (!next) return;
  loaded.add(next.m);  // 先占位防重复注入；加载失败也算处理过
  const sc = document.createElement('script');
  sc.src = 'search-' + next.m + '.js';
  sc.onload = sc.onerror = () => render();
  document.body.appendChild(sc);
}
function render() {
  const q = box.value.trim().toLowerCase();
  if (q.length < 2) { out.innerHTML = ''; meta.textContent = ''; return; }
  const hits = dataset().filter(x => (x.t + ' ' + x.s).toLowerCase().includes(q)).slice(0, 50);
  const total = SHARD_MANIFEST.length;
  meta.textContent = (hits.length ? hits.length + ' 条结果 · ' : '')
    + (total ? `已检索 最近14天 + ${loaded.size}/${total} 个历史分片` : '已检索 最近14天');
  out.innerHTML = hits.map(x =>
    `<li><a class="r-t" href="${x.p}">${x.t}</a>` +
    (x.u ? ` · <a class="r-m" href="${x.u}">原文</a>` : '') +
    `<div class="r-m">${x.d}</div>` +
    (x.s ? `<div class="r-m">${x.s}</div>` : '') + `</li>`
  ).join('') || '<li><div class="r-m">没有匹配的条目</div></li>';
  if (hits.length < 50 && SHARD_MANIFEST.some(s => !loaded.has(s.m))) loadNextShard();
}
box.addEventListener('input', render);
document.addEventListener('keydown', ev => {
  if (ev.key === '/' && document.activeElement !== box) { ev.preventDefault(); box.focus(); }
});
try {
  const stars = new Set(JSON.parse(localStorage.getItem('aihot_star') || '[]'));
  const later = dataset().filter(x => x.i && stars.has(x.i));
  const t = document.getElementById('later-title'), u = document.getElementById('later');
  if (later.length) {
    t.hidden = false;
    u.innerHTML = later.map(x =>
      `<li><a class="d" href="${x.p}">${x.d}</a><span class="h">${x.t}</span></li>`).join('');
  }
} catch (e) {}
"""


def _lead_title_of(date: str) -> str:
    try:
        r = json.loads((CACHE_DIR / f"report-{date}.json").read_text())["data"]["report"]
        return (r.get("lead") or {}).get("title", "")
    except Exception:
        return ""


def render_index(periods: list[tuple[str, str, str]]) -> str:
    """periods: [(文件名, 标签, headline)]；按月分组列日报，附本地搜索。"""
    entries, months, cur = [], [], None
    for p in sorted(ARCHIVE_DIR.glob("????-??-??.html"), reverse=True):
        d = p.stem
        ym = d[:7]
        if ym != cur:
            cur = ym
            months.append((ym, []))
        months[-1][1].append(d)

    cards = "".join(
        f'<a class="period-card glass" href="{fn}.html"><div class="k">{label}</div>'
        f'<div class="h">{html.escape(headline or "查看完整内容")}</div></a>'
        for fn, label, headline in periods)

    month_html = []
    for ym, days in months:
        rows = []
        for d in days:
            wd = "一二三四五六日"[datetime.strptime(d, "%Y-%m-%d").weekday()]
            h = html.escape(_lead_title_of(d))
            rows.append(f'<li><a class="d" href="{d}.html">{d[5:].replace("-", "/")} 周{wd}</a>'
                        + (f'<span class="h">{h}</span>' if h else "") + "</li>")
        month_html.append(f'<h3 class="month">{ym[:4]} 年 {int(ym[5:])} 月</h3>'
                          f'<ul class="days">{"".join(rows)}</ul>')

    # 分片搜索索引：页面加载成本恒定。
    # 最近 14 天全量内嵌（含摘要）；更早的按月写 search-YYYY-MM.js，
    # 搜索时用 <script src> 懒加载（file:// 下 fetch 被禁而 script 标签可用）。
    today0 = beijing_date()
    recent, shards, periods_idx = [], {}, []
    for p in sorted(ARCHIVE_DIR.glob("????-??-??.html")):
        try:
            r = json.loads((CACHE_DIR / f"report-{p.stem}.json").read_text())["data"]["report"]
        except Exception:
            continue
        try:
            age = (datetime.strptime(today0, "%Y-%m-%d")
                   - datetime.strptime(p.stem, "%Y-%m-%d")).days
        except ValueError:
            age = 999
        for sec in r.get("sections") or []:
            for it in sec.get("items") or []:
                if not it.get("title"):
                    continue
                entry = {"t": it["title"], "s": "" if age > 14 else (it.get("summary") or "")[:90],
                         "d": p.stem, "p": p.name, "u": item_url(it), "i": it.get("id", "")}
                (shards.setdefault(p.stem[:7], []) if age > 14 else recent).append(entry)
    for fn, _, _ in periods:
        kind = "weekly" if "W" in fn else "monthly"
        try:
            r = json.loads((CACHE_DIR / f"{kind}-latest.json").read_text())["data"]["report"]
        except Exception:
            continue
        for sec in r.get("sections") or []:
            for it in sec.get("items") or []:
                if it.get("title"):
                    periods_idx.append({"t": it["title"], "s": (it.get("summary") or "")[:90],
                                        "d": fn, "p": fn + ".html", "u": item_url(it),
                                        "i": it.get("id", "")})

    # 精选镜像并入分片：覆盖从未进日报的条目，全史搜索（按 id 去重，minimal 无摘要→仅标题）
    seen_ids = {x["i"] for x in recent + periods_idx if x.get("i")}
    for ym_ents in shards.values():
        seen_ids.update(x["i"] for x in ym_ents if x.get("i"))
    for it in (read_selected() or []):
        iid, d = it.get("id"), (it.get("publishedAt") or "")[:10]
        if not iid or len(d) != 10 or iid in seen_ids:
            continue
        seen_ids.add(iid)
        shards.setdefault(d[:7], []).append(
            {"t": it.get("title") or "", "s": "", "d": d,
             "p": ((it.get("links") or {}).get("aihot") or ""),
             "u": ((it.get("links") or {}).get("original") or ""), "i": iid})

    for ym, ents in shards.items():  # 分片落盘（变更跳写）+ 清理孤儿分片
        js = ('window.SEARCH_SHARDS = window.SEARCH_SHARDS || {};\n'
              f'window.SEARCH_SHARDS["{ym}"] = '
              + json.dumps(ents, ensure_ascii=False).replace("</", "<\\/") + ';\n')
        write_if_changed(ARCHIVE_DIR / f"search-{ym}.js", js)
    for stale in ARCHIVE_DIR.glob("search-????-??.js"):
        if stale.stem[7:] not in shards:
            stale.unlink()

    manifest = sorted(({"m": ym, "n": len(e)} for ym, e in shards.items()),
                      key=lambda x: x["m"], reverse=True)
    def _js(obj):
        return json.dumps(obj, ensure_ascii=False).replace("</", "<\\/")
    js = (INDEX_JS.replace("__RECENT_DATA__", _js(recent))
                .replace("__PERIOD_DATA__", _js(periods_idx))
                .replace("__SHARD_MANIFEST__", _js(manifest)))
    extra_nav = []
    if DISCOVER_PAGE.exists():
        extra_nav.append('<a href="discover.html">项目发现</a>')
    if (ARCHIVE_DIR / "trends.html").exists():
        extra_nav.append('<a href="trends.html">趋势</a>')
    if (ARCHIVE_DIR / "categories.html").exists():
        extra_nav.append('<a href="categories.html">分类</a>')
    if (ARCHIVE_DIR / "bloggers.html").exists():
        extra_nav.append('<a href="bloggers.html">博主</a>')
    # 「我的关注」：关键词命中（30 天窗口，含从未进日报的镜像条目），构建时本地计算
    focus_html = ""
    try:
        with open(FOCUS_CONFIG) as f:
            focus_cfg = json.load(f)
        kws = [k.lower() for k in focus_cfg.get("keywords") or []]
        window = int(focus_cfg.get("days", 30))
        if kws:
            cutoff = beijing_date(-(window - 1))
            pool: list = list(recent) + list(periods_idx)
            for ents in shards.values():
                pool.extend(ents)
            uniq: dict = {}
            for x in pool:
                uniq.setdefault(x.get("i") or x.get("u") or (x.get("p") + x.get("t")), x)
            hit_rows = [x for x in uniq.values()
                        if x.get("d", "") >= cutoff
                        and any(k in (x.get("t", "") + " " + x.get("s", "")).lower() for k in kws)]
            hit_rows.sort(key=lambda x: x.get("d"), reverse=True)
            hits = hit_rows[:20]
            kw_count = {}
            for x in hit_rows:
                low = (x.get("t", "") + " " + x.get("s", "")).lower()
                for k in kws:
                    if k in low:
                        kw_count[k] = kw_count.get(k, 0) + 1
            if hits or kw_count:
                chips = "".join(f'<span class="chip">{e(k)} {n}</span>'
                                for k, n in sorted(kw_count.items(), key=lambda x: -x[1]))
                rows = "".join(
                    f'<li><a class="r-t" href="{e(x.get("u") or x.get("p"))}">{e(x["t"])}</a>'
                    + (f' · <a class="r-m" href="{e(x.get("u"))}">原文</a>' if x.get("u") else "")
                    + f'<div class="r-m">{x.get("d")}</div>'
                    + (f'<div class="r-m">{e(x.get("s"))}</div>' if x.get("s") else "")
                    + "</li>" for x in hits)
                focus_html = ('<h2 class="sec">🎯 我的关注<span class="n">'
                              f'{len(hits)}</span></h2>'
                              + (f'<div class="meta" style="margin:.4rem 0">{chips}</div>'
                                 if chips else "")
                              + f'<ul id="focus" style="margin-top:.4rem">{rows}</ul>')
    except Exception as e:
        log_error("focus", e)

    body = ('<nav class="top"><span>AI HOT · 本地归档</span><span class="grow"></span>'
            + "".join(extra_nav) + '</nav>'
            '<header class="hero"><p class="kicker">ARCHIVE</p>'
            '<h1>AI 热点日报 · 归档</h1></header>'
            + (f'<div class="period-cards">{cards}</div>' if cards else "")
            + focus_html
            + '<input id="search" class="glass" type="search" placeholder="搜索标题 / 摘要…（本地索引，按 / 聚焦，历史分片自动按需加载）" autocomplete="off">'
            + '<p class="search-meta" id="search-meta"></p><ul id="results"></ul>'
            + '<h2 class="sec" id="later-title" hidden>⭐ 稍后读</h2><ul id="later" class="days"></ul>'
            + "".join(month_html)
            + f"<script>{js}</script>")
    return _page("AI 日报归档", body)


# ── 本地数据治理：有意的归档永久保留，缓存类按期回收 ────────────────────────

RETENTION = {
    "story_page": 14,        # 事件页：热榜滚动，14 天前的没人看
    "story_cache": 14,
    "notified": 30,          # 早报哨兵
    "discover_max": 200,     # 发现候选池封顶（dead 项优先淘汰）
}


def housekeep() -> None:
    now = time.time()

    def _prune(base: Path, pattern: str, days: int):
        cutoff = now - days * 86400
        try:
            for p in base.glob(pattern):
                if p.stat().st_mtime < cutoff:
                    p.unlink()
        except Exception as e:
            log_error(f"housekeep:{pattern}", e)

    _prune(ARCHIVE_DIR, "story-*.html", RETENTION["story_page"])
    _prune(CACHE_DIR, "story-*.json", RETENTION["story_cache"])
    _prune(CACHE_DIR, "notified-*", RETENTION["notified"])

    try:  # 候选池封顶：dead 优先淘汰，其余按最后提及时间保新
        st = json.loads(DISCOVER_CACHE.read_text())
        articles = st.pop("_articles", None)
        entries = [(k, v) for k, v in st.items()]
        dead = [(k, v) for k, v in entries if v.get("dead")]
        alive = sorted((kv for kv in entries if not kv.get("dead")),
                       key=lambda kv: min((m.get("d") or "0") for m in (kv[1].get("mentions") or [{"d": "9"}])),
                       reverse=True)
        keep = dict(alive[: RETENTION["discover_max"]]) + dict(dead[-20:])
        if articles:
            keep["_articles"] = articles
        if keep != st:  # 内容比较（len 会把 _articles 的有无误判成变化）
            atomic_write(DISCOVER_CACHE, json.dumps(keep, ensure_ascii=False, indent=1))
    except Exception:
        pass


# ── HTML：落盘编排 ───────────────────────────────────────────────────────────

def write_daily_page(report: dict, date: str) -> Path:
    out = ARCHIVE_DIR / f"{date}.html"
    security = fetch_security() if date == beijing_date() else None
    write_if_changed(out, render_daily(report, date, security))
    return out


def write_period_page(kind: str) -> str | None:
    report = fetch_period(kind)
    if not report:
        return None
    key = period_key(report)
    if key:
        write_if_changed(ARCHIVE_DIR / f"{key}.html", render_period(report, kind))
    return key


def write_index() -> None:
    periods = []
    for kind, label in (("weekly", "本周回顾"), ("monthly", "本月回顾")):
        try:
            r = json.loads((CACHE_DIR / f"{kind}-latest.json").read_text())["data"]["report"]
            key = period_key(r)
            if key and (ARCHIVE_DIR / f"{key}.html").exists():
                periods.append((key, f"{label} · {key}", r.get("headline") or ""))
        except Exception:
            pass
    write_if_changed(ARCHIVE_DIR / "index.html", render_index(periods))


# ── SwiftBar 菜单 ────────────────────────────────────────────────────────────
# 协议规则（2.1.1 源码验证）：首个 --- 前只允许 1 行（多行会被 5 秒轮播，
# 带 href 的标题行会把点击图标变成打开链接）；子项用行首 --，submenu= 不支持。

def sb_clean(s: str) -> str:
    return s.replace("|", "／").replace("\n", " ").strip()


def sb_trunc(s: str, n: int) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def render_menu(report, date, html_path, error, security, hot, resets,
                    update=None) -> str:
    if report is None:
        lines = ["📰! | color=#FF3B30", "---",
                 "AI 日报暂时拉不到 | size=13",
                 "打开网页版 | href=https://aihot.news/daily/" + date, "---",
                 "立即刷新 | refresh=true terminal=false"]
        if error:
            lines.insert(3, sb_trunc(sb_clean(error), 80) + " | size=12 color=#98989d")
        return "\n".join(lines)

    web = (report.get("links") or {}).get("aihot") or f"https://aihot.news/daily/{date}"
    fresh = "" if date == beijing_date() else " · 最新一期"
    # 未读角标：今天日报已发布且尚未通过菜单打开过 → 图标旁显示条数
    badge = ""
    if date == beijing_date() and read_state().get("opened") != date:
        badge = (" " + str(sum(len(s.get("items") or []) for s in report.get("sections") or [])
                           + len(report.get("flashes") or [])))
    # 图标：标题行写 :sf符号名: 语法，symbolize 默认开启会把它渲染成 SF Symbol
    # （sfimage= 只作用于下拉菜单项，状态栏标题行不认）
    # 排版原则：活信息优先（热榜→要点→快讯→分类），动作沉底；分区用 SF Symbols
    # （单色、字重统一、自动适配深浅色），不用 emoji（色彩杂、跨版本渲染不一致）。
    deg = degraded_families(2)
    warn = " ⚠" if deg else ""
    lines = [f"热点{badge}{warn}", "---",
             f"AI 热点日报 · {date[5:].replace('-', '/')}{fresh} | size=14 href={web}"]
    if deg:
        lines.append("⚠ 接口异常：" + "、".join(deg) +
                     " | size=11 color=#FF9F0A href=https://aihot.news")

    # 热榜
    hot_items = (hot or {}).get("items") or []
    if hot_items:
        lines += ["---", f":flame: 实时热榜 · {len(hot_items)} | size=13 sfcolor=indigo,mediumpurple"]
        for it in hot_items:
            title = sb_trunc(sb_clean(it.get("title", "")), 52)
            sid = it.get("storyPublicId") or ""
            local = ARCHIVE_DIR / f"{_story_fname(sid)}.html" if sid else None
            if local and local.exists():  # 本地事件页优先（含 AI 综述+完整时间线）
                lines.append(f"--{it.get('rank', '')}. {title} · {it.get('sourceCount', 0)}源"
                             f" | bash=/usr/bin/open param1={local} terminal=false")
            else:
                links = it.get("links") or {}
                url = links.get("story") or links.get("aihot") or ""
                lines.append(f"--{it.get('rank', '')}. {title} · {it.get('sourceCount', 0)}源"
                             + (f" | href={url}" if url else ""))

    MENU_SF = {"模型发布/更新": "brain", "产品发布/更新": "shippingbox",
               "行业动态": "newspaper", "论文研究": "doc.text",
               "技巧与观点": "lightbulb"}
    # 要点 / 快讯 / 分类
    def children(rows, flash=False):
        for it in rows:
            title = sb_trunc(sb_clean(it.get("title", "")), 60)
            if flash and item_source(it):
                title += f" — {sb_trunc(sb_clean(item_source(it)), 18)}"
            url = item_url(it)
            # 每行必须有动作（无动作=macOS 禁用灰）；链接缺失时兜底打开本地今日页
            if url:
                lines.append(f"--{title} | href={url}")
            else:
                lines.append(f"--{title} | bash=/usr/bin/open param1={html_path} terminal=false")

    highlights = report.get("highlights") or []
    if highlights:
        lines += ["---", f":sparkles: 今日要点 · {len(highlights)} | size=13 sfcolor=indigo,mediumpurple"]
        children(highlights)
    flashes = report.get("flashes") or []
    if flashes:
        lines += ["---", f":bolt: 快讯 · {len(flashes)} | size=13 sfcolor=indigo,mediumpurple"]
        children(flashes, flash=True)
    for sec in report.get("sections") or []:
        items = sec.get("items") or []
        if not items:
            continue
        label = sec.get("label", "")
        lines += ["---", f":{MENU_SF.get(label, 'list.bullet')}: {label} · {len(items)} "
                         f"| size=13 sfcolor=indigo,mediumpurple"]
        children(items)

    # 安全追踪
    current = (security or {}).get("current") or []
    if current:
        projects = {}
        try:
            with open(SECURITY_CONFIG) as f:
                projects = {p["repo"]: p for p in json.load(f)["projects"]}
        except Exception:
            pass
        prev = {s["repo"]: s["stars"] for s in (security or {}).get("prev", [])}
        lines += ["---", f":shield: 安全追踪 · {len(current)} | size=13 sfcolor=indigo,mediumpurple"]
        # 按分类分组子菜单（category 字段可在 ai-security-projects.json 自由调整）
        CAT_LABEL = {"agent": "🤖 自主渗透 Agent", "tool": "🧰 安全工具与扫描",
                     "defense": "🛡 防护", "skill": "📝 Skill/插件", "other": "📌 其他"}
        grouped = {}
        for cur in current:
            grouped.setdefault(projects.get(cur["repo"], {}).get("category", "other"), []).append(cur)
        for cat in ("agent", "tool", "defense", "skill", "other"):
            rows = grouped.get(cat) or []
            if not rows:
                continue
            lines.append(f"--{CAT_LABEL.get(cat, cat)} · {len(rows)} | size=12")
            for cur in rows:
                name = sb_trunc(sb_clean(projects.get(cur["repo"], {}).get("name", cur["repo"])), 36)
                diff = cur["stars"] - prev.get(cur["repo"], cur["stars"])
                days = (beijing_now().replace(tzinfo=None)
                        - datetime.strptime(cur["pushed"], "%Y-%m-%d")).days
                # 苹果语义色活性圆点：绿=3 天内推送 / 橙=14 天内 / 红=更久
                dot_name = "green" if days <= 3 else ("orange" if days <= 14 else "red")
                title = f":circle.fill: {name} ★{cur['stars']}" + (f" +{diff}" if diff > 0 else "")
                url = projects.get(cur["repo"], {}).get("url") or f"https://github.com/{cur['repo']}"
                lines.append(f"----{title} | href={url} sfcolor={dot_name}")
        lines.append("--活性灯：绿 3 天内有推送 · 橙 14 天内 · 红 更久 | color=#98989d size=11")
        checked = datetime.fromtimestamp((security or {}).get("fetched_at", 0)).strftime("%m/%d")
        lines.append(f"--上次检查 {checked} · 每 3 天更新 | color=#98989d size=11")
        if DISCOVER_PAGE.exists():
            lines.append(f"--新项目候选 | bash=/usr/bin/open param1={DISCOVER_PAGE} terminal=false")
        lines.append(f"--刷新安全数据 | bash={sys.executable} "
                     f"param1={os.path.realpath(__file__)} param2=--refresh-security "
                     f"terminal=false refresh=true")

    # 额度重置
    if resets:
        lines += ["---", ":arrow.clockwise: 额度重置 | size=13 sfcolor=indigo,mediumpurple"]
        for slug, name in RESET_PRODUCTS:
            events = (resets.get(slug) or {}).get("events") or []
            if events:
                ev = events[-1]
                when = (ev.get("createdAt") or "")[:16].replace("T", " ")[5:]
                lines.append(f"--{name} · {sb_trunc(sb_clean(ev.get('title', '')), 36)} · {when}"
                             f" | href={API}/agent/{slug}-resets")
            else:
                lines.append(f"--{name} · 近 7 天无重置 | href={API}/agent/{slug}-resets")

    # 博主动态（快路径铁律：只读缓存，网络留给后台构建）
    try:
        _bl = fetch_bloggers(online=False)
    except Exception:
        _bl = []
    bl_lines = bloggers_menu_lines(_bl)
    if bl_lines:
        lines += ["---"] + bl_lines

    # 入口
    lines += ["---"]
    if html_path and html_path.exists():
        lines.append(f"打开今日日报 | bash={Path.home() / 'bin' / 'open-page.sh'} "
                     f"param1={html_path} terminal=false")
    for kind, label in (("weekly", "本周回顾"), ("monthly", "本月回顾")):
        try:
            r = json.loads((CACHE_DIR / f"{kind}-latest.json").read_text())["data"]["report"]
            key = period_key(r)
            if key and (ARCHIVE_DIR / f"{key}.html").exists():
                lines.append(f"{label} · {key} | bash=/usr/bin/open "
                             f"param1={ARCHIVE_DIR / (key + '.html')} terminal=false")
        except Exception:
            pass
    lines.append(f"归档 · 搜索 | bash=/usr/bin/open param1={ARCHIVE_DIR / 'index.html'} terminal=false")
    for fname, label in (("trends.html", "趋势洞察"), ("categories.html", "分类时间线")):
        p = ARCHIVE_DIR / fname
        if p.exists():
            lines.append(f"{label} | bash=/usr/bin/open param1={p} terminal=false")
    if update and update.get("remote"):
        lines.append(f"🆕 升级 aihot-reader v{update['remote']} | bash=/bin/bash "
                     f"param1={Path.home() / 'bin' / 'swiftbar-upgrade.sh'} terminal=false")
    lines.append("---")
    lines.append("立即刷新 | refresh=true terminal=false")
    # SwiftBar 2.1.1 增量菜单更新在内容频繁变化时会周期性损坏渲染（大面积灰行），
    # 全量重建（重启 app）可愈——给用户一个一键自愈入口
    lines.append(f"菜单异常？重启 SwiftBar | bash={Path.home() / 'bin' / 'swiftbar-restart.sh'} "
                 f"terminal=false")
    return "\n".join(lines)


# ── 早报通知 ─────────────────────────────────────────────────────────────────

def notify_daily() -> None:
    """日报发布后的 macOS 原生通知（launchd 每天 08:15/08:45/09:15 调，哨兵保证只发一次）。"""
    date = beijing_date()
    sentinel = CACHE_DIR / f"notified-{date}"
    if sentinel.exists() or read_state().get("opened") == date:
        return  # 今天已通知过，或你已经读过了
    report = fetch_report(date)
    if not report:
        return  # 还没发布，等下一次
    n = (sum(len(s.get("items") or []) for s in report.get("sections") or [])
         + len(report.get("flashes") or []))
    lead = ((report.get("lead") or {}).get("title") or "今日要点已就绪")[:60].replace('"', '\\"')
    try:
        subprocess.run(["osascript", "-e",
                        f'display notification "{lead}（共 {n} 条）" '
                        f'with title "AI 热点日报 · {date}" subtitle "点菜单栏 ✨ 阅读"'],
                       timeout=15)
        sentinel.touch()
    except Exception as e:
        log_error("notify", e)


# ── 命令入口 ─────────────────────────────────────────────────────────────────

def main() -> None:
    ap = argparse.ArgumentParser(description="AI HOT 本地阅读器")
    ap.add_argument("--swiftbar", action="store_true", help="输出 SwiftBar 菜单文本")
    ap.add_argument("--date", help="生成指定日期的 HTML 页面")
    ap.add_argument("--backfill", type=int, default=0, help="回填最近 N 天归档")
    ap.add_argument("--refresh-security", action="store_true", help="强制刷新安全追踪")
    ap.add_argument("--mark-opened", metavar="DATE", help="标记某日日报已读（清菜单角标）")
    ap.add_argument("--notify", action="store_true", help="日报已发布则发系统通知（launchd 定时调用）")
    ap.add_argument("--build", action="store_true", help="后台构建：并行抓取+写页面（菜单路径派生）")
    ap.add_argument("--discover", action="store_true", help="手动跑一次安全项目发现并生成页面")
    args = ap.parse_args()

    if args.mark_opened:
        mark_opened(args.mark_opened)
        return

    if args.discover:
        n = build_discover_page()
        print(f"discover: {n} candidates -> {DISCOVER_PAGE}" if n else "discover: no candidates")
        return

    if args.notify:
        notify_daily()
        return

    if args.build:
        build_all()
        return

    if args.refresh_security:
        state = fetch_security(force=True)
        n = len((state or {}).get("current") or [])
        print(f"security: {n} ok, {len((state or {}).get('errors') or [])} failed")
        return

    if args.date:
        report = fetch_report(args.date)
        if not report:
            sys.exit(f"ERROR: {args.date} 日报拉取失败")
        print(write_daily_page(report, args.date))
        write_index()
        return

    if args.backfill:
        ok, miss = 0, []
        for i in range(args.backfill):
            d = beijing_date(-i)
            report = fetch_report(d)
            if report:
                write_daily_page(report, d)
                ok += 1
            else:
                miss.append(d)
        write_period_page("weekly")
        write_period_page("monthly")
        write_index()
        print(f"backfill: {ok} ok, missing: {', '.join(miss) or '-'}")
        return

    # 菜单快路径：只读缓存（至多一次热榜短抓取），零写盘；
    # 页面/索引由派生的后台构建负责（flock 互斥 + 并行抓取）
    if args.swiftbar:
        try:
            report, date = fast_latest_report()
            hot = fast_hot()
            resets = {s: read_cache(f"resets-{s}.json") for s, _ in RESET_PRODUCTS}
            resets = {k: v for k, v in resets.items() if v}
            try:  # security-state.json 是裸状态（无 data 壳），单独读
                security = json.loads(SECURITY_STATE.read_text())
            except Exception:
                security = None
            html_path = ARCHIVE_DIR / f"{date}.html"
            spawn_build()
            error = None if report else "aihot.news 不可达或当日报告未发布"
            print(render_menu(report, date, html_path, error, security, hot, resets,
                              check_update()))
        except Exception as e:  # 菜单兜底：任何异常都不能让菜单栏空白
            log_error("menu", e)
            print("📰\n---\n菜单生成异常（详见 errors.log） | color=#FF3B30\n---\n立即刷新 | refresh=true terminal=false")
        return

    # 其他直接调用（无参数）：做一次完整构建
    build_all()


if __name__ == "__main__":
    main()
