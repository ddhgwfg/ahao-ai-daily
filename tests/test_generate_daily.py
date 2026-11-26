"""Unit tests for scripts/generate_daily.py and prompt.template.md."""

from __future__ import annotations

import gzip
import http.client
import io
import json
import os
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

import generate_daily  # noqa: E402


VALID_FACTS = (
    "该公司正式发布新一代多模态推理模型，支持文本、图像与音频联合输入，API 定价下调 30%。"
    "官方公布的基准测试中，该模型在工具调用与代码评测中均较上一代提升超过 15 个百分点。"
)
VALID_TAKEAWAY = "普通用户可以直接在网页端免费体验基础版，重度调用 API 的成本也会明显下降。"
VALID_SUMMARY = f"{VALID_FACTS}\n💡 {VALID_TAKEAWAY}"


def _make_news_candidates(count: int = 10) -> list[dict]:
    return [
        {
            "id": f"N{idx}",
            "title": f"Real AI News Headline {idx}",
            "url": f"https://news.example.com/article-{idx}",
            "source": f"Source {idx}",
            "lang": "en",
            "published_at": f"2026-11-26T0{idx % 10}:00:00Z",
            "summary": f"Original RSS summary for news item {idx}.",
        }
        for idx in range(1, count + 1)
    ]


def _make_trending_candidates(count: int = 8) -> list[dict]:
    return [
        {
            "id": f"G{idx}",
            "repo": f"owner{idx}/project-{idx}",
            "url": f"https://github.com/owner{idx}/project-{idx}",
            "description": f"Open source project {idx} description.",
            "language": "Python" if idx % 2 else "TypeScript",
            "total_stars": 1000 * idx,
            "stars_today": 100 * idx,
            "readme_excerpt": f"README excerpt explaining how project {idx} works.",
            "recently_featured": False,
        }
        for idx in range(1, count + 1)
    ]


def _make_model_payload(
    news_ids: list[str],
    trending_ids: list[str],
    *,
    facts: str = VALID_FACTS,
    takeaway: str = VALID_TAKEAWAY,
    tag: str = "新模型",
    usefulness: str = "普通人可直接用",
    intro: str = "今天重点看大模型推理提速与本地开源 AI 助手爆火。",
) -> dict:
    return {
        "intro": intro,
        "ai_news": [
            {
                "id": nid,
                "title": f"中文短标题 {nid}",
                "facts": facts,
                "takeaway": takeaway,
                "tag": tag,
            }
            for nid in news_ids
        ],
        "github_trending": [
            {
                "id": gid,
                "title": f"热榜解读 {gid}",
                "facts": facts,
                "takeaway": takeaway,
                "usefulness": usefulness,
            }
            for gid in trending_ids
        ],
    }


class _FakeHTTPResponse(io.BytesIO):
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

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


class _FakeHeaders:
    def __init__(self, values: dict[str, str], charset: str | None = "utf-8") -> None:
        self._values = {k.lower(): v for k, v in values.items()}
        self._charset = charset

    def get(self, key: str, default: str | None = None) -> str | None:
        return self._values.get(key.lower(), default)

    def get_content_charset(self) -> str | None:
        return self._charset


class TestGenerateDaily(unittest.TestCase):
    def test_hydrate_backfills_real_urls_and_ignores_model_urls(self) -> None:
        news_cands = _make_news_candidates(8)
        trending_cands = _make_trending_candidates(6)

        model_output = {
            "intro": "今日焦点：新模型发布与开源办公助手登顶热榜。",
            "ai_news": [
                {
                    "id": "N1",
                    "title": "模型改写的新闻标题 1",
                    "facts": VALID_FACTS,
                    "takeaway": f"💡 {VALID_TAKEAWAY}",
                    "tag": "新模型",
                    "url": "https://evil.fake/hallucinated-url",
                    "source": "Fake Source",
                    "published_at": "1999-01-01T00:00:00Z",
                },
                {
                    "id": "N99",
                    "title": "编造的不存在新闻",
                    "facts": VALID_FACTS,
                    "takeaway": VALID_TAKEAWAY,
                    "tag": "行业",
                    "url": "https://evil.fake/n99",
                },
                {
                    "id": "N1",
                    "title": "重复的 N1",
                    "facts": VALID_FACTS,
                    "takeaway": VALID_TAKEAWAY,
                    "tag": "新模型",
                },
                *[
                    {
                        "id": f"N{i}",
                        "title": f"新闻标题 {i}",
                        "facts": VALID_FACTS,
                        "takeaway": VALID_TAKEAWAY,
                        "tag": "产品",
                    }
                    for i in range(2, 7)
                ],
            ],
            "github_trending": [
                {
                    "id": "G1",
                    "title": "热榜项目 1",
                    "facts": VALID_FACTS,
                    "takeaway": VALID_TAKEAWAY,
                    "usefulness": "普通人可直接用",
                    "repo": "fake/forged-repo",
                    "url": "https://github.com/fake/forged-repo",
                    "language": "Brainfuck",
                    "total_stars": 9999999,
                    "stars_today": 888888,
                },
                {
                    "id": "G1",
                    "title": "重复的 G1",
                    "facts": VALID_FACTS,
                    "takeaway": VALID_TAKEAWAY,
                    "usefulness": "普通人可直接用",
                },
                {
                    "id": "G99",
                    "title": "编造的 G99",
                    "facts": VALID_FACTS,
                    "takeaway": VALID_TAKEAWAY,
                    "usefulness": "偏开发者了解趋势",
                },
                *[
                    {
                        "id": f"G{i}",
                        "title": f"热榜项目 {i}",
                        "facts": VALID_FACTS,
                        "takeaway": VALID_TAKEAWAY,
                        "usefulness": "偏开发者了解趋势",
                    }
                    for i in range(2, 5)
                ],
            ],
        }

        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(model_output, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {
                "news": {"candidate_count": 8},
                "trending": {"mode": "trending"},
                "model": "deepseek-chat",
                "attempts": 1,
            },
        )

        self.assertEqual(errors, [])
        self.assertIsNotNone(doc)
        assert doc is not None
        self.assertEqual(doc["date"], "2026-11-26")
        self.assertEqual(doc["date_cn"], "2026年11月26日 · 周四")
        self.assertEqual(
            [item["id"] for item in doc["ai_news"]], ["N1", "N2", "N3", "N4", "N5", "N6"]
        )
        self.assertEqual(
            [item["id"] for item in doc["github_trending"]], ["G1", "G2", "G3", "G4"]
        )

        first_news = doc["ai_news"][0]
        self.assertEqual(first_news["url"], "https://news.example.com/article-1")
        self.assertEqual(first_news["source"], "Source 1")
        self.assertEqual(first_news["published_at"], "2026-11-26T01:00:00Z")
        self.assertEqual(first_news["facts"], VALID_FACTS)
        # Leading 💡 in model takeaway is normalized away cleanly
        self.assertEqual(first_news["takeaway"], VALID_TAKEAWAY)
        self.assertEqual(first_news["summary"], f"{VALID_FACTS}\n💡 {VALID_TAKEAWAY}")

        first_repo = doc["github_trending"][0]
        self.assertEqual(first_repo["repo"], "owner1/project-1")
        self.assertEqual(first_repo["url"], "https://github.com/owner1/project-1")
        self.assertEqual(first_repo["language"], "Python")
        self.assertEqual(first_repo["total_stars"], 1000)
        self.assertEqual(first_repo["stars_today"], 100)

    def test_hydrate_dedupes_candidates_sharing_normalized_url(self) -> None:
        news_cands = _make_news_candidates(8)
        news_cands[1]["url"] = "https://NEWS.EXAMPLE.COM/article-1/?utm_source=rss#top"
        trending_cands = _make_trending_candidates(5)

        payload = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
        )
        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(payload, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertEqual(errors, [])
        assert doc is not None
        self.assertEqual(
            [item["id"] for item in doc["ai_news"]], ["N1", "N3", "N4", "N5", "N6"]
        )

    def test_hydrate_rejects_unsafe_urls_bad_slugs_overlong_intro_and_non_dict_entries(
        self,
    ) -> None:
        news_cands = _make_news_candidates(8)
        news_cands[0]["url"] = "javascript:alert(1)"
        news_cands[1]["url"] = "file:///etc/passwd"
        news_cands[2]["url"] = "https://news.example.com/bad url with space"
        trending_cands = _make_trending_candidates(6)
        trending_cands[0]["url"] = ""
        trending_cands[0]["repo"] = "../evil/traversal"

        payload = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6", "N7", "N8"],
            ["G1", "G2", "G3", "G4", "G5"],
        )
        # Inject non-dict items into lists; should be skipped cleanly without crashing
        payload["ai_news"].insert(0, "not-a-dict")  # type: ignore[arg-type]
        payload["github_trending"].insert(0, 12345)  # type: ignore[arg-type]

        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(payload, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertEqual(errors, [])
        assert doc is not None
        self.assertEqual(
            [item["id"] for item in doc["ai_news"]], ["N4", "N5", "N6", "N7", "N8"]
        )
        self.assertEqual(
            [item["id"] for item in doc["github_trending"]], ["G2", "G3", "G4", "G5"]
        )

        # Overlong intro and overlong title are rejected
        bad_lengths = _make_model_payload(
            ["N4", "N5", "N6", "N7", "N8"],
            ["G2", "G3", "G4", "G5"],
            intro="超长导语" * 30,
        )
        bad_lengths["ai_news"][0]["title"] = "超长标题" * 20
        doc2, errors2 = generate_daily.hydrate_and_validate(
            json.dumps(bad_lengths, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertIsNone(doc2)
        self.assertTrue(any("intro" in e for e in errors2))
        self.assertTrue(any("title" in e for e in errors2))

    def test_strip_json_code_fence_multi_fence_prose_and_mixed_case(self) -> None:
        news_cands = _make_news_candidates(8)
        trending_cands = _make_trending_candidates(6)
        payload = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
        )
        raw_json = json.dumps(payload, ensure_ascii=False)

        # 1. Mixed-case ```JSON fence
        fenced_upper = f"```JSON\n{raw_json}\n```"
        doc, errors = generate_daily.hydrate_and_validate(
            fenced_upper, news_cands, trending_cands, "2026-11-26", {}
        )
        self.assertEqual(errors, [])
        self.assertIsNotNone(doc)

        # 2. Multiple fenced blocks where first is non-JSON note and second is valid JSON
        multi_fence = f"说明：\n```text\nhello world\n```\n结果：\n```json {raw_json} ```"
        self.assertEqual(generate_daily.strip_json_code_fence(multi_fence), raw_json)

        # 3. Prose-wrapped JSON without fences
        prose_wrapped = f"好的，下面是整理好的今日日报 JSON：\n{raw_json}\n祝阅读愉快！"
        self.assertEqual(generate_daily.strip_json_code_fence(prose_wrapped), raw_json)

        # 4. Valid JSON containing triple backticks inside a string value is untouched
        json_with_backticks = json.dumps(
            {"intro": "包含 ```code``` 片段的导语"}, ensure_ascii=False
        )
        self.assertEqual(
            generate_daily.strip_json_code_fence(json_with_backticks),
            json_with_backticks,
        )

    def test_hydrate_validates_summary_length_and_counts_with_dropped_id_feedback(
        self,
    ) -> None:
        news_cands = _make_news_candidates(10)
        trending_cands = _make_trending_candidates(8)

        # 1. Total below 8 in normal mode + dropped unknown/dup IDs reported in errors
        too_few = _make_model_payload(["N1", "N2", "N3", "N4", "N99", "N1"], ["G1", "G2", "G3"])
        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(too_few, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertIsNone(doc)
        self.assertTrue(any("N99" in err for err in errors))
        self.assertTrue(any("N1" in err for err in errors))

        # 2. Facts too short (< 35 chars)
        short_facts = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
            facts="太短了，只有十几个字。",
        )
        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(short_facts, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertIsNone(doc)
        self.assertTrue(any("facts" in err for err in errors))

        # 3. Missing takeaway, invalid tag, and invalid usefulness are strictly rejected
        bad_schema = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
            takeaway="",
            tag="随便编的标签",
            usefulness="随便填的程度",
        )
        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(bad_schema, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertIsNone(doc)
        self.assertTrue(any("takeaway" in err for err in errors))
        self.assertTrue(any("tag=" in err for err in errors))
        self.assertTrue(any("usefulness=" in err for err in errors))

        # 4. Facts too long (> 240 chars)
        long_facts = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
            facts="超长客观新闻内容" * 40,
        )
        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(long_facts, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertIsNone(doc)
        self.assertTrue(any("facts" in err for err in errors))

    def test_degraded_boundary_matrix_and_zero_api_calls_when_insufficient(self) -> None:
        # (4, 3): scarce_both, allows headroom (e.g. 3 news + 2 trending = 5)
        n4, t3 = _make_news_candidates(4), _make_trending_candidates(3)
        doc_4_3, err_4_3 = generate_daily.hydrate_and_validate(
            json.dumps(_make_model_payload(["N1", "N2", "N3"], ["G1", "G2"]), ensure_ascii=False),
            n4,
            t3,
            "2026-11-26",
            {},
        )
        self.assertEqual(err_4_3, [])
        assert doc_4_3 is not None
        self.assertEqual(len(doc_4_3["warnings"]), 1)

        # (10, 2): scarce_both, allows 5 news + 1 trending = 6 (never forces 100% of trending)
        n10, t2 = _make_news_candidates(10), _make_trending_candidates(2)
        doc_10_2, err_10_2 = generate_daily.hydrate_and_validate(
            json.dumps(
                _make_model_payload(["N1", "N2", "N3", "N4", "N5"], ["G1"]),
                ensure_ascii=False,
            ),
            n10,
            t2,
            "2026-11-26",
            {},
        )
        self.assertEqual(err_10_2, [])
        assert doc_10_2 is not None
        self.assertEqual(len(doc_10_2["warnings"]), 1)

        # (3, 1): single_news, 3 news + 0 trending passes with GitHub warning
        n3, t1 = _make_news_candidates(3), _make_trending_candidates(1)
        doc_3_1, err_3_1 = generate_daily.hydrate_and_validate(
            json.dumps(_make_model_payload(["N1", "N2", "N3"], []), ensure_ascii=False),
            n3,
            t1,
            "2026-11-26",
            {},
        )
        self.assertEqual(err_3_1, [])
        assert doc_3_1 is not None
        self.assertEqual(len(doc_3_1["warnings"]), 1)
        self.assertIn("GitHub", doc_3_1["warnings"][0])

        # (6, 0) & (0, 2): single-section degraded modes
        doc_6_0, err_6_0 = generate_daily.hydrate_and_validate(
            json.dumps(
                _make_model_payload(["N1", "N2", "N3", "N4", "N5"], []),
                ensure_ascii=False,
            ),
            _make_news_candidates(6),
            [],
            "2026-11-26",
            {},
        )
        self.assertEqual(err_6_0, [])
        assert doc_6_0 is not None
        self.assertEqual(len(doc_6_0["warnings"]), 1)

        doc_0_2, err_0_2 = generate_daily.hydrate_and_validate(
            json.dumps(_make_model_payload([], ["G1", "G2"]), ensure_ascii=False),
            [],
            _make_trending_candidates(2),
            "2026-11-26",
            {},
        )
        self.assertEqual(err_0_2, [])
        assert doc_0_2 is not None
        self.assertEqual(len(doc_0_2["warnings"]), 1)

        # (1, 0) and (0, 0): fail fast BEFORE any DeepSeek API call (0 calls!)
        for news_in, trending_in in (
            (_make_news_candidates(1), []),
            ([], []),
        ):
            with mock.patch.object(generate_daily, "call_deepseek_api") as mock_api:
                with self.assertRaises(RuntimeError):
                    generate_daily.generate_daily_briefing(
                        date_str="2026-11-26",
                        news_candidates=news_in,
                        trending_candidates=trending_in,
                        seen_state={"schema_version": 2, "news_items": {}, "trending_repos": {}},
                        template_path=str(ROOT_DIR / "prompt.template.md"),
                        api_key="sk-test-secret",
                    )
                mock_api.assert_not_called()

    def test_call_deepseek_api_security_redaction_gzip_and_charset_handling(self) -> None:
        # 1. Rejects file:// scheme
        with self.assertRaises(ValueError):
            generate_daily.call_deepseek_api(
                [{"role": "user", "content": "hi"}],
                api_key="sk-test123456",
                base_url="file:///etc/passwd",
            )

        # 2. Gzip-encoded response with unknown charset falls back to utf-8 cleanly
        payload_bytes = json.dumps(
            {"choices": [{"message": {"content": '```json\n{"intro": "ok"}\n```'}}]}
        ).encode("utf-8")
        gz_body = gzip.compress(payload_bytes)
        captured_req: dict[str, object] = {}

        def _fake_urlopen(req, timeout=120):
            captured_req["auth"] = req.get_header("Authorization")
            captured_req["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResponse(
                gz_body,
                content_encoding="gzip",
                charset="x-unknown-bogus-charset",
            )

        with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            result = generate_daily.call_deepseek_api(
                [{"role": "user", "content": "hello"}],
                api_key="sk-secret999999",
                model="deepseek-chat",
                base_url="https://api.deepseek.com/chat/completions",
                timeout=30,
            )
        self.assertEqual(result, '{"intro": "ok"}')
        self.assertEqual(captured_req["auth"], "Bearer sk-secret999999")
        self.assertEqual(captured_req["body"]["response_format"], {"type": "json_object"})
        self.assertEqual(captured_req["body"]["temperature"], 0.3)

        # 3. Corrupt gzip response raises RetryableAPIError
        with mock.patch(
            "urllib.request.urlopen",
            return_value=_FakeHTTPResponse(b"\x1f\x8bcorrupt-gzip", content_encoding="gzip"),
        ):
            with self.assertRaises(generate_daily.RetryableAPIError):
                generate_daily.call_deepseek_api(
                    [{"role": "user", "content": "hello"}],
                    api_key="sk-secret999999",
                )

        # 4. http.client.HTTPException raises RetryableAPIError with secret redacted
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=http.client.RemoteDisconnected(
                "closed with Bearer sk-secret999999"
            ),
        ):
            with self.assertRaises(generate_daily.RetryableAPIError) as ctx:
                generate_daily.call_deepseek_api(
                    [{"role": "user", "content": "hello"}],
                    api_key="sk-secret999999",
                )
        self.assertNotIn("sk-secret999999", str(ctx.exception))

        # 5. 401/403 raises NonRetryableAPIError, closes stream, redacts echoed key
        secret_key = "sk-live-very-secret-key"
        fp_401 = io.BytesIO(
            f'{{"error": "invalid Authorization: Bearer {secret_key}"}}'.encode("utf-8")
        )
        err_401 = urllib.error.HTTPError(
            "https://api.deepseek.com/chat/completions",
            401,
            "Unauthorized",
            hdrs=_FakeHeaders({}),
            fp=fp_401,
        )
        with mock.patch("urllib.request.urlopen", side_effect=err_401):
            with self.assertRaises(generate_daily.NonRetryableAPIError) as ctx401:
                generate_daily.call_deepseek_api(
                    [{"role": "user", "content": "hello"}],
                    api_key=secret_key,
                )
        self.assertTrue(fp_401.closed)
        self.assertNotIn(secret_key, str(ctx401.exception))
        self.assertIn("[REDACTED]", str(ctx401.exception))

        # 6. 429 raises RetryableAPIError with Retry-After parsed and closes stream
        fp_429 = io.BytesIO(gzip.compress(b'{"error": "rate limit sk-anothersecret123"}'))
        err_429 = urllib.error.HTTPError(
            "https://api.deepseek.com/chat/completions",
            429,
            "Too Many Requests",
            hdrs=_FakeHeaders({"Retry-After": "3", "Content-Encoding": "gzip"}),
            fp=fp_429,
        )
        with mock.patch("urllib.request.urlopen", side_effect=err_429):
            with self.assertRaises(generate_daily.RetryableAPIError) as ctx429:
                generate_daily.call_deepseek_api(
                    [{"role": "user", "content": "hello"}],
                    api_key=secret_key,
                )
        self.assertTrue(fp_429.closed)
        self.assertEqual(ctx429.exception.retry_after, 3.0)
        self.assertNotIn("sk-anothersecret123", str(ctx429.exception))

    def test_retry_fail_fast_on_401_and_backoff_on_429_and_500(self) -> None:
        news_cands = _make_news_candidates(8)
        trending_cands = _make_trending_candidates(6)
        valid_payload = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
        )

        # 1. 401/403 NonRetryableAPIError fails fast in 1 attempt with 0 sleep
        with (
            mock.patch.object(
                generate_daily,
                "call_deepseek_api",
                side_effect=generate_daily.NonRetryableAPIError("HTTP 401"),
            ) as mock_api,
            mock.patch("generate_daily.time.sleep") as mock_sleep,
        ):
            with self.assertRaises(generate_daily.NonRetryableAPIError):
                generate_daily.generate_daily_briefing(
                    date_str="2026-11-26",
                    news_candidates=news_cands,
                    trending_candidates=trending_cands,
                    seen_state={"schema_version": 2, "news_items": {}, "trending_repos": {}},
                    template_path=str(ROOT_DIR / "prompt.template.md"),
                    api_key="sk-test",
                )
            self.assertEqual(mock_api.call_count, 1)
            mock_sleep.assert_not_called()

        # 2. 429 (Retry-After=2.5) then 500 (exponential backoff=2.0) then success on attempt 3
        side_effects = [
            generate_daily.RetryableAPIError("HTTP 429", retry_after=2.5),
            generate_daily.RetryableAPIError("HTTP 500"),
            json.dumps(valid_payload, ensure_ascii=False),
        ]
        with (
            mock.patch.object(
                generate_daily, "call_deepseek_api", side_effect=side_effects
            ) as mock_api,
            mock.patch("generate_daily.time.sleep") as mock_sleep,
        ):
            doc = generate_daily.generate_daily_briefing(
                date_str="2026-11-26",
                news_candidates=news_cands,
                trending_candidates=trending_cands,
                seen_state={"schema_version": 2, "news_items": {}, "trending_repos": {}},
                template_path=str(ROOT_DIR / "prompt.template.md"),
                api_key="sk-test",
            )
            self.assertEqual(mock_api.call_count, 3)
            self.assertEqual(doc["meta"]["attempts"], 3)
            self.assertEqual(
                [call.args[0] for call in mock_sleep.call_args_list],
                [2.5, 2.0],
            )

    def test_retry_loop_passes_validation_errors_back_to_model_and_handles_corrupt_meta(
        self,
    ) -> None:
        news_cands = _make_news_candidates(8)
        trending_cands = _make_trending_candidates(6)
        valid_payload = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
        )

        seen_calls: list[list[dict]] = []

        def _fake_call(messages, api_key, model="deepseek-chat", base_url="", timeout=120):
            seen_calls.append(list(messages))
            if len(seen_calls) == 1:
                return "{not valid json"
            return json.dumps(valid_payload, ensure_ascii=False)

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            news_path = tmp / "candidates_news.json"
            trending_path = tmp / "candidates_trending.json"
            news_meta_path = tmp / "source_meta.json"
            trending_meta_path = tmp / "trending_meta.json"
            state_path = tmp / "seen.json"
            out_json = tmp / "briefings" / "2026-11-26.json"
            out_md = tmp / "briefings" / "2026-11-26.md"

            news_path.write_text(json.dumps(news_cands, ensure_ascii=False), encoding="utf-8")
            trending_path.write_text(
                json.dumps(trending_cands, ensure_ascii=False), encoding="utf-8"
            )
            # Corrupt optional meta file should gracefully fall back to {}
            news_meta_path.write_text("{broken meta json", encoding="utf-8")
            trending_meta_path.write_text(
                json.dumps({"mode": "trending", "candidate_count": 6}), encoding="utf-8"
            )
            state_path.write_text(
                json.dumps({"schema_version": 2, "news_items": {}, "trending_repos": {}}),
                encoding="utf-8",
            )

            env_patch = {
                "DEEPSEEK_API_KEY": "sk-unit-test",
                "DEEPSEEK_MODEL": "deepseek-chat",
                "DEEPSEEK_BASE_URL": "https://api.deepseek.com/chat/completions",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with mock.patch.object(
                    generate_daily, "call_deepseek_api", side_effect=_fake_call
                ):
                    exit_code = generate_daily.main(
                        [
                            "--date",
                            "2026-11-26",
                            "--news",
                            str(news_path),
                            "--trending",
                            str(trending_path),
                            "--news-meta",
                            str(news_meta_path),
                            "--trending-meta",
                            str(trending_meta_path),
                            "--state",
                            str(state_path),
                            "--template",
                            str(ROOT_DIR / "prompt.template.md"),
                            "--out-json",
                            str(out_json),
                            "--out-md",
                            str(out_md),
                        ]
                    )

            self.assertEqual(exit_code, 0)
            self.assertEqual(len(seen_calls), 2)
            feedback_messages = seen_calls[1]
            self.assertGreater(len(feedback_messages), len(seen_calls[0]))
            self.assertIn("JSON", feedback_messages[-1]["content"])

            self.assertTrue(out_json.exists())
            self.assertTrue(out_md.exists())
            saved_doc = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved_doc["meta"]["attempts"], 2)
            self.assertEqual(saved_doc["meta"]["news"], {})
            self.assertEqual(len(saved_doc["ai_news"]), 6)
            self.assertEqual(len(saved_doc["github_trending"]), 4)

    def test_render_markdown_format_and_safe_angle_bracket_links(self) -> None:
        daily_doc = {
            "date": "2026-11-26",
            "date_cn": "2026年11月26日 · 周四",
            "intro": "今天重点关注新一代多模态模型与爆火的开源文档工具。",
            "ai_news": [
                {
                    "id": "N1",
                    "title": "新模型推理速度翻倍",
                    "summary": VALID_SUMMARY,
                    "tag": "新模型",
                    "url": "https://en.wikipedia.org/wiki/AI_(test)",
                    "source": "OpenAI News",
                    "published_at": "2026-11-26T08:00:00Z",
                }
            ],
            "github_trending": [
                {
                    "id": "G1",
                    "repo": "acme/smart-notes",
                    "title": "本地开源 AI 笔记助手",
                    "summary": VALID_SUMMARY,
                    "usefulness": "普通人可直接用",
                    "url": "https://github.com/acme/smart-notes",
                    "language": "Python",
                    "total_stars": 4200,
                    "stars_today": 510,
                }
            ],
            "warnings": ["部分资讯源今日临时超时，已使用其余信源汇总。"],
            "meta": {"news": {}, "trending": {}, "model": "deepseek-chat", "attempts": 1},
        }

        md = generate_daily.render_markdown(daily_doc)
        self.assertIn("# 🗞️ 阿浩的AI日报 ｜ 2026年11月26日 · 周四", md)
        self.assertIn("## 一、AI 前沿动态", md)
        self.assertIn("## 二、GitHub 今日热榜", md)
        self.assertIn("新模型推理速度翻倍", md)
        self.assertIn("[查看原文](<https://en.wikipedia.org/wiki/AI_(test)>)", md)
        self.assertIn("acme/smart-notes", md)
        self.assertIn("[访问仓库](<https://github.com/acme/smart-notes>)", md)
        self.assertIn("510", md)
        self.assertIn(VALID_FACTS, md)
        self.assertIn(f"\n\n💡 {VALID_TAKEAWAY}", md)
        self.assertIn("部分资讯源今日临时超时", md)

    def test_build_messages_includes_candidates_date_seen_and_consistent_quota(self) -> None:
        news_cands = _make_news_candidates(4)
        trending_cands = _make_trending_candidates(3)
        seen_state = {
            "schema_version": 2,
            "news_items": {
                "abc": {
                    "date": "2026-11-25",
                    "title": "Yesterday News Title",
                    "url": "https://example.com/old",
                }
            },
            "trending_repos": {
                "old/repo": {"last_date": "2026-11-24", "title": "Old Repo", "count": 1}
            },
        }

        messages = generate_daily.build_messages(
            "2026-11-26",
            news_cands,
            trending_cands,
            seen_state,
            str(ROOT_DIR / "prompt.template.md"),
        )
        self.assertGreaterEqual(len(messages), 2)
        combined = "\n".join(m["content"] for m in messages)
        self.assertIn("2026年11月26日 · 周四", combined)
        self.assertIn("N1", combined)
        self.assertIn("G1", combined)
        self.assertIn("README excerpt explaining how project 1 works.", combined)
        self.assertIn("Yesterday News Title", combined)
        self.assertIn("old/repo", combined)
        # Prompt quota note aligns with _compute_quota_plan(4, 3) -> 3~4 news, 2~3 trending, 5~7 total
        self.assertIn("3~4 条", combined)
        self.assertIn("2~3 条", combined)
        self.assertIn("5~7 条", combined)

    def test_reasoner_model_payload_and_usage_tracking(self) -> None:
        captured_bodies: list[dict] = []
        valid_payload = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
        )

        def _fake_urlopen(req, timeout=120):
            body = json.loads(req.data.decode("utf-8"))
            captured_bodies.append(body)
            resp_obj = {
                "choices": [
                    {"message": {"content": json.dumps(valid_payload, ensure_ascii=False)}}
                ],
                "usage": {
                    "prompt_tokens": 1200,
                    "completion_tokens": 450,
                    "total_tokens": 1650,
                },
            }
            return _FakeHTTPResponse(json.dumps(resp_obj, ensure_ascii=False).encode("utf-8"))

        with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            doc = generate_daily.generate_daily_briefing(
                date_str="2026-11-26",
                news_candidates=_make_news_candidates(8),
                trending_candidates=_make_trending_candidates(6),
                seen_state={"schema_version": 2, "news_items": {}, "trending_repos": {}},
                template_path=str(ROOT_DIR / "prompt.template.md"),
                api_key="sk-test-reasoner",
                model="deepseek-reasoner",
            )

        self.assertEqual(len(captured_bodies), 1)
        self.assertEqual(captured_bodies[0]["model"], "deepseek-reasoner")
        self.assertNotIn("temperature", captured_bodies[0])
        self.assertEqual(captured_bodies[0]["max_tokens"], generate_daily.REASONER_MAX_TOKENS)
        self.assertEqual(
            doc["meta"]["usage"],
            {"prompt_tokens": 1200, "completion_tokens": 450, "total_tokens": 1650},
        )


if __name__ == "__main__":
    unittest.main()
