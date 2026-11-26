"""Unit tests for scripts/push_wechat.py and scripts/update_state.py."""

from __future__ import annotations

import contextlib
import hashlib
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

import common  # noqa: E402
import push_wechat  # noqa: E402
import update_state  # noqa: E402


class _FakeHTTPResponse(io.BytesIO):
    def __init__(self, body: bytes, charset: str | None = "utf-8") -> None:
        super().__init__(body)
        self.headers = mock.Mock()
        self.headers.get.return_value = ""
        self.headers.get_content_charset.return_value = charset

    def __enter__(self) -> "_FakeHTTPResponse":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()


def _sample_daily_doc() -> dict:
    return {
        "date": "2026-11-26",
        "date_cn": "2026年11月26日 · 周四",
        "intro": '今日看点：<script>alert("intro")</script> 模型大升级 & 开源工具爆火',
        "ai_news": [
            {
                "id": "N1",
                "title": 'OpenAI & Friends <script>alert(1)</script> 发布新能力',
                "summary": (
                    '这是一条包含 <b>HTML</b> & "引号" 的大白话总结。'
                    "它用通俗方式解释了新模型为什么值得关注，以及普通人今天就能直接免费上手体验。"
                ),
                "tag": "新模型 & <b>快讯</b>",
                "url": "https://openai.com/news/model-launch?a=1&b=2",
                "source": "OpenAI <Blog>",
                "published_at": "2026-11-26T08:00:00Z",
            },
            {
                "id": "N2",
                "title": "带有危险链接的测试新闻",
                "summary": "这条新闻模拟上游传入了非法 javascript 协议链接，渲染器必须忽略该链接而不是生成可点击跳转。",
                "tag": "安全测试",
                "url": "javascript:alert(1)",
                "source": "BadSource",
                "published_at": "2026-11-26T07:00:00Z",
            },
            {
                "id": "N3",
                "title": "带有本地文件协议的测试新闻",
                "summary": "这条新闻模拟传入了 file 协议链接，同样必须被安全拦截，不能渲染到 href 属性中。",
                "tag": "安全测试",
                "url": "file:///etc/passwd",
                "source": "LocalSource",
                "published_at": "2026-11-26T06:00:00Z",
            },
        ],
        "github_trending": [
            {
                "id": "G1",
                "repo": "openai/codex-cli",
                "title": '命令行里的 AI 编程助手 <img src=x onerror=alert(1)>',
                "summary": (
                    "简单说，它就像在终端里给你配了一个随叫随到的资深程序员搭档。"
                    "今天之所以突然爆火，是因为刚支持本地一键修复常见报错，普通人也能照着提示直接用。"
                ),
                "usefulness": "普通人可直接用",
                "url": "https://github.com/openai/codex-cli",
                "language": "TypeScript & Node",
                "total_stars": 18200,
                "stars_today": 420,
            },
            {
                "id": "G2",
                "repo": "bad/url-repo",
                "title": "带空白非法链接的仓库",
                "summary": "用于验证包含空白字符的畸形链接不会被写入 href，确保生成的卡片链接永远安全可靠。",
                "usefulness": "偏开发者了解趋势",
                "url": "https://github.com/bad/url repo",
                "language": "Python",
                "total_stars": 500,
                "stars_today": 30,
            },
        ],
        "warnings": [
            "今日有 3 个资讯源访问超时，已自动跳过。",
            "今日有 3 个资讯源访问超时，已自动跳过。",
            "提示包含 <script>bad()</script> & 特殊符号。",
        ],
        "meta": {"model": "deepseek-chat", "attempts": 1},
    }


class TestPushWechat(unittest.TestCase):
    def test_build_push_title(self) -> None:
        self.assertEqual(
            push_wechat.build_push_title({"date": "2026-11-26"}),
            "阿浩的AI日报 · 11月26日",
        )
        self.assertEqual(
            push_wechat.build_push_title({"date": "2026-01-05"}),
            "阿浩的AI日报 · 1月5日",
        )
        self.assertEqual(
            push_wechat.build_push_title({"date": "invalid-date"}),
            "阿浩的AI日报",
        )
        self.assertEqual(push_wechat.build_push_title({}), "阿浩的AI日报")

    def test_render_wechat_html_escapes_special_chars_and_includes_cards(self) -> None:
        doc = _sample_daily_doc()
        rendered = push_wechat.render_wechat_html(doc)

        # Header, sections, and card typography
        self.assertIn("🗞️ 阿浩的AI日报", rendered)
        self.assertIn("2026年11月26日 · 周四", rendered)
        self.assertIn("一、AI 前沿动态", rendered)
        self.assertIn("二、GitHub 今日热榜", rendered)
        self.assertIn("#f5f7fa", rendered)
        self.assertIn("line-height: 1.75", rendered.replace("line-height:1.75", "line-height: 1.75"))

        # Strict XSS / HTML escaping
        self.assertNotIn("<script>", rendered.lower())
        self.assertNotIn("<img ", rendered.lower())
        self.assertNotIn("javascript:", rendered.lower())
        self.assertNotIn("file://", rendered.lower())
        self.assertIn("&lt;script&gt;alert(1)&lt;/script&gt;", rendered)
        self.assertIn("OpenAI &amp; Friends", rendered)
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", rendered)
        self.assertIn("OpenAI &lt;Blog&gt;", rendered)
        self.assertIn("TypeScript &amp; Node", rendered)

        # Valid URLs rendered with escaped ampersand and action labels; unsafe URLs omitted
        self.assertIn('href="https://openai.com/news/model-launch?a=1&amp;b=2"', rendered)
        self.assertIn("查看原文 →", rendered)
        self.assertIn("openai.com", rendered)
        self.assertIn('href="https://github.com/openai/codex-cli"', rendered)
        self.assertIn("访问仓库 →", rendered)
        self.assertIn("⭐ 今日 +420", rendered)
        self.assertIn("普通人可直接用", rendered)
        self.assertNotIn("https://github.com/bad/url repo", rendered)

        # Deduplicated warnings rendered once
        self.assertEqual(rendered.count("今日有 3 个资讯源访问超时，已自动跳过。"), 1)
        self.assertIn("提示包含 &lt;script&gt;bad()&lt;/script&gt; &amp; 特殊符号。", rendered)

        # Compact payload guard: a full 12-item briefing must stay well below PushPlus's 20,000-char limit
        full_doc = {
            "date": "2026-11-26",
            "date_cn": "2026年11月26日 · 周四",
            "intro": "今日看点：前沿 AI 新模型发布与 GitHub 开源工具热度齐升。",
            "ai_news": [
                {
                    "id": f"N{i}",
                    "title": f"测试 AI 前沿资讯第 {i} 条标题示例内容",
                    "summary": "这是一条约一百五十字的大白话测试总结，用来验证满载十二条内容时生成的手机卡片 HTML 总字符数远低于 PushPlus 免费版两万字符的硬性上限，确保绝不会因为样式重复触发服务端验证错误。",
                    "tag": "新模型",
                    "url": f"https://example.com/news/{i}",
                    "source": "测试信源",
                }
                for i in range(1, 8)
            ],
            "github_trending": [
                {
                    "id": f"G{i}",
                    "repo": f"owner/repo-{i}",
                    "title": f"测试开源热门项目第 {i} 条标题",
                    "summary": "这是一个用于测试的开源项目大白话解读，讲清楚它是干嘛的、为什么今天突然爆火、以及普通人能不能直接上手体验。",
                    "usefulness": "普通人可直接用",
                    "url": f"https://github.com/owner/repo-{i}",
                    "language": "Python",
                    "total_stars": 12345,
                    "stars_today": 567,
                }
                for i in range(1, 6)
            ],
            "warnings": [],
        }
        self.assertLess(len(push_wechat.render_wechat_html(full_doc)), 15000)

    def test_render_wechat_html_handles_empty_trending_section(self) -> None:
        doc = {
            "date": "2026-11-26",
            "date_cn": "2026年11月26日 · 周四",
            "intro": "今日以 AI 前沿动态为主。",
            "ai_news": [
                {
                    "id": "N1",
                    "title": "单板块降级测试新闻",
                    "summary": "当 GitHub 热榜不可用时，AI 前沿动态仍然照常推送，并给出温和提示。",
                    "tag": "行业",
                    "url": "https://example.com/news/1",
                    "source": "Example",
                }
            ],
            "github_trending": [],
            "warnings": ["今日 GitHub 热榜抓取暂未获取到足够项目，本期以 AI 前沿动态为主。"],
        }
        rendered = push_wechat.render_wechat_html(doc)
        self.assertIn("一、AI 前沿动态", rendered)
        self.assertIn("二、GitHub 今日热榜", rendered)
        self.assertIn("https://example.com/news/1", rendered)
        self.assertIn("今日 GitHub 热榜抓取暂未获取到足够项目，本期以 AI 前沿动态为主。", rendered)

    def test_send_pushplus_success_and_error_redacts_token(self) -> None:
        secret = "pp-super-secret-token-987654"
        captured_request: dict = {}

        def _fake_urlopen(req, timeout=30):
            captured_request["url"] = req.full_url
            captured_request["method"] = req.get_method()
            captured_request["timeout"] = timeout
            captured_request["body"] = json.loads(req.data.decode("utf-8"))
            return _FakeHTTPResponse(
                json.dumps({"code": 200, "msg": "请求成功", "data": "msg-123"}).encode("utf-8")
            )

        with mock.patch("urllib.request.urlopen", side_effect=_fake_urlopen):
            result = push_wechat.send_pushplus(secret, "阿浩的AI日报 · 11月26日", "<div>ok</div>")

        self.assertEqual(result["code"], 200)
        self.assertEqual(captured_request["url"], "https://www.pushplus.plus/send")
        self.assertEqual(captured_request["method"], "POST")
        self.assertEqual(captured_request["body"]["template"], "html")
        self.assertEqual(captured_request["body"]["token"], secret)
        self.assertEqual(captured_request["body"]["title"], "阿浩的AI日报 · 11月26日")

        # Non-200 PushPlus logical code must raise RuntimeError and redact token
        with mock.patch(
            "urllib.request.urlopen",
            return_value=_FakeHTTPResponse(
                json.dumps({"code": 900, "msg": f"bad token {secret}"}).encode("utf-8")
            ),
        ):
            with self.assertRaises(RuntimeError) as ctx:
                push_wechat.send_pushplus(secret, "标题", "<div>hi</div>")
        self.assertNotIn(secret, str(ctx.exception))
        self.assertIn("[REDACTED]", str(ctx.exception))

        # HTTPError must be closed cleanly and redact token
        err_fp = io.BytesIO(f"server error for {secret}".encode("utf-8"))
        http_err = urllib.error.HTTPError(
            url=f"https://www.pushplus.plus/send?token={secret}",
            code=500,
            msg="Internal Server Error",
            hdrs=None,
            fp=err_fp,
        )
        with mock.patch("urllib.request.urlopen", side_effect=http_err):
            with self.assertRaises(RuntimeError) as http_ctx:
                push_wechat.send_pushplus(secret, "标题", "<div>hi</div>")
        self.assertTrue(err_fp.closed)
        self.assertNotIn(secret, str(http_ctx.exception))
        self.assertIn("[REDACTED]", str(http_ctx.exception))

        # URLError must redact token
        with mock.patch(
            "urllib.request.urlopen",
            side_effect=urllib.error.URLError(f"timeout with {secret}"),
        ):
            with self.assertRaises(RuntimeError) as url_ctx:
                push_wechat.send_pushplus(secret, "标题", "<div>hi</div>")
        self.assertNotIn(secret, str(url_ctx.exception))
        self.assertIn("[REDACTED]", str(url_ctx.exception))

        # Empty token raises ValueError
        with self.assertRaises(ValueError):
            push_wechat.send_pushplus("   ", "标题", "<div>hi</div>")

    def test_push_wechat_dry_run_writes_preview_without_network(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            json_path = tmp_path / "2026-11-26.json"
            preview_path = tmp_path / "out" / "preview.html"
            json_path.write_text(
                json.dumps(_sample_daily_doc(), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )

            env_without_token = {k: v for k, v in os.environ.items() if k != "PUSHPLUS_TOKEN"}
            stdout_buf = io.StringIO()
            with mock.patch.dict(os.environ, env_without_token, clear=True):
                with mock.patch("urllib.request.urlopen") as mock_urlopen:
                    with contextlib.redirect_stdout(stdout_buf):
                        rc = push_wechat.main(
                            [
                                "--json",
                                str(json_path),
                                "--dry-run",
                                "--preview-out",
                                str(preview_path),
                            ]
                        )

            self.assertEqual(rc, 0)
            mock_urlopen.assert_not_called()
            self.assertTrue(preview_path.exists())
            html_doc = preview_path.read_text(encoding="utf-8")
            self.assertIn("<!DOCTYPE html>", html_doc)
            self.assertIn('name="viewport"', html_doc)
            self.assertIn("阿浩的AI日报 · 11月26日", html_doc)
            self.assertIn("一、AI 前沿动态", html_doc)
            self.assertNotIn("<script>", html_doc.lower())
            self.assertEqual(list(preview_path.parent.glob("*.tmp")), [])

    def test_push_wechat_cli_requires_token_when_not_dry_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "2026-11-26.json"
            json_path.write_text(
                json.dumps(_sample_daily_doc(), ensure_ascii=False),
                encoding="utf-8",
            )
            env_without_token = {k: v for k, v in os.environ.items() if k != "PUSHPLUS_TOKEN"}
            stdout_buf, stderr_buf = io.StringIO(), io.StringIO()
            with mock.patch.dict(os.environ, env_without_token, clear=True):
                with mock.patch("urllib.request.urlopen") as mock_urlopen:
                    with contextlib.redirect_stdout(stdout_buf), contextlib.redirect_stderr(stderr_buf):
                        rc = push_wechat.main(["--json", str(json_path)])
            self.assertNotEqual(rc, 0)
            self.assertIn("missing PushPlus token", stderr_buf.getvalue())
            mock_urlopen.assert_not_called()

    def test_push_wechat_cli_delivers_with_env_token_and_redacts_failure(self) -> None:
        secret = "cli-secret-token-xyz999"
        with tempfile.TemporaryDirectory() as tmpdir:
            json_path = Path(tmpdir) / "2026-11-26.json"
            json_path.write_text(
                json.dumps(_sample_daily_doc(), ensure_ascii=False),
                encoding="utf-8",
            )

            # Successful delivery with custom --title
            sent_payload: dict = {}

            def _ok_urlopen(req, timeout=30):
                sent_payload.update(json.loads(req.data.decode("utf-8")))
                return _FakeHTTPResponse(
                    json.dumps({"code": 200, "msg": "ok", "data": "delivery-id"}).encode("utf-8")
                )

            stdout_buf = io.StringIO()
            with mock.patch.dict(os.environ, {"PUSHPLUS_TOKEN": secret}, clear=False):
                with mock.patch("urllib.request.urlopen", side_effect=_ok_urlopen):
                    with contextlib.redirect_stdout(stdout_buf):
                        rc = push_wechat.main(
                            ["--json", str(json_path), "--title", "自定义标题"]
                        )
            self.assertEqual(rc, 0)
            self.assertEqual(sent_payload["title"], "自定义标题")
            self.assertEqual(sent_payload["template"], "html")
            self.assertEqual(sent_payload["token"], secret)

            # Delivery error must redact secret from stderr
            stderr_buf = io.StringIO()
            with mock.patch.dict(os.environ, {"PUSHPLUS_TOKEN": secret}, clear=False):
                with mock.patch(
                    "urllib.request.urlopen",
                    side_effect=urllib.error.URLError(f"boom for {secret}"),
                ):
                    with contextlib.redirect_stdout(io.StringIO()), contextlib.redirect_stderr(stderr_buf):
                        rc_fail = push_wechat.main(["--json", str(json_path)])
            self.assertNotEqual(rc_fail, 0)
            self.assertNotIn(secret, stderr_buf.getvalue())
            self.assertIn("[REDACTED]", stderr_buf.getvalue())


class TestUpdateState(unittest.TestCase):
    def test_update_state_records_news_and_trending_and_prunes_old(self) -> None:
        initial_state = {
            "schema_version": 2,
            "news_items": {
                "keep-59d": {
                    "date": "2026-09-28",
                    "title": "59天前新闻",
                    "url": "https://example.com/59d",
                },
                "keep-60d": {
                    "date": "2026-09-27",
                    "title": "60天前边界新闻",
                    "url": "https://example.com/60d",
                },
                "prune-61d": {
                    "date": "2026-09-26",
                    "title": "61天前过期新闻",
                    "url": "https://example.com/61d",
                },
            },
            "trending_repos": {
                "OpenAI/Codex-CLI": {
                    "last_date": "2026-11-16",
                    "title": "旧标题",
                    "count": 2,
                },
                "keep/thirty-days": {
                    "last_date": "2026-10-27",
                    "title": "恰好30天前仓库",
                    "count": 1,
                },
                "prune/thirty-one-days": {
                    "last_date": "2026-10-26",
                    "title": "31天前过期仓库",
                    "count": 1,
                },
            },
        }

        long_title = "超长标题测试" * 30  # 180 chars, should be truncated to 120
        daily_doc = {
            "date": "2026-11-26",
            "ai_news": [
                {
                    "id": "N1",
                    "title": long_title,
                    "url": "HTTPS://Example.COM/post/1/?utm_source=rss&ref=1#top",
                },
            ],
            "github_trending": [
                {
                    "id": "G1",
                    "repo": "openai/codex-cli",
                    "title": "命令行里的 AI 编程助手",
                    "url": "https://github.com/openai/codex-cli",
                },
                {
                    "id": "G2",
                    "repo": "NewOrg/Awesome-AI",
                    "title": "全新开源 AI 工具",
                    "url": "https://github.com/NewOrg/Awesome-AI",
                },
            ],
        }

        updated = update_state.update_seen_from_daily(daily_doc, initial_state)
        self.assertEqual(updated["schema_version"], 2)

        # News items: SHA1 of normalized URL + truncation + 60-day pruning
        expected_norm_url = common.normalize_url(
            "HTTPS://Example.COM/post/1/?utm_source=rss&ref=1#top"
        )
        expected_hash = hashlib.sha1(expected_norm_url.encode("utf-8")).hexdigest()
        self.assertIn(expected_hash, updated["news_items"])
        self.assertEqual(updated["news_items"][expected_hash]["date"], "2026-11-26")
        self.assertEqual(updated["news_items"][expected_hash]["url"], expected_norm_url)
        self.assertEqual(len(updated["news_items"][expected_hash]["title"]), 120)
        self.assertIn("keep-59d", updated["news_items"])
        self.assertIn("keep-60d", updated["news_items"])
        self.assertNotIn("prune-61d", updated["news_items"])

        # Trending repos: case-insensitive collision-safe merge + count increment + 30-day pruning
        self.assertNotIn("OpenAI/Codex-CLI", updated["trending_repos"])
        self.assertIn("openai/codex-cli", updated["trending_repos"])
        self.assertEqual(
            updated["trending_repos"]["openai/codex-cli"],
            {
                "last_date": "2026-11-26",
                "title": "命令行里的 AI 编程助手",
                "count": 3,
            },
        )
        self.assertIn("neworg/awesome-ai", updated["trending_repos"])
        self.assertEqual(updated["trending_repos"]["neworg/awesome-ai"]["count"], 1)
        self.assertIn("keep/thirty-days", updated["trending_repos"])
        self.assertNotIn("prune/thirty-one-days", updated["trending_repos"])

        # Re-running for the exact same date must NOT double-count
        rerun = update_state.update_seen_from_daily(daily_doc, updated)
        self.assertEqual(rerun["trending_repos"]["openai/codex-cli"]["count"], 3)
        self.assertEqual(rerun["trending_repos"]["neworg/awesome-ai"]["count"], 1)

    def test_update_state_migrates_legacy_v1_and_cli_persists_atomically(self) -> None:
        legacy_v1 = {
            "items": {
                "legacy-1": {
                    "date": "2026-11-15",
                    "title": "旧版保留条目",
                    "url": "https://example.com/legacy-keep/?utm_medium=wechat",
                },
                "legacy-old": {
                    "date": "2026-08-01",
                    "title": "旧版超期条目",
                    "url": "https://example.com/legacy-old",
                },
            }
        }
        daily_doc = {
            "date": "2026-11-26",
            "ai_news": [
                {
                    "id": "N1",
                    "title": "今日新增 AI 资讯",
                    "url": "https://openai.com/news/today",
                }
            ],
            "github_trending": [
                {
                    "id": "G1",
                    "repo": "owner/cool-repo",
                    "title": "今日热榜项目",
                    "url": "https://github.com/owner/cool-repo",
                }
            ],
        }

        # Direct function upgrade from v1 dict
        upgraded = update_state.update_seen_from_daily(daily_doc, legacy_v1)
        self.assertEqual(upgraded["schema_version"], 2)
        self.assertNotIn("items", upgraded)
        legacy_keep_hash = hashlib.sha1(b"https://example.com/legacy-keep").hexdigest()
        legacy_old_hash = hashlib.sha1(b"https://example.com/legacy-old").hexdigest()
        today_hash = hashlib.sha1(b"https://openai.com/news/today").hexdigest()
        self.assertIn(legacy_keep_hash, upgraded["news_items"])
        self.assertNotIn(legacy_old_hash, upgraded["news_items"])
        self.assertIn(today_hash, upgraded["news_items"])
        self.assertIn("owner/cool-repo", upgraded["trending_repos"])

        # CLI end-to-end upgrade on disk
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp_path = Path(tmpdir)
            daily_path = tmp_path / "2026-11-26.json"
            state_path = tmp_path / "state" / "seen.json"
            state_path.parent.mkdir(parents=True, exist_ok=True)
            daily_path.write_text(json.dumps(daily_doc, ensure_ascii=False), encoding="utf-8")
            state_path.write_text(json.dumps(legacy_v1, ensure_ascii=False), encoding="utf-8")

            with contextlib.redirect_stdout(io.StringIO()):
                rc = update_state.main(
                    ["--json", str(daily_path), "--state", str(state_path)]
                )
            self.assertEqual(rc, 0)
            saved = common.load_seen_state(str(state_path))
            self.assertEqual(saved["schema_version"], 2)
            self.assertIn(legacy_keep_hash, saved["news_items"])
            self.assertIn(today_hash, saved["news_items"])
            self.assertIn("owner/cool-repo", saved["trending_repos"])
            self.assertEqual(list(state_path.parent.glob("*.tmp")), [])

    def test_structured_facts_takeaway_and_alert_mode(self) -> None:
        doc = {
            "date": "2026-11-26",
            "date_cn": "2026年11月26日 · 周四",
            "intro": "结构化渲染测试导语。",
            "ai_news": [
                {
                    "id": "N1",
                    "title": "结构化测试新闻",
                    "facts": "第一段客观新闻事实。\n第二段补充测试数据与价格。",
                    "takeaway": "💡 普通人今天就能直接免费试用。",
                    "tag": "新模型",
                    "url": "https://example.com/news/1",
                    "source": "Example",
                }
            ],
            "github_trending": [
                {
                    "id": "G1",
                    "repo": "owner/tool",
                    "title": "结构化测试项目",
                    "facts": "开源本地工具，支持离线处理长视频。",
                    "takeaway": "做短视频剪辑可以直接装在本地免费用。",
                    "usefulness": "普通人可直接用",
                    "url": "https://github.com/owner/tool",
                    "language": "Python",
                    "total_stars": 5000,
                    "stars_today": 300,
                }
            ],
            "warnings": [],
        }
        rendered = push_wechat.render_wechat_html(doc)
        self.assertIn('<p class="apg">第一段客观新闻事实。</p>', rendered)
        self.assertIn('<p class="apg">第二段补充测试数据与价格。</p>', rendered)
        self.assertIn('<div class="atip">💡 普通人今天就能直接免费试用。</div>', rendered)
        self.assertIn('<div class="atip">💡 做短视频剪辑可以直接装在本地免费用。</div>', rendered)
        self.assertNotIn("💡 💡", rendered)

        # Alert mode renders escaped alert card and blocks unsafe URLs
        alert_html = push_wechat.render_alert_html(
            "⚠️ 异常 <script>x</script>",
            "第一行报错\n第二行建议",
            "https://github.com/ddhgwfg/ahao-ai-daily/actions/runs/123",
        )
        self.assertIn("&lt;script&gt;x&lt;/script&gt;", alert_html)
        self.assertIn("https://github.com/ddhgwfg/ahao-ai-daily/actions/runs/123", alert_html)
        unsafe_alert = push_wechat.render_alert_html("标题", "内容", "javascript:alert(1)")
        self.assertNotIn("javascript:", unsafe_alert.lower())

        # CLI alert mode dry-run works without --json or token
        stdout_buf = io.StringIO()
        with contextlib.redirect_stdout(stdout_buf):
            rc = push_wechat.main(
                [
                    "--alert-title",
                    "⚠️ 日报失败告警",
                    "--alert-message",
                    "DeepSeek 接口返回异常",
                    "--alert-url",
                    "https://github.com/ddhgwfg/ahao-ai-daily/actions/runs/999",
                    "--dry-run",
                ]
            )
        self.assertEqual(rc, 0)
        self.assertIn("alert=true", stdout_buf.getvalue())


if __name__ == "__main__":
    unittest.main()
