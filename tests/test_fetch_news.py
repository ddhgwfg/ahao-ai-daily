"""Unit tests for scripts/fetch_news.py."""

from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest import mock

ROOT_DIR = Path(__file__).resolve().parent.parent
SCRIPTS_DIR = ROOT_DIR / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import fetch_news  # noqa: E402


class TestFetchNews(unittest.TestCase):
    def test_parse_rss2_and_atom_feeds(self) -> None:
        rss_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0" xmlns:content="http://purl.org/rss/1.0/modules/content/">
          <channel>
            <title>OpenAI News</title>
            <item>
              <title>Introducing GPT-5 &amp;amp; Reasoning API</title>
              <link>https://openai.com/news/gpt-5/?utm_source=rss&amp;ref=feed</link>
              <pubDate>Thu, 26 Nov 2026 02:30:00 GMT</pubDate>
              <description><![CDATA[<p>New <b>reasoning</b> model with lower latency.</p>]]></description>
            </item>
            <item>
              <title>Content Encoded Fallback Entry</title>
              <guid isPermaLink="true">https://openai.com/news/fallback-entry/</guid>
              <pubDate>Wed, 25 Nov 2026 12:00:00 +0000</pubDate>
              <description><![CDATA[<img src="https://openai.com/pixel.gif" />]]></description>
              <content:encoded><![CDATA[<div>Full summary inside <em>content:encoded</em>.</div>]]></content:encoded>
            </item>
          </channel>
        </rss>
        """
        # Intentionally pass mismatched type="atom" to verify XML auto-detection
        rss_cfg = {
            "id": "openai_blog",
            "name": "OpenAI News",
            "type": "atom",
            "url": "https://openai.com/news/rss.xml",
            "lang": "en",
            "priority": 1,
            "quota": 5,
            "ai_keywords_only": False,
        }
        rss_items = fetch_news.parse_feed_xml(rss_xml, rss_cfg)
        self.assertEqual(len(rss_items), 2)
        self.assertEqual(rss_items[0]["title"], "Introducing GPT-5 & Reasoning API")
        self.assertEqual(rss_items[0]["url"], "https://openai.com/news/gpt-5?ref=feed")
        self.assertEqual(rss_items[0]["source"], "OpenAI News")
        self.assertEqual(rss_items[0]["lang"], "en")
        self.assertEqual(rss_items[0]["published_at"], "2026-11-26T02:30:00Z")
        self.assertEqual(rss_items[0]["summary"], "New reasoning model with lower latency.")

        self.assertEqual(rss_items[1]["url"], "https://openai.com/news/fallback-entry")
        self.assertEqual(rss_items[1]["summary"], "Full summary inside content:encoded.")

        atom_xml = """<?xml version="1.0" encoding="utf-8"?>
        <feed xmlns="http://www.w3.org/2005/Atom">
          <title>The Verge AI</title>
          <entry>
            <title>Anthropic releases Claude 4.5 for developers</title>
            <link rel="self" type="application/atom+xml" href="https://www.theverge.com/api/entry/1" />
            <link rel="alternate" type="text/html" href="https://www.theverge.com/ai/claude-45/?utm_medium=atom" />
            <id>tag:theverge.com,2026:claude-45</id>
            <published>2026-11-26T10:15:00+08:00</published>
            <updated>2026-11-26T10:30:00+08:00</updated>
            <summary type="html">&lt;p&gt;Claude 4.5 brings improved coding agent workflows.&lt;/p&gt;</summary>
          </entry>
          <entry>
            <title>Entry using content only</title>
            <link href="/ai/relative-post/" />
            <updated>2026-11-25T18:00:00Z</updated>
            <content type="html"><![CDATA[<p>Detailed coverage of multimodal models.</p>]]></content>
          </entry>
          <entry>
            <title>Entry prefers HTTP id over self link</title>
            <link rel="self" type="application/atom+xml" href="https://www.theverge.com/api/entry/3" />
            <id>https://www.theverge.com/ai/canonical-from-id/</id>
            <updated>2026-11-25T19:00:00Z</updated>
            <summary>Atom id canonical link fallback.</summary>
          </entry>
        </feed>
        """
        # Intentionally pass mismatched type="rss" to verify XML auto-detection
        atom_cfg = {
            "id": "theverge_ai",
            "name": "The Verge AI",
            "type": "rss",
            "url": "https://www.theverge.com/rss/ai-artificial-intelligence/index.xml",
            "lang": "en",
            "priority": 2,
            "quota": 5,
            "ai_keywords_only": False,
        }
        atom_items = fetch_news.parse_feed_xml(atom_xml, atom_cfg)
        self.assertEqual(len(atom_items), 3)
        self.assertEqual(atom_items[0]["title"], "Anthropic releases Claude 4.5 for developers")
        self.assertEqual(atom_items[0]["url"], "https://www.theverge.com/ai/claude-45")
        self.assertEqual(atom_items[0]["published_at"], "2026-11-26T02:15:00Z")
        self.assertEqual(
            atom_items[0]["summary"],
            "Claude 4.5 brings improved coding agent workflows.",
        )

        self.assertEqual(atom_items[1]["url"], "https://www.theverge.com/ai/relative-post")
        self.assertEqual(atom_items[1]["published_at"], "2026-11-25T18:00:00Z")
        self.assertEqual(atom_items[1]["summary"], "Detailed coverage of multimodal models.")

        self.assertEqual(atom_items[2]["url"], "https://www.theverge.com/ai/canonical-from-id")

    def test_parse_juya_issue_html_extracts_items_and_primary_links(self) -> None:
        html_text = """<!DOCTYPE html>
        <html lang="zh-CN">
        <body>
          <section class="overview">
            <ol>
              <li id="overview-item-1" tabindex="-1">
                OpenAI 发布新一代多模态推理模型
                <a href="https://x.com/openai/status/2026112601?utm_source=juya" rel="noopener noreferrer">↗</a>
                <a class="article-ref" href="#s9" aria-label="查看详情"><code>#1</code></a>
              </li>
              <li id="overview-item-2" tabindex="-1">
                Google DeepMind 开源端侧视觉代理框架
                <a href="https://blog.google/technology/ai/vision-agent/" rel="noopener noreferrer">↗</a>
                <a class="article-ref" href="#s10" aria-label="查看详情"><code>#2</code></a>
              </li>
              <li id="overview-item-3" tabindex="-1">
                无锚点摘要的快讯条目
                <a href="https://github.com/example/ai-tool/" rel="noopener noreferrer">↗</a>
              </li>
            </ol>
          </section>
          <main class="details">
            <h3 id="s9">OpenAI 发布新一代多模态推理模型</h3>
            <p>该模型支持实时语音与代码执行，API 延迟降低 35%。</p>
            <p>目前面向所有开发者开放测试。</p>
            <h3 id="s10">Google DeepMind 开源端侧视觉代理框架</h3>
            <p>可在消费级显卡上运行 <b>GUI Agent</b> 任务。</p>
            <h3 id="s11">其他无关段落</h3>
            <p>不应混入上一条摘要。</p>
          </main>
        </body>
        </html>
        """
        pub_dt = datetime(2026, 11, 26, 0, 30, 0, tzinfo=timezone.utc)
        items = fetch_news.parse_juya_issue_html(
            html_text,
            "https://daily.juya.uk/issues/2026-11-26/",
            pub_dt,
        )

        self.assertEqual(len(items), 3)

        self.assertEqual(items[0]["title"], "OpenAI 发布新一代多模态推理模型")
        self.assertEqual(items[0]["url"], "https://x.com/openai/status/2026112601")
        self.assertEqual(items[0]["published_at"], "2026-11-26T00:30:00Z")
        self.assertIn("支持实时语音与代码执行", items[0]["summary"])
        self.assertIn("开放测试", items[0]["summary"])
        self.assertNotIn("GUI Agent", items[0]["summary"])

        self.assertEqual(items[1]["title"], "Google DeepMind 开源端侧视觉代理框架")
        self.assertEqual(items[1]["url"], "https://blog.google/technology/ai/vision-agent")
        self.assertIn("GUI Agent", items[1]["summary"])
        self.assertNotIn("不应混入上一条摘要", items[1]["summary"])

        self.assertEqual(items[2]["title"], "无锚点摘要的快讯条目")
        self.assertEqual(items[2]["url"], "https://github.com/example/ai-tool")

    def test_juya_issue_fallback_when_html_changed(self) -> None:
        pub_dt = datetime(2026, 11, 26, 1, 0, 0, tzinfo=timezone.utc)
        issue_url = "https://daily.juya.uk/issues/2026-11-26/"

        # Direct HTML parser returns empty list without raising on empty or changed HTML
        self.assertEqual(fetch_news.parse_juya_issue_html("", issue_url, pub_dt), [])
        self.assertEqual(
            fetch_news.parse_juya_issue_html(
                "<html><body><div class='new-layout'>No overview items</div></body></html>",
                issue_url,
                pub_dt,
            ),
            [],
        )

        # Full juya_issue fetch falls back to RSS item when HTML layout changes
        juya_rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <title>橘鸦 AI 早报</title>
            <item>
              <title>橘鸦 AI 早报 2026-11-26</title>
              <link>https://daily.juya.uk/issues/2026-11-26/</link>
              <pubDate>Thu, 26 Nov 2026 01:00:00 GMT</pubDate>
              <description><![CDATA[<p>本期包含 OpenAI 与 Anthropic 最新进展。</p>]]></description>
            </item>
          </channel>
        </rss>
        """
        juya_cfg = {
            "id": "juya",
            "name": "橘鸦 AI 早报",
            "type": "juya_issue",
            "url": "https://daily.juya.uk/rss.xml",
            "lang": "zh",
            "enabled": True,
            "priority": 1,
            "quota": 10,
            "ai_keywords_only": False,
        }

        def fake_fetch_changed(url: str, **kwargs) -> str:
            if url.endswith("rss.xml"):
                return juya_rss
            return "<html><body><p>Completely redesigned page</p></body></html>"

        with mock.patch.object(fetch_news, "fetch_text", side_effect=fake_fetch_changed):
            fallback_items = fetch_news.fetch_source_items(juya_cfg, date(2026, 11, 26))

        self.assertEqual(len(fallback_items), 1)
        self.assertEqual(fallback_items[0]["title"], "橘鸦 AI 早报 2026-11-26")
        self.assertEqual(fallback_items[0]["url"], "https://daily.juya.uk/issues/2026-11-26")
        self.assertIn("OpenAI 与 Anthropic", fallback_items[0]["summary"])

        # Also falls back gracefully if fetching the issue detail HTML fails
        def fake_fetch_detail_error(url: str, **kwargs) -> str:
            if url.endswith("rss.xml"):
                return juya_rss
            raise TimeoutError("detail page timed out")

        with mock.patch.object(
            fetch_news, "fetch_text", side_effect=fake_fetch_detail_error
        ):
            error_fallback = fetch_news.fetch_source_items(juya_cfg, date(2026, 11, 26))
        self.assertEqual(len(error_fallback), 1)
        self.assertEqual(error_fallback[0]["url"], "https://daily.juya.uk/issues/2026-11-26")

        # Stale Juya issue older than 48 hours is ignored
        stale_rss = juya_rss.replace(
            "Thu, 26 Nov 2026 01:00:00 GMT",
            "Mon, 23 Nov 2026 01:00:00 GMT",
        )
        with mock.patch.object(fetch_news, "fetch_text", return_value=stale_rss):
            stale_items = fetch_news.fetch_source_items(juya_cfg, date(2026, 11, 26))
        self.assertEqual(stale_items, [])

    def test_select_candidates_dedupes_seen_and_balances_sources(self) -> None:
        today = date(2026, 11, 26)
        seen_url = "https://openai.com/news/already-published"
        seen_key = hashlib.sha1(seen_url.encode("utf-8")).hexdigest()
        expired_url = "https://openai.com/news/old-65-days-ago"
        expired_key = hashlib.sha1(expired_url.encode("utf-8")).hexdigest()

        seen_state = {
            "schema_version": 2,
            "news_items": {
                seen_key: {
                    "date": "2026-11-10",
                    "title": "Some Previously Sent Post",
                    "url": seen_url,
                },
                "similar-title-entry": {
                    "date": "2026-11-20",
                    "title": "OpenAI 正式发布 GPT-5 推理新模型",
                    "url": "https://example.com/other-url",
                },
                expired_key: {
                    "date": "2026-09-20",
                    "title": "Very Old News Outside 60 Days",
                    "url": expired_url,
                },
            },
            "trending_repos": {},
        }

        # Case 1: Fewer than 15 items in 48h window -> relaxes to 72h window
        raw_items_relax: list[dict] = [
            # Filtered: seen URL within 60d (even with utm params)
            {
                "title": "Brand New Title For Seen URL",
                "url": "https://openai.com/news/already-published/?utm_source=x",
                "source": "OpenAI News",
                "source_id": "openai_blog",
                "lang": "en",
                "published_at": "2026-11-26T06:00:00Z",
                "summary": "Should be deduped by URL.",
                "priority": 1,
                "quota": 5,
            },
            # Filtered: similar title within 60d
            {
                "title": "OpenAI 正式发布 GPT-5 推理模型",
                "url": "https://qbitai.com/2026/11/gpt5-dup",
                "source": "量子位",
                "source_id": "qbitai",
                "lang": "zh",
                "published_at": "2026-11-26T05:00:00Z",
                "summary": "Should be deduped by title similarity.",
                "priority": 2,
                "quota": 5,
            },
            # Kept: seen URL was > 60 days ago so no longer blocked
            {
                "title": "Re-announced Landmark Open Source Model",
                "url": expired_url,
                "source": "OpenAI News",
                "source_id": "openai_blog",
                "lang": "en",
                "published_at": "2026-11-26T04:00:00Z",
                "summary": "Older than 60d in seen state.",
                "priority": 1,
                "quota": 5,
            },
            # Kept when relaxed to 72h (2026-11-24 is within 72h of 2026-11-26)
            {
                "title": "Google Releases Gemini Robotics SDK",
                "url": "https://blog.google/ai/gemini-robotics",
                "source": "Google AI Blog",
                "source_id": "google_ai",
                "lang": "en",
                "published_at": "2026-11-24T12:00:00Z",
                "summary": "Within 72h window.",
                "priority": 1,
                "quota": 5,
            },
            # Filtered: older than 72h
            {
                "title": "Too Old AI News From Four Days Ago",
                "url": "https://blog.google/ai/too-old",
                "source": "Google AI Blog",
                "source_id": "google_ai",
                "lang": "en",
                "published_at": "2026-11-22T12:00:00Z",
                "summary": "Should be excluded even in 72h window.",
                "priority": 1,
                "quota": 5,
            },
            # Filtered: in-batch duplicate URL of a higher-priority source
            {
                "title": "Duplicate URL Copy From Lower Priority Feed",
                "url": f"{expired_url}/?utm_campaign=dup",
                "source": "少数派",
                "source_id": "sspai",
                "lang": "zh",
                "published_at": "2026-11-26T07:00:00Z",
                "summary": "Duplicate URL in same batch.",
                "priority": 3,
                "quota": 4,
            },
            # Filtered: in-batch similar title from another source
            {
                "title": "Re-announced Landmark Open Source Models",
                "url": "https://theverge.com/ai/re-announced-landmark",
                "source": "The Verge AI",
                "source_id": "theverge_ai",
                "lang": "en",
                "published_at": "2026-11-26T06:30:00Z",
                "summary": "Similar title to higher-priority item in same batch.",
                "priority": 2,
                "quota": 5,
            },
        ]
        # Add 8 distinct items from one prolific source (quota=5) to verify exact quota cap
        hf_topics = [
            "Diffusers 0.40 Introduces Sparse Video Attention",
            "Transformers Adds Native FP8 Quantization Kernels",
            "Datasets Library Cuts Parquet Streaming Memory in Half",
            "SmolAgents Framework Gains Sandboxed Browser Tools",
            "Gradio 6 Ships Real-Time WebRTC Audio Pipelines",
            "PEFT Supports Multi-Adapter LoRA Routing on GPU",
            "Text Generation Inference Benchmarks Blackwell Nodes",
            "Safetensors Specification Adds Zero-Copy Sharding",
        ]
        for i, topic in enumerate(hf_topics):
            raw_items_relax.append(
                {
                    "title": topic,
                    "url": f"https://huggingface.co/blog/spotlight-{i + 1}",
                    "source": "Hugging Face Blog",
                    "source_id": "hf_blog",
                    "lang": "en",
                    "published_at": f"2026-11-26T0{i}:00:00Z",
                    "summary": f"Summary for {topic}.",
                    "priority": 1,
                    "quota": 5,
                }
            )
        # Add 3 distinct items from another source within 48h
        qbit_topics = [
            "国产端侧视觉芯片完成量产流片并支持多模态推理",
            "清华大学团队开源新一代具身智能仿真物理引擎",
            "多模态语音大模型在低延迟实时同传场景刷新纪录",
        ]
        for i, topic in enumerate(qbit_topics):
            raw_items_relax.append(
                {
                    "title": topic,
                    "url": f"https://www.qbitai.com/2026/11/story-{i + 1}",
                    "source": "量子位",
                    "source_id": "qbitai",
                    "lang": "zh",
                    "published_at": f"2026-11-25T1{i}:00:00Z",
                    "summary": f"{topic}详细解读。",
                    "priority": 2,
                    "quota": 5,
                }
            )

        selected, meta = fetch_news.select_candidates(
            raw_items_relax, today=today, seen_state=seen_state, max_total=40
        )

        self.assertEqual(meta["window_hours"], 72)
        self.assertEqual(meta["candidate_count"], len(selected))

        urls = {item["url"] for item in selected}
        self.assertNotIn("https://openai.com/news/already-published", urls)
        self.assertNotIn("https://qbitai.com/2026/11/gpt5-dup", urls)
        self.assertNotIn("https://blog.google/ai/too-old", urls)
        self.assertNotIn("https://theverge.com/ai/re-announced-landmark", urls)
        self.assertIn(expired_url, urls)
        self.assertIn("https://blog.google/ai/gemini-robotics", urls)
        # Ensure higher-priority OpenAI source won over sspai on duplicate URL
        matching_expired = [item for item in selected if item["url"] == expired_url]
        self.assertEqual(len(matching_expired), 1)
        self.assertEqual(matching_expired[0]["source"], "OpenAI News")

        # Single source must be capped strictly at its quota (5), not monopolize all 8
        hf_count = sum(1 for item in selected if item["source"] == "Hugging Face Blog")
        self.assertEqual(hf_count, 5)
        qbit_count = sum(1 for item in selected if item["source"] == "量子位")
        self.assertEqual(qbit_count, 3)

        # Check sequential IDs N1..Nk and exact output schema
        expected_keys = {"id", "title", "url", "source", "lang", "published_at", "summary"}
        for idx, item in enumerate(selected, start=1):
            self.assertEqual(item["id"], f"N{idx}")
            self.assertEqual(set(item.keys()), expected_keys)

        # Case 2: >= 15 valid items within 48h -> stays on 48h window and excludes 72h-only item
        abundant_items: list[dict] = [
            {
                "title": "Old 72h Only Announcement",
                "url": "https://blog.google/ai/72h-only",
                "source": "Google AI Blog",
                "source_id": "google_ai",
                "lang": "en",
                "published_at": "2026-11-24T10:00:00Z",
                "summary": "Only eligible in 72h.",
                "priority": 1,
                "quota": 5,
            }
        ]
        source_stories = [
            (
                "juya",
                "橘鸦 AI 早报",
                "zh",
                1,
                10,
                [
                    "开源代码助手发布多仓库重构能力",
                    "新一代视频生成模型支持镜头运动控制",
                    "桌面端自动化代理推出安全沙箱机制",
                    "多语言翻译基准测试迎来全新评测集",
                    "轻量化语音识别模型可在浏览器离线运行",
                ],
            ),
            (
                "openai_blog",
                "OpenAI News",
                "en",
                1,
                5,
                [
                    "Structured Outputs Expand to Streaming Function Calls",
                    "Realtime Voice API Cuts Turn Detection Latency",
                    "Batch Inference Pricing Drops for Enterprise Workloads",
                    "Safety Evaluations Published for Autonomous Coding Agents",
                    "Fine-Tuning Pipeline Adds Reinforcement Verifiers",
                ],
            ),
            (
                "google_ai",
                "Google AI Blog",
                "en",
                1,
                5,
                [
                    "TPU v7 Pods Accelerate Sparse Mixture of Experts Training",
                    "AlphaFold Structural Dataset Adds Membrane Complexes",
                    "Android System Intelligence Integrates On-Device Gemini Nano",
                    "Weather Forecasting Neural Model Extends Fifteen Day Horizon",
                    "NotebookLM Adds Interactive Slide Narration Studio",
                ],
            ),
            (
                "qbitai",
                "量子位",
                "zh",
                2,
                5,
                [
                    "向量数据库引擎推出十亿级毫秒检索新版本",
                    "国产自动驾驶世界模型在复杂雨雪路况实测",
                    "生物医药大模型加速抗体亲和力虚拟筛选",
                    "开源编译器项目提升推理芯片算子融合效率",
                    "工业质检视觉系统实现零样本缺陷迁移学习",
                ],
            ),
        ]
        for sid, sname, lang, prio, quota, titles in source_stories:
            for n, title in enumerate(titles):
                abundant_items.append(
                    {
                        "title": title,
                        "url": f"https://example.com/{sid}/post-{n}",
                        "source": sname,
                        "source_id": sid,
                        "lang": lang,
                        "published_at": f"2026-11-26T0{n}:00:00Z",
                        "summary": f"Summary {sid} {n}",
                        "priority": prio,
                        "quota": quota,
                    }
                )

        selected_48, meta_48 = fetch_news.select_candidates(
            abundant_items,
            today=today,
            seen_state={"schema_version": 2, "news_items": {}},
            max_total=18,
        )
        self.assertEqual(meta_48["window_hours"], 48)
        self.assertEqual(len(selected_48), 18)
        self.assertNotIn(
            "https://blog.google/ai/72h-only",
            {item["url"] for item in selected_48},
        )
        # All 4 sources must be represented and balanced (4-5 items each out of 18)
        counts_by_source = meta_48["by_source"]
        self.assertEqual(len(counts_by_source), 4)
        for count in counts_by_source.values():
            self.assertGreaterEqual(count, 4)
            self.assertLessEqual(count, 5)

    def test_ai_keyword_filter_on_general_feeds(self) -> None:
        hn_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <title>Hacker News</title>
            <item>
              <title>iPhone 18 Pro camera review after two weeks in the rain</title>
              <link>https://example.com/iphone-review</link>
              <pubDate>Thu, 26 Nov 2026 04:00:00 GMT</pubDate>
              <description>Great battery life and titanium frame.</description>
            </item>
            <item>
              <title>Premier League match highlights: Arsenal beats Chelsea 2-1</title>
              <link>https://example.com/football-match</link>
              <pubDate>Thu, 26 Nov 2026 03:00:00 GMT</pubDate>
              <description>Sports recap from London.</description>
            </item>
            <item>
              <title>OAuth token security</title>
              <link>https://example.com/oauth-token-security</link>
              <pubDate>Thu, 26 Nov 2026 02:50:00 GMT</pubDate>
              <description>Best practices for rotating bearer tokens and refresh flows.</description>
            </item>
            <item>
              <title>PostgreSQL benchmark results</title>
              <link>https://example.com/postgres-benchmark</link>
              <pubDate>Thu, 26 Nov 2026 02:40:00 GMT</pubDate>
              <description>Disk throughput comparison across NVMe RAID setups.</description>
            </item>
            <item>
              <title>SSH agent forwarding</title>
              <link>https://example.com/ssh-agent-forwarding</link>
              <pubDate>Thu, 26 Nov 2026 02:30:00 GMT</pubDate>
              <description>Hardening bastion jump hosts on Linux servers.</description>
            </item>
            <item>
              <title>Building a local coding Agent with open-weight LLM models</title>
              <link>https://example.com/coding-agent-llm</link>
              <pubDate>Thu, 26 Nov 2026 02:00:00 GMT</pubDate>
              <description>Tool calling evaluations across quantized checkpoints.</description>
            </item>
            <item>
              <title>Show HN: Fast MCP server for semantic code search</title>
              <link>https://example.com/mcp-server</link>
              <pubDate>Thu, 26 Nov 2026 01:00:00 GMT</pubDate>
              <description>Connects Claude Code and Cursor to repository indexes.</description>
            </item>
          </channel>
        </rss>
        """
        hn_cfg = {
            "id": "hn_front",
            "name": "Hacker News",
            "type": "rss",
            "url": "https://hnrss.org/frontpage",
            "lang": "en",
            "priority": 2,
            "quota": 5,
            "ai_keywords_only": True,
        }
        hn_items = fetch_news.parse_feed_xml(hn_xml, hn_cfg)
        hn_urls = [item["url"] for item in hn_items]
        self.assertEqual(
            hn_urls,
            [
                "https://example.com/coding-agent-llm",
                "https://example.com/mcp-server",
            ],
        )

        sspai_xml = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0">
          <channel>
            <title>少数派</title>
            <item>
              <title>年度旗舰手机拍照横评：夜景与长焦谁更强</title>
              <link>https://sspai.com/post/phone-camera</link>
              <pubDate>Thu, 26 Nov 2026 05:00:00 GMT</pubDate>
              <description>三款主流手机的实拍样张对比。</description>
            </item>
            <item>
              <title>摄影调色微调技巧</title>
              <link>https://sspai.com/post/photo-grading</link>
              <pubDate>Thu, 26 Nov 2026 04:30:00 GMT</pubDate>
              <description>用 Lightroom 曲线微调胶片色彩与白平衡。</description>
            </item>
            <item>
              <title>用开源大模型搭建私人知识库工作流实战</title>
              <link>https://sspai.com/post/local-llm-kb</link>
              <pubDate>Thu, 26 Nov 2026 04:00:00 GMT</pubDate>
              <description>结合向量检索和智能体自动整理日常笔记。</description>
            </item>
            <item>
              <title>手把手教你用AI整理个人效率清单</title>
              <link>https://sspai.com/post/cjk-ai-no-space</link>
              <pubDate>Thu, 26 Nov 2026 03:30:00 GMT</pubDate>
              <description>无需写代码即可上手的效率方案。</description>
            </item>
            <item>
              <title>消费级显卡上手模型微调入门指南</title>
              <link>https://sspai.com/post/model-finetuning</link>
              <pubDate>Thu, 26 Nov 2026 03:00:00 GMT</pubDate>
              <description>介绍常见数据准备与训练步骤。</description>
            </item>
          </channel>
        </rss>
        """
        sspai_cfg = {
            "id": "sspai",
            "name": "少数派",
            "type": "rss",
            "url": "https://sspai.com/feed",
            "lang": "zh",
            "priority": 3,
            "quota": 4,
            "ai_keywords_only": True,
        }
        sspai_items = fetch_news.parse_feed_xml(sspai_xml, sspai_cfg)
        self.assertEqual(
            [item["url"] for item in sspai_items],
            [
                "https://sspai.com/post/local-llm-kb",
                "https://sspai.com/post/cjk-ai-no-space",
                "https://sspai.com/post/model-finetuning",
            ],
        )

    def test_cli_concurrent_fetch_writes_candidates_and_meta(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            sources_path = tmp / "sources.json"
            state_path = tmp / "state" / "seen.json"
            out_path = tmp / "out" / "candidates_news.json"
            meta_path = tmp / "out" / "source_meta.json"

            sources_cfg = {
                "news_sources": [
                    {
                        "id": "ok_feed",
                        "name": "OK Feed",
                        "type": "rss",
                        "url": "https://ok.example.com/rss.xml",
                        "lang": "en",
                        "enabled": True,
                        "priority": 1,
                        "quota": 5,
                        "ai_keywords_only": False,
                    },
                    {
                        "id": "broken_feed",
                        "name": "Broken Feed",
                        "type": "rss",
                        "url": "https://broken.example.com/rss.xml",
                        "lang": "en",
                        "enabled": True,
                        "priority": 2,
                        "quota": 5,
                        "ai_keywords_only": False,
                    },
                    {
                        "id": "disabled_feed",
                        "name": "Disabled Feed",
                        "type": "rss",
                        "url": "https://disabled.example.com/rss.xml",
                        "lang": "en",
                        "enabled": False,
                        "priority": 3,
                        "quota": 5,
                        "ai_keywords_only": False,
                    },
                ],
                "github_trending": {"url": "https://github.com/trending?since=daily"},
            }
            sources_path.write_text(json.dumps(sources_cfg), encoding="utf-8")

            ok_rss = """<?xml version="1.0" encoding="UTF-8"?>
            <rss version="2.0"><channel>
              <item>
                <title>OpenAI Unveils New Agent SDK</title>
                <link>https://ok.example.com/agent-sdk</link>
                <pubDate>Thu, 26 Nov 2026 02:00:00 GMT</pubDate>
                <description>SDK details.</description>
              </item>
            </channel></rss>
            """

            def fake_fetch(url: str, **kwargs) -> str:
                if "ok.example.com" in url:
                    return ok_rss
                if "broken.example.com" in url:
                    raise TimeoutError("connection timed out")
                raise AssertionError(f"Disabled feed should not be fetched: {url}")

            with mock.patch.object(fetch_news, "fetch_text", side_effect=fake_fetch):
                exit_code = fetch_news.main(
                    [
                        "--date",
                        "2026-11-26",
                        "--sources",
                        str(sources_path),
                        "--state",
                        str(state_path),
                        "--out",
                        str(out_path),
                        "--meta-out",
                        str(meta_path),
                    ]
                )

            self.assertEqual(exit_code, 0)
            candidates = json.loads(out_path.read_text(encoding="utf-8"))
            meta = json.loads(meta_path.read_text(encoding="utf-8"))

            self.assertEqual(len(candidates), 1)
            self.assertEqual(candidates[0]["id"], "N1")
            self.assertEqual(candidates[0]["url"], "https://ok.example.com/agent-sdk")

            self.assertEqual(meta["ok_sources"], ["ok_feed"])
            self.assertEqual(len(meta["failed_sources"]), 1)
            self.assertEqual(meta["failed_sources"][0]["id"], "broken_feed")
            self.assertIn("timed out", meta["failed_sources"][0]["error"])
            self.assertEqual(meta["candidate_count"], 1)
            self.assertIn(meta["window_hours"], (48, 72))

    def test_select_candidates_higher_priority_wins_intrabatch_collision(self) -> None:
        today = date(2026, 11, 26)
        raw_items = [
            # Priority 1 source: 1st item is unique, 2nd & 3rd collide with priority 3 source's 1st & 2nd items
            {
                "title": "Anthropic Launches Sparse Attention Kernel Library",
                "url": "https://anthropic.com/news/sparse-attention",
                "source": "Anthropic",
                "source_id": "anthropic",
                "lang": "en",
                "published_at": "2026-11-26T09:00:00Z",
                "summary": "Authoritative item 1.",
                "priority": 1,
                "quota": 5,
            },
            {
                "title": "OpenAI Unveils Realtime Code Sandbox Architecture",
                "url": "https://openai.com/news/realtime-sandbox",
                "source": "OpenAI News",
                "source_id": "anthropic",
                "lang": "en",
                "published_at": "2026-11-26T08:00:00Z",
                "summary": "Authoritative item 2 (URL collision with priority 3).",
                "priority": 1,
                "quota": 5,
            },
            {
                "title": "Google DeepMind Releases Gemini Audio Synthesizer v2",
                "url": "https://deepmind.google/gemini-audio-v2",
                "source": "DeepMind",
                "source_id": "anthropic",
                "lang": "en",
                "published_at": "2026-11-26T07:00:00Z",
                "summary": "Authoritative item 3 (similar title collision with priority 3).",
                "priority": 1,
                "quota": 5,
            },
            # Priority 3 source: 1st collides on URL with p1#2, 2nd collides on title with p1#3, 3rd is unique
            {
                "title": "Reposted Coverage of Realtime Sandbox",
                "url": "https://openai.com/news/realtime-sandbox/?utm_source=repost",
                "source": "LowPrio Aggregator",
                "source_id": "low_prio",
                "lang": "en",
                "published_at": "2026-11-26T10:00:00Z",
                "summary": "Lower priority duplicate URL.",
                "priority": 3,
                "quota": 2,
            },
            {
                "title": "Google DeepMind Releases Gemini Audio Synthesizer v2!",
                "url": "https://aggregator.example.com/gemini-audio-v2-repost",
                "source": "LowPrio Aggregator",
                "source_id": "low_prio",
                "lang": "en",
                "published_at": "2026-11-26T09:30:00Z",
                "summary": "Lower priority similar title.",
                "priority": 3,
                "quota": 2,
            },
            {
                "title": "Independent Robotics Simulation Benchmark Suite Announced",
                "url": "https://aggregator.example.com/unique-robotics-suite",
                "source": "LowPrio Aggregator",
                "source_id": "low_prio",
                "lang": "en",
                "published_at": "2026-11-26T06:00:00Z",
                "summary": "Unique item that should backfill after replacement.",
                "priority": 3,
                "quota": 2,
            },
        ]

        selected, _ = fetch_news.select_candidates(
            raw_items,
            today=today,
            seen_state={"schema_version": 2, "news_items": {}},
            max_total=10,
        )
        by_url = {item["url"]: item for item in selected}
        # Priority 1 items must win both collisions
        self.assertIn("https://openai.com/news/realtime-sandbox", by_url)
        self.assertEqual(by_url["https://openai.com/news/realtime-sandbox"]["source"], "OpenAI News")
        self.assertIn("https://deepmind.google/gemini-audio-v2", by_url)
        self.assertNotIn("https://aggregator.example.com/gemini-audio-v2-repost", by_url)
        # Replaced low-priority source's quota was refunded so its unique item made it in
        self.assertIn("https://aggregator.example.com/unique-robotics-suite", by_url)

        # Even at tight capacity (max_total=2), p1's 2nd item replaces colliding p3's 1st item
        tight_selected, _ = fetch_news.select_candidates(
            raw_items[:2] + [raw_items[3], raw_items[5]],
            today=today,
            seen_state={"schema_version": 2, "news_items": {}},
            max_total=2,
        )
        self.assertEqual(len(tight_selected), 2)
        tight_by_url = {item["url"]: item for item in tight_selected}
        self.assertEqual(
            tight_by_url["https://openai.com/news/realtime-sandbox"]["source"],
            "OpenAI News",
        )

    def test_parse_juya_issue_html_nested_sections_and_wrapped_anchor_title(self) -> None:
        html_text = """<!DOCTYPE html>
        <html>
        <body>
          <section class="overview">
            <ol>
              <li id="overview-item-1">
                深度解析新一代代码模型
                <a href="https://example.com/code-model" rel="noopener noreferrer">↗</a>
                <a class="article-ref" href="#s9"><code>#1</code></a>
              </li>
              <li id="overview-item-2">
                <a href="#s12">标题完整包裹在站内锚点链接中</a>
                <a href="https://example.com/wrapped-anchor" rel="noopener noreferrer">↗</a>
              </li>
            </ol>
          </section>
          <main id="details">
            <h3 id="s9">深度解析新一代代码模型</h3>
            <p>第一段核心摘要。</p>
            <div id="callout-box" class="callout">
              <p>提示框里的关键数据点。</p>
            </div>
            <h4 id="sub-perf">性能对比</h4>
            <p>子标题后的性能实测段落。</p>
            <section id="nested-note">
              <p>内嵌区块的补充说明。</p>
            </section>
            <p>内嵌区块闭合后的延续段落。</p>
            <h3 id="s12">标题完整包裹在站内锚点链接中</h3>
            <p>这是第十二节的正文摘要。</p>
            <h2>下一大类标题</h2>
            <p>不应混入 s12 的段落。</p>
          </main>
        </body>
        </html>
        """
        pub_dt = datetime(2026, 11, 26, 0, 30, 0, tzinfo=timezone.utc)
        items = fetch_news.parse_juya_issue_html(
            html_text,
            "https://daily.juya.uk/issues/2026-11-26/",
            pub_dt,
        )
        self.assertEqual(len(items), 2)

        first = items[0]
        self.assertEqual(first["title"], "深度解析新一代代码模型")
        self.assertIn("第一段核心摘要", first["summary"])
        self.assertIn("提示框里的关键数据点", first["summary"])
        self.assertIn("子标题后的性能实测段落", first["summary"])
        self.assertIn("内嵌区块的补充说明", first["summary"])
        self.assertIn("内嵌区块闭合后的延续段落", first["summary"])
        self.assertNotIn("第十二节的正文摘要", first["summary"])

        second = items[1]
        self.assertEqual(second["title"], "标题完整包裹在站内锚点链接中")
        self.assertEqual(second["url"], "https://example.com/wrapped-anchor")
        self.assertIn("这是第十二节的正文摘要", second["summary"])
        self.assertNotIn("不应混入 s12", second["summary"])

    def test_window_cutoff_uses_beijing_day_end(self) -> None:
        today = date(2026, 11, 26)
        # Beijing day end is 2026-11-27 00:00+08:00 = 2026-11-26 16:00:00Z
        # 48h cutoff = 2026-11-24 16:00:00Z (= 2026-11-25 00:00:00+08:00)
        # 72h cutoff = 2026-11-23 16:00:00Z (= 2026-11-24 00:00:00+08:00)
        self.assertEqual(
            fetch_news._window_cutoff(today, 48),
            datetime(2026, 11, 24, 16, 0, 0, tzinfo=timezone.utc),
        )
        self.assertEqual(
            fetch_news._window_cutoff(today, 72),
            datetime(2026, 11, 23, 16, 0, 0, tzinfo=timezone.utc),
        )

        # Verify late-UTC item (22:00Z), exact 48h boundary (16:00Z), 72h-only (15:59Z), and too-old (< 72h)
        items = [
            {
                "title": "Late UTC Same Day AI Release",
                "url": "https://example.com/late-utc",
                "source": "SrcA",
                "source_id": "src_a",
                "lang": "en",
                "published_at": "2026-11-26T22:00:00Z",
                "summary": "No upper cap on late UTC.",
                "priority": 1,
                "quota": 5,
            },
            {
                "title": "Exact Beijing 48h Start Boundary",
                "url": "https://example.com/exact-48h",
                "source": "SrcB",
                "source_id": "src_b",
                "lang": "en",
                "published_at": "2026-11-24T16:00:00Z",
                "summary": "Yesterday 00:00 CST.",
                "priority": 1,
                "quota": 5,
            },
            {
                "title": "Just Before Beijing 48h Window Only In 72h",
                "url": "https://example.com/only-72h",
                "source": "SrcC",
                "source_id": "src_c",
                "lang": "en",
                "published_at": "2026-11-24T15:59:59Z",
                "summary": "23:59:59 CST two days ago.",
                "priority": 1,
                "quota": 5,
            },
            {
                "title": "Older Than Beijing 72h Cutoff",
                "url": "https://example.com/older-72h",
                "source": "SrcD",
                "source_id": "src_d",
                "lang": "en",
                "published_at": "2026-11-23T15:59:59Z",
                "summary": "Should be excluded.",
                "priority": 1,
                "quota": 5,
            },
        ]
        # max_total=2: 2 items pass 48h cutoff so stays on 48h and excludes 15:59:59Z
        selected_48, meta_48 = fetch_news.select_candidates(
            items, today=today, seen_state={}, max_total=2
        )
        self.assertEqual(meta_48["window_hours"], 48)
        self.assertEqual(
            {item["url"] for item in selected_48},
            {"https://example.com/late-utc", "https://example.com/exact-48h"},
        )

        # max_total=10: < 10 in 48h so relaxes to 72h, picks 15:59:59Z, excludes 23T15:59:59Z
        selected_72, meta_72 = fetch_news.select_candidates(
            items, today=today, seen_state={}, max_total=10
        )
        self.assertEqual(meta_72["window_hours"], 72)
        self.assertEqual(
            {item["url"] for item in selected_72},
            {
                "https://example.com/late-utc",
                "https://example.com/exact-48h",
                "https://example.com/only-72h",
            },
        )

    def test_fetch_all_sources_isolates_malformed_xml_and_expands_juya_issue(self) -> None:
        juya_rss = """<?xml version="1.0" encoding="UTF-8"?>
        <rss version="2.0"><channel>
          <item>
            <title>橘鸦 AI 早报 2026-11-26</title>
            <link>https://daily.juya.uk/issues/2026-11-26/</link>
            <pubDate>Thu, 26 Nov 2026 01:00:00 GMT</pubDate>
            <description>每日汇总</description>
          </item>
        </channel></rss>
        """
        juya_html = """<!DOCTYPE html><html><body>
          <ol>
            <li id="overview-item-1">开源视觉语言模型升级 <a href="https://example.com/vlm-v2">↗</a> <a class="article-ref" href="#s1">#1</a></li>
            <li id="overview-item-2">端侧推理引擎发布 <a href="https://example.com/edge-engine">↗</a> <a class="article-ref" href="#s2">#2</a></li>
          </ol>
          <h3 id="s1">开源视觉语言模型升级</h3><p>支持高分辨率文档理解。</p>
          <h3 id="s2">端侧推理引擎发布</h3><p>内存占用降低 50%。</p>
        </body></html>"""

        sources = [
            {
                "id": "juya",
                "name": "橘鸦 AI 早报",
                "type": "juya_issue",
                "url": "https://daily.juya.uk/rss.xml",
                "lang": "zh",
                "enabled": True,
                "priority": True,  # Invalid bool priority should safely fall back
                "quota": 10,
                "ai_keywords_only": False,
            },
            {
                "id": "malformed_feed",
                "name": "Malformed XML Feed",
                "type": "rss",
                "url": "https://badxml.example.com/rss.xml",
                "lang": "en",
                "enabled": True,
                "priority": "not-an-int",
                "quota": 5,
                "ai_keywords_only": False,
            },
        ]

        def fake_fetch(url: str, **kwargs) -> str:
            if url == "https://daily.juya.uk/rss.xml":
                return juya_rss
            if url == "https://daily.juya.uk/issues/2026-11-26":
                return juya_html
            if url == "https://badxml.example.com/rss.xml":
                return "<rss><channel><item><title>Unclosed tag"
            raise AssertionError(f"Unexpected URL: {url}")

        with mock.patch.object(fetch_news, "fetch_text", side_effect=fake_fetch):
            raw_items, ok_sources, failed_sources = fetch_news.fetch_all_sources(
                sources, today=date(2026, 11, 26)
            )

        self.assertEqual(ok_sources, ["juya"])
        self.assertEqual(len(failed_sources), 1)
        self.assertEqual(failed_sources[0]["id"], "malformed_feed")
        self.assertIn("ParseError", failed_sources[0]["error"])

        self.assertEqual(len(raw_items), 2)
        self.assertEqual(raw_items[0]["url"], "https://example.com/vlm-v2")
        self.assertEqual(raw_items[0]["source"], "橘鸦 AI 早报")
        self.assertEqual(raw_items[0]["priority"], 1)
        self.assertIn("高分辨率文档理解", raw_items[0]["summary"])
        self.assertEqual(raw_items[1]["url"], "https://example.com/edge-engine")
        self.assertIn("内存占用降低 50%", raw_items[1]["summary"])

    def test_enrich_short_summaries_extracts_article_body_and_skips_long_or_social(
        self,
    ) -> None:
        article_html = """<!DOCTYPE html>
        <html>
          <head><title>Article</title><style>.x{color:red}</style></head>
          <body>
            <header><p>顶部导航栏文字不应该被抓取进新闻正文摘要里面。</p></header>
            <article>
              <p>智谱与合作团队今日正式开源视频生成模型 CogVideo-Pro，总参数 180 亿，支持 1080p 30 秒带声视频输出。</p>
              <p>官方测算显示，单秒推理成本低至 0.07 美元，约合人民币 5 毛钱，权重采用 Apache 2.0 协议开放商用。</p>
            </article>
            <footer><p>版权所有文本不应该混入正文摘要。</p></footer>
          </body>
        </html>
        """
        candidates = [
            {
                "id": "N1",
                "title": "国产开源视频模型每秒5毛",
                "url": "https://www.qbitai.com/2026/11/video-model.html",
                "source": "量子位",
                "lang": "zh",
                "published_at": "2026-11-26T05:00:00Z",
                "summary": "成本低到每秒5毛，还能30秒一镜到底。",
            },
            {
                "id": "N2",
                "title": "社交媒体链接应跳过补抓",
                "url": "https://x.com/openai/status/12345",
                "source": "Hacker News",
                "lang": "en",
                "published_at": "2026-11-26T04:00:00Z",
                "summary": "Short tweet summary.",
            },
            {
                "id": "N3",
                "title": "摘要已经足够长无需重抓",
                "url": "https://blog.google/technology/ai/long-summary/",
                "source": "Google AI Blog",
                "lang": "en",
                "published_at": "2026-11-26T03:00:00Z",
                "summary": "A" * 160,
            },
            {
                "id": "N4",
                "title": "抓取失败时保留原摘要",
                "url": "https://example.com/fail-403",
                "source": "Example",
                "lang": "en",
                "published_at": "2026-11-26T02:00:00Z",
                "summary": "Original short summary.",
            },
        ]
        fetched_urls: list[str] = []

        def fake_fetch(url: str, **kwargs) -> str:
            fetched_urls.append(url)
            if "qbitai.com" in url:
                return article_html
            raise TimeoutError("403 blocked")

        with mock.patch.object(fetch_news, "fetch_text", side_effect=fake_fetch):
            out, count = fetch_news.enrich_short_summaries(candidates, total_timeout=5.0)

        self.assertEqual(count, 1)
        self.assertIn("https://www.qbitai.com/2026/11/video-model.html", fetched_urls)
        self.assertNotIn("https://x.com/openai/status/12345", fetched_urls)
        self.assertNotIn("https://blog.google/technology/ai/long-summary/", fetched_urls)
        self.assertIn("CogVideo-Pro", out[0]["summary"])
        self.assertIn("Apache 2.0", out[0]["summary"])
        self.assertNotIn("顶部导航栏文字", out[0]["summary"])
        self.assertEqual(out[3]["summary"], "Original short summary.")


if __name__ == "__main__":
    unittest.main()
