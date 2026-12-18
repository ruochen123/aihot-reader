#!/usr/bin/env python3
"""ai-daily-report.py 单元测试（stdlib unittest，零依赖）。

运行： /opt/homebrew/bin/python3 tests/test_units.py -v
隔离： 全部写入临时目录，不碰真实 ~/.cache 与 ~/Documents。
"""
import importlib.util
import json
import os
import pathlib
import sys
import tempfile
import time
import unittest
from datetime import timedelta, timezone
from unittest import mock

REPO = pathlib.Path(__file__).resolve().parent.parent


def load_module():
    spec = importlib.util.spec_from_file_location("m", REPO / "aihot-report.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class Base(unittest.TestCase):
    """每个用例：临时目录接管全部状态路径。"""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.cache = pathlib.Path(self.tmp) / "cache"
        self.archive = pathlib.Path(self.tmp) / "archive"
        self.m = load_module()
        m = self.m
        keys = ("CACHE_DIR", "ARCHIVE_DIR", "API_HEALTH", "SECURITY_STATE",
                "SECURITY_CONFIG", "UPDATE_STATE", "DISCOVER_CACHE",
                "DISCOVER_PAGE", "FOCUS_CONFIG", "BLOGGERS_CONFIG")
        self._saved = {k: getattr(m, k) for k in keys if hasattr(m, k)}
        m.CACHE_DIR = self.cache
        m.ARCHIVE_DIR = self.archive
        m.API_HEALTH = self.cache / "api-health.json"
        m.SECURITY_STATE = self.cache / "security-state.json"
        m.SECURITY_CONFIG = self.cache / "ai-security-projects.json"
        m.UPDATE_STATE = self.cache / "update-state.json"
        m.DISCOVER_CACHE = self.cache / "discover-candidates.json"
        m.DISCOVER_PAGE = self.archive / "discover.html"
        m.FOCUS_CONFIG = self.cache / "focus.json"
        m.BLOGGERS_CONFIG = self.cache / "bloggers.json"
        self.cache.mkdir(parents=True, exist_ok=True)
        self.archive.mkdir(parents=True, exist_ok=True)

    def tearDown(self):
        m = self.m
        for k, v in self._saved.items():
            setattr(m, k, v)
        import shutil
        shutil.rmtree(self.tmp, ignore_errors=True)

    def write_json(self, path, obj):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(obj, ensure_ascii=False))


class TestSentinel(Base):
    def test_neutral_404_not_counted(self):
        """日报当天 404 = 未发布（预期），不计失败。"""
        today = self.m.beijing_date()
        self.m.sentinel_record(f"https://aihot.news/api/v1/dailies/{today}", "404", None)
        st = json.loads(self.m.API_HEALTH.read_text())["日报"]
        self.assertEqual(st["failures"], 0)
        self.assertIn("尚未发布", st["last_status"])

    def test_real_failure_counted(self):
        """非当天日期 404 = 真故障，计入失败。"""
        self.m.sentinel_record("https://aihot.news/api/v1/dailies/2020-01-01", "404", None)
        st = json.loads(self.m.API_HEALTH.read_text())["日报"]
        self.assertEqual(st["failures"], 1)

    def test_success_resets(self):
        self.m.sentinel_record("https://aihot.news/api/v1/dailies/x", "000", None)
        self.m.sentinel_record("https://aihot.news/api/v1/dailies/x", "200",
                               {"schemaVersion": 1, "report": {"sections": []}})
        st = json.loads(self.m.API_HEALTH.read_text())["热榜" if False else "日报"]
        self.assertEqual(st["failures"], 0)

    def test_schema_jump_detected_and_recovered(self):
        ok = {"schemaVersion": 1, "items": []}
        bump = {"schemaVersion": 2, "items": []}
        url = "https://aihot.news/api/v1/hot-topics"
        self.m.sentinel_record(url, "200", ok)
        self.m.sentinel_record(url, "200", bump)
        st = json.loads(self.m.API_HEALTH.read_text())["热榜"]
        self.assertIn("1→2", st.get("schema_changed", ""))
        self.assertEqual(st["schema_seen"], 2)
        self.m.sentinel_record(url, "200", ok)  # 恢复到 v1 → 跳变清除
        st = json.loads(self.m.API_HEALTH.read_text())["热榜"]
        self.assertEqual(st.get("schema_changed", ""), "")

    def test_validate_shapes(self):
        self.assertFalse(self.m._validate("日报", {"schemaVersion": 1})[0])
        self.assertTrue(self.m._validate(
            "日报", {"schemaVersion": 1, "report": {"sections": []}})[0])
        self.assertFalse(self.m._validate("热榜", {"schemaVersion": 1, "x": 1})[0])
        self.assertTrue(self.m._validate("热榜", {"schemaVersion": 1, "items": []})[0])


class TestSecurityMerge(Base):
    def setUp(self):
        super().setUp()
        self.m.SECURITY_STATE.write_text(json.dumps({
            "fetched_at": time.time() - 100,
            "current": [
                {"repo": "a/ok", "stars": 10, "forks": 1, "issues": 0,
                 "pushed": self.m.beijing_date(), "release": "N/A"},
                {"repo": "b/carried", "stars": 20, "forks": 2, "issues": 1,
                 "pushed": self.m.beijing_date(-1), "release": "N/A"}],
            "prev": [{"repo": "a/ok", "stars": 8}, {"repo": "b/carried", "stars": 20}],
            "errors": []}))
        self.m.SECURITY_CONFIG.write_text(json.dumps({"projects": [
            {"name": "OK", "repo": "a/ok", "url": "u1", "description": ""},
            {"name": "Carried", "repo": "b/carried", "url": "u2", "description": ""}]}))

    def _run(self, fail_b):
        real = self.m.http_get_json

        def fake(url):
            if "b/carried" in url and fail_b:
                return None
            return {"stargazers_count": 11, "forks_count": 1, "open_issues_count": 0,
                    "pushed_at": "2026-12-16T00:00:00Z"}
        with mock.patch.object(self.m, "http_get_json", side_effect=fake):
            return self.m.fetch_security(force=True)

    def test_partial_failure_carries_forward(self):
        """b/carried 拉取失败 → 沿用上期数据，绝不出现在 errors-only 的蒸发现场。"""
        state = self._run(fail_b=True)
        repos = {c["repo"] for c in state["current"]}
        self.assertIn("b/carried", repos)
        self.assertIn("a/ok", repos)
        self.assertEqual(len(state["current"]), 2)

    def test_success_updates(self):
        state = self._run(fail_b=False)
        self.assertEqual(len(state["current"]), 2)
        self.assertEqual(state["errors"], [])


class TestSitemap(Base):
    XML = """<urlset>
      <url><loc>https://x.com/skills/aaa</loc><lastmod>2026-12-01</lastmod></url>
      <url><loc>https://x.com/docs/guide</loc><lastmod>2026-12-10</lastmod></url>
      <url><loc>https://x.com/skills/bbb</loc><lastmod>2026-12-05</lastmod></url>
    </urlset>"""

    def test_parse_filter_sort(self):
        items = self.m._parse_sitemap(self.XML, filter_sub="/skills/", limit=1)
        self.assertEqual(len(items), 1)
        self.assertIn("bbb", items[0]["u"])

    def test_diff_only_new(self):
        """增量语义：首跑播种，二跑无新增则空。"""
        cache = self.m.CACHE_DIR / "sm.json"
        self.m.CACHE_DIR.mkdir(parents=True, exist_ok=True)

        def fetch(url, timeout=4):
            r = mock.Mock(returncode=0, stdout=self.XML)
            return r
        with mock.patch.object(self.m, "subprocess") as sp:
            sp.run.returncode = 0
            sp.run.return_value = mock.Mock(returncode=0, stdout=self.XML)
            first = self.m.cached_sitemap("u", "sm.json", ttl=999999, filter_sub="/skills/")
            b = json.loads((self.m.CACHE_DIR / "sm.json").read_text())
            b["fetched_at"] = 0  # 过期 → 触发真实 diff（无新增 → 空）
            (self.m.CACHE_DIR / "sm.json").write_text(json.dumps(b))
            second = self.m.cached_sitemap("u", "sm.json", ttl=999999, filter_sub="/skills/")
        self.assertEqual(len(first), 2)
        self.assertEqual(second, [])


class TestHousekeep(Base):
    def test_prunes_stale_story(self):
        old = self.archive / "story-dead.html"
        old.write_text("x")
        past = time.time() - 15 * 86400
        os.utime(old, (past, past))
        self.m.housekeep()
        self.assertFalse(old.exists())


class TestStringUtils(Base):
    def test_sb_clean_pipe(self):
        self.assertEqual(self.m.sb_clean("a | b"), "a ／ b")

    def test_vtuple(self):
        self.assertGreater(self.m._vtuple("1.10.0"), self.m._vtuple("1.9.9"))
        self.assertGreater(self.m._vtuple("2.0.0"), self.m._vtuple("1.9.9"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
