"""Unit tests for sources.json and scripts/common.py."""

from __future__ import annotations

from datetime import datetime, timezone
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import common  # noqa: E402


class TestCommon(unittest.TestCase):
    def test_load_seen_migrates_legacy_v1_and_handles_corrupt_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)

            # 1. Missing file returns clean v2 structure
            missing = tmp_path / "missing.json"
            state_missing = common.load_seen_state(str(missing))
            self.assertEqual(
                state_missing,
                {"schema_version": 2, "news_items": {}, "trending_repos": {}},
            )

            # 2. Legacy v1 {"items": {...}} migrates cleanly without crashing
            legacy_file = tmp_path / "legacy.json"
            legacy_payload = {
                "items": {
                    "old-item-1": {
                        "date": "2026-11-15",
                        "title": "Legacy Wool Item",
                        "url": "https://example.com/old-item/?utm_source=test",
                    },
                    "broken-entry": "not-a-dict",
                }
            }
            legacy_file.write_text(json.dumps(legacy_payload), encoding="utf-8")
            state_v2 = common.load_seen_state(str(legacy_file))
            self.assertEqual(state_v2["schema_version"], 2)
            self.assertIsInstance(state_v2["news_items"], dict)
            self.assertIsInstance(state_v2["trending_repos"], dict)
            self.assertNotIn("items", state_v2)

            # 3. Corrupt JSON file returns clean v2 structure without crashing
            corrupt_file = tmp_path / "corrupt.json"
            corrupt_file.write_text("{not valid json!!!", encoding="utf-8")
            state_corrupt = common.load_seen_state(str(corrupt_file))
            self.assertEqual(
                state_corrupt,
                {"schema_version": 2, "news_items": {}, "trending_repos": {}},
            )

            # 4. Non-dict JSON root returns clean v2 structure
            list_file = tmp_path / "list.json"
            list_file.write_text("[1, 2, 3]", encoding="utf-8")
            state_list = common.load_seen_state(str(list_file))
            self.assertEqual(
                state_list,
                {"schema_version": 2, "news_items": {}, "trending_repos": {}},
            )

    def test_save_seen_state_atomic_roundtrip(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            state_path = Path(tmpdir) / "nested" / "seen.json"
            payload = {
                "schema_version": 2,
                "news_items": {
                    "abc123": {
                        "date": "2026-11-26",
                        "title": "OpenAI 新发布",
                        "url": "https://openai.com/news/test",
                    }
                },
                "trending_repos": {
                    "owner/repo": {
                        "last_date": "2026-11-26",
                        "title": "很火的 AI 工具",
                        "count": 1,
                    }
                },
            }
            common.save_seen_state(str(state_path), payload)
            self.assertTrue(state_path.exists())
            reloaded = common.load_seen_state(str(state_path))
            self.assertEqual(reloaded, payload)
            # Ensure no leftover temp files remain
            leftovers = list(state_path.parent.glob("*.tmp"))
            self.assertEqual(leftovers, [])

    def test_normalize_url_strips_utm_and_trailing_slash(self) -> None:
        raw = (
            "  HTTPS://Example.COM:443/news/ai-post/"
            "?utm_source=rss&id=42&utm_medium=social&UTM_CAMPAIGN=daily#section-2  "
        )
        normalized = common.normalize_url(raw)
        self.assertEqual(normalized, "https://example.com/news/ai-post?id=42")

        self.assertEqual(
            common.normalize_url("https://openai.com/"),
            "https://openai.com",
        )
        self.assertEqual(common.normalize_url(""), "")

    def test_strip_html_cleans_tags_entities_and_truncates(self) -> None:
        raw = (
            "<div><style>.x{color:red}</style>"
            "<script>alert('bad')</script>"
            "<p>Hello &amp; <b>AI &quot;World&quot;</b>!</p>"
            "<p>Second&nbsp;&nbsp;line   with   extra spaces.</p></div>"
        )
        cleaned = common.strip_html(raw, max_len=320)
        self.assertEqual(cleaned, 'Hello & AI "World"! Second line with extra spaces.')
        self.assertNotIn("alert", cleaned)
        self.assertNotIn("color:red", cleaned)

        truncated = common.strip_html(raw, max_len=20)
        self.assertLessEqual(len(truncated), 20)
        self.assertTrue(truncated.endswith("…"))

    def test_parse_pub_date_supports_rfc2822_and_iso8601(self) -> None:
        dt_rss = common.parse_pub_date("Thu, 26 Nov 2026 01:08:42 GMT")
        self.assertEqual(
            dt_rss,
            datetime(2026, 11, 26, 1, 8, 42, tzinfo=timezone.utc),
        )
        self.assertEqual(dt_rss.tzinfo, timezone.utc)

        dt_atom = common.parse_pub_date("2026-11-26T08:00:00Z")
        self.assertEqual(
            dt_atom,
            datetime(2026, 11, 26, 8, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(dt_atom.tzinfo, timezone.utc)

        dt_offset = common.parse_pub_date("2026-11-26T16:00:00+08:00")
        self.assertEqual(
            dt_offset,
            datetime(2026, 11, 26, 8, 0, 0, tzinfo=timezone.utc),
        )

        self.assertIsNone(common.parse_pub_date("not-a-date"))
        self.assertIsNone(common.parse_pub_date(""))

    def test_cn_date_with_weekday(self) -> None:
        self.assertEqual(
            common.cn_date_with_weekday("2026-11-26"),
            "2026年11月26日 · 周四",
        )
        self.assertEqual(
            common.cn_date_with_weekday("2026-01-05"),
            "2026年1月5日 · 周一",
        )

    def test_title_fingerprint_and_similarity(self) -> None:
        fp1 = common.title_fingerprint("OpenAI 发布 GPT-5 模型！")
        fp2 = common.title_fingerprint("openai发布gpt5模型")
        self.assertEqual(fp1, fp2)

        self.assertTrue(
            common.is_similar_title(
                "OpenAI 正式发布 GPT-5 推理模型",
                ["OpenAI 正式发布 GPT-5 推理新模型", "完全不相关的另一条新闻"],
                threshold=0.72,
            )
        )
        self.assertFalse(
            common.is_similar_title(
                "Google 开源新一代视觉模型",
                ["OpenAI 正式发布 GPT-5 推理新模型"],
                threshold=0.72,
            )
        )

    def test_fetch_text_retries_with_backoff_and_sets_user_agent(self) -> None:
        class FakeResponse(io.BytesIO):
            def __init__(self, body: bytes) -> None:
                super().__init__(body)
                self.headers = mock.Mock()
                self.headers.get.return_value = ""
                self.headers.get_content_charset.return_value = "utf-8"

            def __enter__(self) -> "FakeResponse":
                return self

            def __exit__(self, exc_type, exc, tb) -> None:
                self.close()

        captured_requests = []

        def fake_urlopen(req, timeout=15):
            captured_requests.append((req, timeout))
            if len(captured_requests) < 2:
                raise urllib.error.URLError("temporary failure")
            return FakeResponse("你好 AI".encode("utf-8"))

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch(
            "time.sleep"
        ) as mock_sleep:
            text = common.fetch_text(
                "https://example.com/feed.xml",
                timeout=10,
                retries=2,
                headers={"Accept": "application/xml"},
            )

        self.assertEqual(text, "你好 AI")
        self.assertEqual(len(captured_requests), 2)
        req, timeout = captured_requests[0]
        self.assertEqual(timeout, 10)
        self.assertTrue(req.get_header("User-agent"))
        self.assertEqual(req.get_header("Accept"), "application/xml")
        mock_sleep.assert_called_once()

    def test_sources_json_valid_and_has_required_sections(self) -> None:
        sources_path = ROOT_DIR / "sources.json"
        self.assertTrue(sources_path.exists(), "sources.json must exist at repo root")

        cfg = common.load_sources_config(str(sources_path))
        self.assertIn("news_sources", cfg)
        self.assertIn("github_trending", cfg)

        news_sources = cfg["news_sources"]
        self.assertIsInstance(news_sources, list)
        enabled_sources = [s for s in news_sources if s.get("enabled") is True]
        self.assertGreaterEqual(len(enabled_sources), 8)

        by_id = {s["id"]: s for s in news_sources}
        self.assertIn("juya", by_id)
        self.assertEqual(by_id["juya"]["type"], "juya_issue")
        self.assertEqual(by_id["juya"]["url"], "https://daily.juya.uk/rss.xml")
        self.assertEqual(by_id["juya"]["quota"], 10)
        self.assertEqual(by_id["juya"]["priority"], 1)

        # Verify expected keyword-filtered general feeds
        self.assertIn("hn_front", by_id)
        self.assertTrue(by_id["hn_front"].get("ai_keywords_only"))
        self.assertIn("sspai", by_id)
        self.assertTrue(by_id["sspai"].get("ai_keywords_only"))

        # Verify github_trending section
        gh = cfg["github_trending"]
        self.assertIsInstance(gh, dict)
        self.assertEqual(gh["url"], "https://github.com/trending?since=daily")
        self.assertEqual(gh["max_readme_fetch"], 12)
        self.assertEqual(gh["readme_max_chars"], 1000)
        self.assertEqual(gh["cooldown_days"], 7)
        self.assertTrue(gh["fallback_search"])

    def test_load_sources_config_rejects_invalid_structure(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            bad_path = Path(tmpdir) / "bad_sources.json"
            bad_path.write_text(json.dumps({"only_one": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                common.load_sources_config(str(bad_path))


if __name__ == "__main__":
    unittest.main()
