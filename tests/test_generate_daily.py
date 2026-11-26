"""Unit tests for scripts/generate_daily.py and prompt.template.md."""

from __future__ import annotations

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


VALID_SUMMARY = (
    "这是一个面向普通人的大白话测试总结，用三到四句话把核心变化、为什么值得关注、"
    "以及普通人怎么零门槛上手体验全部讲清楚，字数稳稳落在九十到一百六十字的舒适区间里。"
)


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
    summary: str = VALID_SUMMARY,
    intro: str = "今天重点看大模型推理提速与本地开源 AI 助手爆火。",
) -> dict:
    return {
        "intro": intro,
        "ai_news": [
            {
                "id": nid,
                "title": f"中文短标题 {nid}",
                "summary": summary,
                "tag": "新模型",
            }
            for nid in news_ids
        ],
        "github_trending": [
            {
                "id": gid,
                "title": f"热榜解读 {gid}",
                "summary": summary,
                "usefulness": "普通人可直接用",
            }
            for gid in trending_ids
        ],
    }


class _FakeHTTPResponse(io.BytesIO):
    def __init__(self, body: bytes) -> None:
        super().__init__(body)
        self.headers = mock.Mock()
        self.headers.get.return_value = ""
        self.headers.get_content_charset.return_value = "utf-8"

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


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
                    "summary": VALID_SUMMARY,
                    "tag": "新模型",
                    "url": "https://evil.fake/hallucinated-url",
                    "source": "Fake Source",
                    "published_at": "1999-01-01T00:00:00Z",
                },
                {
                    "id": "N99",
                    "title": "编造的不存在新闻",
                    "summary": VALID_SUMMARY,
                    "tag": "行业",
                    "url": "https://evil.fake/n99",
                },
                {
                    "id": "N1",
                    "title": "重复的 N1",
                    "summary": VALID_SUMMARY,
                    "tag": "新模型",
                },
                *[
                    {
                        "id": f"N{i}",
                        "title": f"新闻标题 {i}",
                        "summary": VALID_SUMMARY,
                        "tag": "产品",
                    }
                    for i in range(2, 7)
                ],
            ],
            "github_trending": [
                {
                    "id": "G1",
                    "title": "热榜项目 1",
                    "summary": VALID_SUMMARY,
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
                    "summary": VALID_SUMMARY,
                    "usefulness": "普通人可直接用",
                },
                {
                    "id": "G99",
                    "title": "编造的 G99",
                    "summary": VALID_SUMMARY,
                    "usefulness": "偏开发者了解趋势",
                },
                *[
                    {
                        "id": f"G{i}",
                        "title": f"热榜项目 {i}",
                        "summary": VALID_SUMMARY,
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
            {"news": {"candidate_count": 8}, "trending": {"mode": "trending"}, "model": "deepseek-chat", "attempts": 1},
        )

        self.assertEqual(errors, [])
        self.assertIsNotNone(doc)
        assert doc is not None
        self.assertEqual(doc["date"], "2026-11-26")
        self.assertEqual(doc["date_cn"], "2026年11月26日 · 周四")
        self.assertEqual([item["id"] for item in doc["ai_news"]], ["N1", "N2", "N3", "N4", "N5", "N6"])
        self.assertEqual([item["id"] for item in doc["github_trending"]], ["G1", "G2", "G3", "G4"])

        first_news = doc["ai_news"][0]
        self.assertEqual(first_news["url"], "https://news.example.com/article-1")
        self.assertEqual(first_news["source"], "Source 1")
        self.assertEqual(first_news["published_at"], "2026-11-26T01:00:00Z")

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
        self.assertEqual([item["id"] for item in doc["ai_news"]], ["N1", "N3", "N4", "N5", "N6"])

    def test_hydrate_handles_markdown_code_fenced_json(self) -> None:
        news_cands = _make_news_candidates(8)
        trending_cands = _make_trending_candidates(6)
        payload = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
        )
        fenced = f"```json\n{json.dumps(payload, ensure_ascii=False)}\n```"

        doc, errors = generate_daily.hydrate_and_validate(
            fenced, news_cands, trending_cands, "2026-11-26", {}
        )
        self.assertEqual(errors, [])
        self.assertIsNotNone(doc)

    def test_hydrate_validates_summary_length_and_counts(self) -> None:
        news_cands = _make_news_candidates(10)
        trending_cands = _make_trending_candidates(8)

        # 1. Total below 8 in normal mode
        too_few = _make_model_payload(["N1", "N2", "N3", "N4"], ["G1", "G2", "G3"])
        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(too_few, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertIsNone(doc)
        self.assertTrue(errors)

        # 2. Summary too short (< 45 chars)
        short_summary = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
            summary="太短了，只有十几个字。",
        )
        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(short_summary, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertIsNone(doc)
        self.assertTrue(any("summary" in err or "字" in err for err in errors))

        # 3. Summary too long (> 280 chars)
        long_summary = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
            summary="超长总结" * 80,
        )
        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(long_summary, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertIsNone(doc)
        self.assertTrue(errors)

        # 4. Empty title
        empty_title = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
        )
        empty_title["ai_news"][0]["title"] = "   "
        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(empty_title, ensure_ascii=False),
            news_cands,
            trending_cands,
            "2026-11-26",
            {},
        )
        self.assertIsNone(doc)
        self.assertTrue(errors)

    def test_hydrate_allows_single_section_degraded_mode(self) -> None:
        news_cands = _make_news_candidates(6)
        payload = _make_model_payload(["N1", "N2", "N3", "N4", "N5"], [])

        doc, errors = generate_daily.hydrate_and_validate(
            json.dumps(payload, ensure_ascii=False),
            news_cands,
            [],
            "2026-11-26",
            {"news": {"candidate_count": 6}, "trending": {"mode": "empty", "candidate_count": 0}},
        )
        self.assertEqual(errors, [])
        self.assertIsNotNone(doc)
        assert doc is not None
        self.assertEqual(len(doc["ai_news"]), 5)
        self.assertEqual(doc["github_trending"], [])
        self.assertEqual(len(doc["warnings"]), 1)
        self.assertIn("GitHub", doc["warnings"][0])

        # Reverse scarce degraded mode: news empty, only 2 trending candidates available
        scarce_trending = _make_trending_candidates(2)
        payload_scarce = _make_model_payload([], ["G1", "G2"])
        doc2, errors2 = generate_daily.hydrate_and_validate(
            json.dumps(payload_scarce, ensure_ascii=False),
            [],
            scarce_trending,
            "2026-11-26",
            {},
        )
        self.assertEqual(errors2, [])
        self.assertIsNotNone(doc2)
        assert doc2 is not None
        self.assertEqual(len(doc2["github_trending"]), 2)
        self.assertEqual(len(doc2["warnings"]), 1)

    def test_call_deepseek_api_validates_scheme_and_closes_http_error(self) -> None:
        with self.assertRaises(ValueError):
            generate_daily.call_deepseek_api(
                [{"role": "user", "content": "hi"}],
                api_key="sk-test",
                base_url="file:///etc/passwd",
            )

        fenced_body = json.dumps(
            {
                "choices": [
                    {
                        "message": {
                            "content": '```json\n{"intro": "ok"}\n```',
                        }
                    }
                ]
            }
        ).encode("utf-8")

        captured_req: dict[str, object] = {}

        def _fake_urlopen(req, timeout=120):
            captured_req["url"] = req.full_url
            captured_req["auth"] = req.get_header("Authorization")
            captured_req["body"] = json.loads(req.data.decode("utf-8"))
            captured_req["timeout"] = timeout
            return _FakeHTTPResponse(fenced_body)

        with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            result = generate_daily.call_deepseek_api(
                [{"role": "user", "content": "hello"}],
                api_key="sk-secret",
                model="deepseek-chat",
                base_url="https://api.deepseek.com/chat/completions",
                timeout=30,
            )

        self.assertEqual(result, '{"intro": "ok"}')
        self.assertEqual(captured_req["auth"], "Bearer sk-secret")
        self.assertEqual(captured_req["body"]["response_format"], {"type": "json_object"})
        self.assertEqual(captured_req["body"]["temperature"], 0.3)

        # Verify HTTPError is closed cleanly
        fp = io.BytesIO(b'{"error": "rate limit"}')
        http_err = urllib.error.HTTPError(
            "https://api.deepseek.com/chat/completions",
            429,
            "Too Many Requests",
            hdrs=None,
            fp=fp,
        )
        with mock.patch("urllib.request.urlopen", side_effect=http_err):
            with self.assertRaises(RuntimeError):
                generate_daily.call_deepseek_api(
                    [{"role": "user", "content": "hello"}],
                    api_key="sk-secret",
                )
        self.assertTrue(fp.closed)

    def test_retry_loop_passes_validation_errors_back_to_model(self) -> None:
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
            trending_path.write_text(json.dumps(trending_cands, ensure_ascii=False), encoding="utf-8")
            news_meta_path.write_text(json.dumps({"ok_sources": ["juya"], "failed_sources": []}), encoding="utf-8")
            trending_meta_path.write_text(json.dumps({"mode": "trending", "candidate_count": 6}), encoding="utf-8")
            state_path.write_text(json.dumps({"schema_version": 2, "news_items": {}, "trending_repos": {}}), encoding="utf-8")

            env_patch = {
                "DEEPSEEK_API_KEY": "sk-unit-test",
                "DEEPSEEK_MODEL": "deepseek-chat",
                "DEEPSEEK_BASE_URL": "https://api.deepseek.com/chat/completions",
            }
            with mock.patch.dict(os.environ, env_patch, clear=False):
                with mock.patch.object(generate_daily, "call_deepseek_api", side_effect=_fake_call):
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
            # Second call should include feedback turn describing the JSON validation failure
            feedback_messages = seen_calls[1]
            self.assertGreater(len(feedback_messages), len(seen_calls[0]))
            self.assertIn("JSON", feedback_messages[-1]["content"])

            self.assertTrue(out_json.exists())
            self.assertTrue(out_md.exists())
            saved_doc = json.loads(out_json.read_text(encoding="utf-8"))
            self.assertEqual(saved_doc["meta"]["attempts"], 2)
            self.assertEqual(len(saved_doc["ai_news"]), 6)
            self.assertEqual(len(saved_doc["github_trending"]), 4)

    def test_render_markdown_format(self) -> None:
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
                    "url": "https://openai.com/news/test-model",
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
        self.assertIn("https://openai.com/news/test-model", md)
        self.assertIn("acme/smart-notes", md)
        self.assertIn("https://github.com/acme/smart-notes", md)
        self.assertIn("510", md)
        self.assertIn(VALID_SUMMARY, md)
        self.assertIn("部分资讯源今日临时超时", md)

    def test_build_messages_includes_candidates_date_and_seen_context(self) -> None:
        news_cands = _make_news_candidates(2)
        trending_cands = _make_trending_candidates(2)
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

    def test_retry_exhaustion_and_api_error_recovery(self) -> None:
        news_cands = _make_news_candidates(8)
        trending_cands = _make_trending_candidates(6)
        valid_payload = _make_model_payload(
            ["N1", "N2", "N3", "N4", "N5", "N6"],
            ["G1", "G2", "G3", "G4"],
        )

        # 1. Transient API error on attempt 1 recovers on attempt 2
        attempts = {"count": 0}

        def _flaky_api(messages, api_key, model="deepseek-chat", base_url="", timeout=120):
            attempts["count"] += 1
            if attempts["count"] == 1:
                raise RuntimeError("transient timeout")
            return json.dumps(valid_payload, ensure_ascii=False)

        with mock.patch.object(generate_daily, "call_deepseek_api", side_effect=_flaky_api):
            doc = generate_daily.generate_daily_briefing(
                date_str="2026-11-26",
                news_candidates=news_cands,
                trending_candidates=trending_cands,
                seen_state={"schema_version": 2, "news_items": {}, "trending_repos": {}},
                template_path=str(ROOT_DIR / "prompt.template.md"),
                api_key="sk-test",
            )
        self.assertEqual(attempts["count"], 2)
        self.assertEqual(doc["meta"]["attempts"], 2)

        # 2. Exhausting all 3 attempts raises RuntimeError
        call_count = {"n": 0}

        def _always_bad(messages, api_key, model="deepseek-chat", base_url="", timeout=120):
            call_count["n"] += 1
            return "not-json"

        with mock.patch.object(generate_daily, "call_deepseek_api", side_effect=_always_bad):
            with self.assertRaises(RuntimeError):
                generate_daily.generate_daily_briefing(
                    date_str="2026-11-26",
                    news_candidates=news_cands,
                    trending_candidates=trending_cands,
                    seen_state={"schema_version": 2, "news_items": {}, "trending_repos": {}},
                    template_path=str(ROOT_DIR / "prompt.template.md"),
                    api_key="sk-test",
                )
        self.assertEqual(call_count["n"], 3)

        # 3. Valid JSON containing triple backticks inside a string value is not corrupted
        json_with_backticks = json.dumps(
            {"intro": "包含 ```code``` 片段的导语"}, ensure_ascii=False
        )
        self.assertEqual(
            generate_daily.strip_json_code_fence(json_with_backticks),
            json_with_backticks,
        )


if __name__ == "__main__":
    unittest.main()
