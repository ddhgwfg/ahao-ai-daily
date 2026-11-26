"""Unit tests for sources.json and scripts/common.py."""

from __future__ import annotations

from datetime import datetime, timezone
import gzip
import hashlib
import http.client
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock
import urllib.error
import zlib

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import common  # noqa: E402


class _FakeResponse(io.BytesIO):
    def __init__(
        self,
        body: bytes,
        *,
        content_encoding: str = "",
        charset: str | None = "utf-8",
    ) -> None:
        super().__init__(body)
        self.headers = mock.Mock()
        self.headers.get.side_effect = (
            lambda name, default=None: content_encoding
            if name.lower() == "content-encoding"
            else default
        )
        self.headers.get_content_charset.return_value = charset

    def __enter__(self) -> "_FakeResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class TestCommon(unittest.TestCase):
    def test_load_seen_migrates_legacy_v1_and_handles_corrupt_json(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            empty_v2 = {"schema_version": 2, "news_items": {}, "trending_repos": {}}

            # 1. Missing file returns clean v2 structure
            missing = tmp_path / "missing.json"
            self.assertEqual(common.load_seen_state(str(missing)), empty_v2)

            # 2. 0-byte empty file and whitespace-only file return clean v2 structure
            zero_byte = tmp_path / "empty.json"
            zero_byte.write_bytes(b"")
            self.assertEqual(common.load_seen_state(str(zero_byte)), empty_v2)

            whitespace_file = tmp_path / "whitespace.json"
            whitespace_file.write_text("   \n\t  \n", encoding="utf-8")
            self.assertEqual(common.load_seen_state(str(whitespace_file)), empty_v2)

            # 3. Legacy v1 {"items": {...}} migrates cleanly with normalized SHA1 key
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
            self.assertNotIn("items", state_v2)
            self.assertEqual(state_v2["trending_repos"], {})
            self.assertEqual(len(state_v2["news_items"]), 1)

            expected_url = "https://example.com/old-item"
            expected_key = hashlib.sha1(expected_url.encode("utf-8")).hexdigest()
            self.assertIn(expected_key, state_v2["news_items"])
            self.assertNotIn("broken-entry", state_v2["news_items"])
            self.assertEqual(
                state_v2["news_items"][expected_key],
                {
                    "date": "2026-11-15",
                    "title": "Legacy Wool Item",
                    "url": expected_url,
                },
            )

            # 4. Corrupt JSON file returns clean v2 structure without crashing
            corrupt_file = tmp_path / "corrupt.json"
            corrupt_file.write_text("{not valid json!!!", encoding="utf-8")
            self.assertEqual(common.load_seen_state(str(corrupt_file)), empty_v2)

            # 5. Non-dict JSON root returns clean v2 structure
            list_file = tmp_path / "list.json"
            list_file.write_text("[1, 2, 3]", encoding="utf-8")
            self.assertEqual(common.load_seen_state(str(list_file)), empty_v2)

    def test_load_seen_v1_migration_keeps_newer_date_on_collision(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            legacy_file = Path(tmpdir) / "legacy_dup.json"
            legacy_payload = {
                "items": {
                    "newer-first": {
                        "date": "2026-11-20",
                        "title": "Newer Title",
                        "url": "https://example.com/post/?utm_source=a",
                    },
                    "older-second": {
                        "date": "2026-11-10",
                        "title": "Older Title",
                        "url": "https://example.com/post?utm_medium=b",
                    },
                    "newest-third": {
                        "date": "2026-11-25",
                        "title": "Newest Title",
                        "url": "https://EXAMPLE.COM/post/",
                    },
                }
            }
            legacy_file.write_text(json.dumps(legacy_payload), encoding="utf-8")
            state = common.load_seen_state(str(legacy_file))
            self.assertEqual(len(state["news_items"]), 1)
            expected_key = hashlib.sha1(b"https://example.com/post").hexdigest()
            self.assertEqual(state["news_items"][expected_key]["date"], "2026-11-25")
            self.assertEqual(state["news_items"][expected_key]["title"], "Newest Title")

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
            leftovers = list(state_path.parent.glob("*.tmp"))
            self.assertEqual(leftovers, [])

    def test_normalize_url_strips_utm_and_trailing_slash(self) -> None:
        raw = (
            "  HTTPS://Example.COM:443/news/ai-post/"
            "?utm_source=rss&id=42&utm_medium=social&UTM_CAMPAIGN=daily#section-2  "
        )
        normalized = common.normalize_url(raw)
        self.assertEqual(normalized, "https://example.com/news/ai-post?id=42")

        # Query parameter order should normalize identically
        self.assertEqual(
            common.normalize_url("https://example.com/s?b=2&a=1&utm_id=9"),
            common.normalize_url("https://example.com/s/?a=1&b=2"),
        )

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

        # Plain-text angle-bracket comparisons must survive while real HTML tags are stripped
        comparison = "<p>latency < 10ms, accuracy > 95% &amp; <b>fast</b></p>"
        self.assertEqual(
            common.strip_html(comparison, max_len=320),
            "latency < 10ms, accuracy > 95% & fast",
        )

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
        captured_requests = []

        def fake_urlopen(req, timeout=15):
            captured_requests.append((req, timeout))
            if len(captured_requests) < 2:
                raise urllib.error.URLError("temporary failure")
            return _FakeResponse("你好 AI".encode("utf-8"))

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

    def test_fetch_text_rejects_non_http_schemes(self) -> None:
        with mock.patch("urllib.request.urlopen") as mock_urlopen:
            for bad_url in ("file:///etc/passwd", "ftp://example.com/a", "javascript:alert(1)", ""):
                with self.assertRaises(ValueError):
                    common.fetch_text(bad_url)
            mock_urlopen.assert_not_called()

    def test_fetch_text_does_not_retry_http_404(self) -> None:
        def fake_urlopen(req, timeout=15):
            raise urllib.error.HTTPError(
                req.full_url, 404, "Not Found", hdrs=None, fp=io.BytesIO(b"not found")
            )

        with mock.patch(
            "urllib.request.urlopen", side_effect=fake_urlopen
        ) as mock_urlopen, mock.patch("time.sleep") as mock_sleep:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                common.fetch_text("https://example.com/missing", retries=2)
            self.assertEqual(ctx.exception.code, 404)
            ctx.exception.close()
            self.assertEqual(mock_urlopen.call_count, 1)
            mock_sleep.assert_not_called()

    def test_fetch_text_retries_incomplete_read(self) -> None:
        attempts = 0

        def fake_urlopen(req, timeout=15):
            nonlocal attempts
            attempts += 1
            if attempts == 1:
                raise http.client.IncompleteRead(b"partial")
            return _FakeResponse(b"recovered payload")

        with mock.patch("urllib.request.urlopen", side_effect=fake_urlopen), mock.patch(
            "time.sleep"
        ) as mock_sleep:
            result = common.fetch_text("https://example.com/rss.xml", retries=2)

        self.assertEqual(result, "recovered payload")
        self.assertEqual(attempts, 2)
        mock_sleep.assert_called_once()

    def test_fetch_text_decompresses_gzip_and_retries_corrupt_gzip(self) -> None:
        compressed = gzip.compress("压缩后的 AI 日报".encode("utf-8"))
        with mock.patch(
            "urllib.request.urlopen",
            return_value=_FakeResponse(compressed, content_encoding="gzip"),
        ):
            self.assertEqual(
                common.fetch_text("https://example.com/gzipped.xml"),
                "压缩后的 AI 日报",
            )

        # Truncated/corrupt gzip stream (starts with gzip magic bytes) must retry and raise, not return garbled bytes
        corrupt_gzip = compressed[:10]
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=lambda req, timeout=15: _FakeResponse(
                corrupt_gzip, content_encoding="gzip"
            ),
        ) as mock_urlopen, mock.patch("time.sleep") as mock_sleep:
            with self.assertRaises((OSError, EOFError, zlib.error)):
                common.fetch_text("https://example.com/corrupt.xml", retries=1)
            self.assertEqual(mock_urlopen.call_count, 2)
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
            tmp_path = Path(tmpdir)

            # Missing top-level sections
            bad_path = tmp_path / "bad_sources.json"
            bad_path.write_text(json.dumps({"only_one": []}), encoding="utf-8")
            with self.assertRaises(ValueError):
                common.load_sources_config(str(bad_path))

            # Missing required source fields
            missing_field = tmp_path / "missing_field.json"
            missing_field.write_text(
                json.dumps(
                    {
                        "news_sources": [{"id": "s1", "url": "https://example.com"}],
                        "github_trending": {"url": "https://github.com/trending"},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                common.load_sources_config(str(missing_field))

            # Duplicate source IDs
            dup_id = tmp_path / "dup_id.json"
            dup_id.write_text(
                json.dumps(
                    {
                        "news_sources": [
                            {"id": "dup", "url": "https://a.com/rss", "type": "rss"},
                            {"id": "dup", "url": "https://b.com/rss", "type": "rss"},
                        ],
                        "github_trending": {"url": "https://github.com/trending"},
                    }
                ),
                encoding="utf-8",
            )
            with self.assertRaises(ValueError):
                common.load_sources_config(str(dup_id))


if __name__ == "__main__":
    unittest.main()
