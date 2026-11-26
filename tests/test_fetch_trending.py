"""Unit tests for scripts/fetch_trending.py."""

from __future__ import annotations

from datetime import date, datetime, timezone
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

import fetch_trending  # noqa: E402


SAMPLE_TRENDING_HTML = """<!DOCTYPE html>
<html lang="en">
<body>
  <div class="Box">
    <article class="Box-row">
      <div class="float-right d-flex">
        <a href="/login?return_to=%2Ftrending">Star</a>
      </div>
      <h2 class="h3 lh-condensed">
        <a class="Link" data-hydro-click="{}" href="/browser-use/browser-use">
          <svg aria-hidden="true" class="octicon octicon-repo mr-1"></svg>
          <span class="text-normal">
            browser-use /
          </span>
          browser-use
        </a>
      </h2>
      <p class="col-9 color-fg-muted my-1 pr-4">
        Make websites accessible for <em>AI agents</em> &amp; Vec&lt;T&gt; automation workflows.
      </p>
      <div class="f6 color-fg-muted mt-2">
        <span class="d-inline-block ml-0 mr-3">
          <span class="repo-language-color" style="background-color: #3572A5"></span>
          <span itemprop="programmingLanguage">Python</span>
        </span>
        <a class="Link Link--muted d-inline-block mr-3" href="/browser-use/browser-use/stargazers">
          <svg aria-hidden="true" class="octicon octicon-star"></svg>
          12,345
        </a>
        <a class="Link Link--muted d-inline-block mr-3" href="/browser-use/browser-use/forks">
          <svg aria-hidden="true" class="octicon octicon-repo-forked"></svg>
          987
        </a>
        <span class="d-inline-block mr-3">
          Built by <a href="/author1"><img src="a.png" alt="@author1"></a>
        </span>
        <span class="d-inline-block float-sm-right">
          <svg aria-hidden="true" class="octicon octicon-star"></svg>
          1,204 stars today
        </span>
      </div>
    </article>

    <article class="Box-row">
      <h2 class="h3 lh-condensed">
        <a class="Link" href="/deepseek-ai/DeepSeek-V3/">
          <span class="text-normal">deepseek-ai /</span>
          DeepSeek-V3
        </a>
      </h2>
      <div class="f6 color-fg-muted mt-2">
        <a class="Link Link--muted d-inline-block mr-3" href="/deepseek-ai/DeepSeek-V3/stargazers">
          85,420
        </a>
        <span class="d-inline-block float-sm-right">
          950 stars today
        </span>
      </div>
    </article>

    <article class="Box-row">
      <h2 class="h3 lh-condensed">
        <a class="Link" href="/browser-use/browser-use">duplicate / ignored</a>
      </h2>
    </article>
  </div>
</body>
</html>
"""


class TestFetchTrending(unittest.TestCase):
    def test_parse_trending_html_extracts_repo_metadata(self) -> None:
        repos = fetch_trending.parse_trending_html(SAMPLE_TRENDING_HTML)
        self.assertEqual(len(repos), 2)

        first = repos[0]
        self.assertEqual(first["repo"], "browser-use/browser-use")
        self.assertEqual(first["url"], "https://github.com/browser-use/browser-use")
        self.assertEqual(
            first["description"],
            "Make websites accessible for AI agents & Vec<T> automation workflows.",
        )
        self.assertEqual(first["language"], "Python")
        self.assertEqual(first["total_stars"], 12345)
        self.assertEqual(first["stars_today"], 1204)

        second = repos[1]
        self.assertEqual(second["repo"], "deepseek-ai/DeepSeek-V3")
        self.assertEqual(second["url"], "https://github.com/deepseek-ai/DeepSeek-V3")
        self.assertEqual(second["description"], "")
        self.assertEqual(second["language"], "")
        self.assertEqual(second["total_stars"], 85420)
        self.assertEqual(second["stars_today"], 950)

    def test_filter_trending_7day_cooldown_and_relaxation(self) -> None:
        today = date(2026, 11, 26)
        raw_repos = [
            {
                "repo": "org/fresh-1",
                "url": "https://github.com/org/fresh-1",
                "description": "Fresh repo 1",
                "language": "Python",
                "total_stars": 5000,
                "stars_today": 800,
            },
            {
                "repo": "org/day8-eligible",
                "url": "https://github.com/org/day8-eligible",
                "description": "Featured 7 days ago (day 8 today)",
                "language": "Rust",
                "total_stars": 4200,
                "stars_today": 700,
            },
            {
                "repo": "org/cooled-recent",
                "url": "https://github.com/org/cooled-recent",
                "description": "Featured yesterday",
                "language": "Go",
                "total_stars": 9000,
                "stars_today": 650,
            },
            {
                "repo": "org/cooled-oldest",
                "url": "https://github.com/org/cooled-oldest",
                "description": "Featured 6 days ago",
                "language": "TypeScript",
                "total_stars": 7000,
                "stars_today": 600,
            },
            {
                "repo": "org/cooled-mid",
                "url": "https://github.com/org/cooled-mid",
                "description": "Featured 4 days ago",
                "language": "C++",
                "total_stars": 6000,
                "stars_today": 550,
            },
            {
                "repo": "org/fresh-2",
                "url": "https://github.com/org/fresh-2",
                "description": "Fresh repo 2",
                "language": "Python",
                "total_stars": 3000,
                "stars_today": 500,
            },
            {
                "repo": "org/cooled-today",
                "url": "https://github.com/org/cooled-today",
                "description": "Featured today",
                "language": "Python",
                "total_stars": 8000,
                "stars_today": 450,
            },
            {
                "repo": "org/fresh-3",
                "url": "https://github.com/org/fresh-3",
                "description": "Fresh repo 3",
                "language": "Zig",
                "total_stars": 2000,
                "stars_today": 400,
            },
        ]

        seen_state = {
            "schema_version": 2,
            "news_items": {},
            "trending_repos": {
                "org/day8-eligible": {"last_date": "2026-11-19"},  # 7 days ago -> allowed
                "ORG/COOLED-RECENT": {"last_date": "2026-11-25"},  # 1 day ago -> cooldown
                "org/cooled-oldest": {"last_date": "2026-11-20"},  # 6 days ago -> cooldown (oldest)
                "org/cooled-mid": {"last_date": "2026-11-22"},     # 4 days ago -> cooldown (2nd oldest)
                "org/cooled-today": {"last_date": "2026-11-26"},   # 0 days ago -> cooldown (newest)
            },
        }

        # 4 eligible (fresh-1, day8-eligible, fresh-2, fresh-3) < 6 -> relax by adding
        # 2 oldest cooled repos: cooled-oldest (11-20) and cooled-mid (11-22).
        filtered = fetch_trending.filter_trending_candidates(
            raw_repos, today=today, seen_state=seen_state, cooldown_days=7
        )

        self.assertEqual(len(filtered), 6)
        self.assertEqual(
            [item["repo"] for item in filtered],
            [
                "org/fresh-1",
                "org/day8-eligible",
                "org/fresh-2",
                "org/fresh-3",
                "org/cooled-oldest",
                "org/cooled-mid",
            ],
        )
        self.assertEqual([item["id"] for item in filtered], ["G1", "G2", "G3", "G4", "G5", "G6"])
        self.assertEqual(
            [item["recently_featured"] for item in filtered],
            [False, False, False, False, True, True],
        )

        # When >= 6 eligible exist, cooled repos must NOT be added back
        extra_fresh = raw_repos + [
            {
                "repo": "org/fresh-4",
                "url": "https://github.com/org/fresh-4",
                "description": "Fresh 4",
                "language": "Python",
                "total_stars": 1500,
                "stars_today": 300,
            },
            {
                "repo": "org/fresh-5",
                "url": "https://github.com/org/fresh-5",
                "description": "Fresh 5",
                "language": "Python",
                "total_stars": 1400,
                "stars_today": 250,
            },
        ]
        strict_filtered = fetch_trending.filter_trending_candidates(
            extra_fresh, today=today, seen_state=seen_state, cooldown_days=7
        )
        self.assertEqual(len(strict_filtered), 6)
        self.assertTrue(all(not item["recently_featured"] for item in strict_filtered))
        self.assertNotIn("org/cooled-oldest", [item["repo"] for item in strict_filtered])

    def test_clean_readme_excerpt_removes_badges_images_and_code_blocks(self) -> None:
        raw_readme = """
<!-- Auto-generated header comment -->
<p align="center">
  <img src="https://example.com/logo.png" width="240" alt="Logo" />
</p>

# Awesome Agent Kit

[![CI Status](https://img.shields.io/badge/ci-passing-green.svg)](https://github.com/org/repo/actions)
[![License](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE) | ![Banner](docs/banner.png)

Awesome Agent Kit is a lightweight **framework** for building [autonomous workflows](https://example.com/docs) with zero external dependencies.

```python
from agent_kit import Runner
Runner().run("secret_code_block_marker")
```

~~~bash
pip install should-be-removed
~~~

<div align="center">
  <span>Supports streaming &amp; structured outputs.</span>
</div>

## Key Highlights
- Fast local execution with reproducible benchmarks.
- Built-in memory management and multi-tool orchestration.
""" + (" Extra detail sentence." * 80)

        cleaned = fetch_trending.clean_readme_excerpt(raw_readme, max_chars=240)
        self.assertLessEqual(len(cleaned), 240)
        self.assertIn("Awesome Agent Kit", cleaned)
        self.assertIn("autonomous workflows", cleaned)
        self.assertIn("Supports streaming & structured outputs.", cleaned)
        self.assertNotIn("img.shields.io", cleaned)
        self.assertNotIn("CI Status", cleaned)
        self.assertNotIn("Banner", cleaned)
        self.assertNotIn("<img", cleaned)
        self.assertNotIn("<div", cleaned)
        self.assertNotIn("secret_code_block_marker", cleaned)
        self.assertNotIn("should-be-removed", cleaned)
        self.assertNotIn("Auto-generated header", cleaned)

        # Short text should not be truncated
        short_clean = fetch_trending.clean_readme_excerpt("# Title\n\nSimple intro.", max_chars=100)
        self.assertIn("Title", short_clean)
        self.assertIn("Simple intro.", short_clean)
        self.assertFalse(short_clean.endswith("…"))

    def test_fallback_search_api_parsing(self) -> None:
        api_payload = {
            "total_count": 2,
            "items": [
                {
                    "full_name": "openai/swarm-kit",
                    "html_url": "https://github.com/openai/swarm-kit",
                    "description": "Lightweight multi-agent Vec<T> orchestration toolkit.",
                    "language": "Python",
                    "stargazers_count": 15430,
                },
                {
                    "full_name": "vercel/ai-sdk-next",
                    "html_url": "https://github.com/vercel/ai-sdk-next",
                    "description": None,
                    "language": None,
                    "stargazers_count": 8210,
                },
            ],
        }
        captured_calls: list[tuple[str, dict | None]] = []

        def fake_fetch_text(url: str, timeout: int = 15, retries: int = 2, headers: dict | None = None) -> str:
            captured_calls.append((url, headers))
            return json.dumps(api_payload)

        with mock.patch.dict(os.environ, {"GITHUB_TOKEN": "ghp_test_token_123"}, clear=False):
            with mock.patch.object(fetch_trending, "fetch_text", side_effect=fake_fetch_text):
                results = fetch_trending.fetch_fallback_github_search(date(2026, 11, 26))

        self.assertEqual(len(captured_calls), 1)
        called_url, called_headers = captured_calls[0]
        self.assertIn("https://api.github.com/search/repositories", called_url)
        self.assertIn("2026-11-19", called_url)
        self.assertIn("sort=stars", called_url)
        self.assertIsNotNone(called_headers)
        assert called_headers is not None
        self.assertEqual(called_headers.get("Authorization"), "Bearer ghp_test_token_123")

        self.assertEqual(len(results), 2)
        self.assertEqual(
            results[0],
            {
                "id": "G1",
                "repo": "openai/swarm-kit",
                "url": "https://github.com/openai/swarm-kit",
                "description": "Lightweight multi-agent Vec<T> orchestration toolkit.",
                "language": "Python",
                "total_stars": 15430,
                "stars_today": 0,
                "readme_excerpt": "",
                "recently_featured": False,
            },
        )
        self.assertEqual(results[1]["id"], "G2")
        self.assertEqual(results[1]["description"], "")
        self.assertEqual(results[1]["language"], "")
        self.assertEqual(results[1]["total_stars"], 8210)

        # Without GITHUB_TOKEN, Authorization header must be omitted
        captured_calls.clear()
        env_without_token = {k: v for k, v in os.environ.items() if k != "GITHUB_TOKEN"}
        with mock.patch.dict(os.environ, env_without_token, clear=True):
            with mock.patch.object(fetch_trending, "fetch_text", side_effect=fake_fetch_text):
                fetch_trending.fetch_fallback_github_search(date(2026, 11, 26))
        self.assertEqual(len(captured_calls), 1)
        self.assertNotIn("Authorization", captured_calls[0][1] or {})

    def test_readme_fetch_fallback_filenames_and_limit(self) -> None:
        requested_urls: list[str] = []

        def fake_fetch_text(url: str, timeout: int = 10, retries: int = 1, headers: dict | None = None) -> str:
            requested_urls.append(url)
            if url.endswith("/org/repo-a/HEAD/README.md"):
                return "# Repo A\n\nFirst repo summary."
            if url.endswith("/org/repo-b/HEAD/README.md"):
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)
            if url.endswith("/org/repo-b/HEAD/readme.md"):
                return "# Repo B\n\nLowercase readme works."
            raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

        candidates = [
            {
                "id": "G1",
                "repo": "org/repo-a",
                "url": "https://github.com/org/repo-a",
                "description": "",
                "language": "Python",
                "total_stars": 100,
                "stars_today": 10,
                "readme_excerpt": "",
                "recently_featured": False,
            },
            {
                "id": "G2",
                "repo": "org/repo-b",
                "url": "https://github.com/org/repo-b",
                "description": "",
                "language": "Rust",
                "total_stars": 90,
                "stars_today": 9,
                "readme_excerpt": "",
                "recently_featured": False,
            },
            {
                "id": "G3",
                "repo": "org/repo-c",
                "url": "https://github.com/org/repo-c",
                "description": "",
                "language": "Go",
                "total_stars": 80,
                "stars_today": 8,
                "readme_excerpt": "",
                "recently_featured": False,
            },
        ]

        with mock.patch.object(fetch_trending, "fetch_text", side_effect=fake_fetch_text):
            enriched, attempted, fetched = fetch_trending.enrich_with_readmes(
                candidates, max_readme_fetch=2, readme_max_chars=500, max_workers=2
            )

        self.assertEqual(attempted, 2)
        self.assertEqual(fetched, 2)
        self.assertIn("First repo summary.", enriched[0]["readme_excerpt"])
        self.assertIn("Lowercase readme works.", enriched[1]["readme_excerpt"])
        self.assertEqual(enriched[2]["readme_excerpt"], "")
        self.assertFalse(any("repo-c" in u for u in requested_urls))

    def test_cli_trending_and_fallback_modes(self) -> None:
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            sources_path = tmp / "sources.json"
            state_path = tmp / "seen.json"
            out_path = tmp / "candidates_trending.json"
            meta_path = tmp / "trending_meta.json"

            sources_path.write_text(
                json.dumps(
                    {
                        "news_sources": [],
                        "github_trending": {
                            "url": "https://github.com/trending?since=daily",
                            "max_readme_fetch": 2,
                            "readme_max_chars": 300,
                            "cooldown_days": 7,
                            "fallback_search": True,
                        },
                    }
                ),
                encoding="utf-8",
            )
            state_path.write_text(
                json.dumps({"schema_version": 2, "news_items": {}, "trending_repos": {}}),
                encoding="utf-8",
            )

            # Case 1: Normal trending mode
            def fake_trending_ok(url: str, **kwargs) -> str:
                if "github.com/trending" in url:
                    return SAMPLE_TRENDING_HTML
                if "browser-use/browser-use/HEAD/README.md" in url:
                    return "# Browser Use\n\nControl browsers with AI agents."
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

            with mock.patch.object(fetch_trending, "fetch_text", side_effect=fake_trending_ok):
                exit_code = fetch_trending.main(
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
            self.assertEqual(meta["mode"], "trending")
            self.assertEqual(meta["date"], "2026-11-26")
            self.assertEqual(meta["candidate_count"], 2)
            self.assertEqual(len(candidates), 2)
            self.assertEqual(candidates[0]["id"], "G1")
            self.assertIn("Control browsers with AI agents.", candidates[0]["readme_excerpt"])
            self.assertEqual(candidates[1]["readme_excerpt"], "")

            # Case 2: Trending fails -> fallback_search mode
            def fake_trending_fail_search_ok(url: str, **kwargs) -> str:
                if "github.com/trending" in url:
                    raise urllib.error.URLError("network down")
                if "api.github.com/search/repositories" in url:
                    return json.dumps(
                        {
                            "items": [
                                {
                                    "full_name": "demo/fallback-repo",
                                    "html_url": "https://github.com/demo/fallback-repo",
                                    "description": "Fallback AI repo",
                                    "language": "Python",
                                    "stargazers_count": 3210,
                                }
                            ]
                        }
                    )
                if "demo/fallback-repo/HEAD/README.md" in url:
                    return "# Fallback\n\nWorks when trending is down."
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

            with mock.patch.object(
                fetch_trending, "fetch_text", side_effect=fake_trending_fail_search_ok
            ):
                exit_code = fetch_trending.main(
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
            candidates_fb = json.loads(out_path.read_text(encoding="utf-8"))
            meta_fb = json.loads(meta_path.read_text(encoding="utf-8"))
            self.assertEqual(meta_fb["mode"], "fallback_search")
            self.assertEqual(len(candidates_fb), 1)
            self.assertEqual(candidates_fb[0]["id"], "G1")
            self.assertEqual(candidates_fb[0]["repo"], "demo/fallback-repo")
            self.assertIn("Works when trending is down.", candidates_fb[0]["readme_excerpt"])

            # Case 3: Trending parses 0 repos (HTML changed) -> fallback_search mode
            def fake_trending_zero_search_ok(url: str, **kwargs) -> str:
                if "github.com/trending" in url:
                    return "<html><body><div>No Box-row articles here</div></body></html>"
                if "api.github.com/search/repositories" in url:
                    return json.dumps(
                        {
                            "items": [
                                {
                                    "full_name": "demo/html-change-fallback",
                                    "html_url": "https://github.com/demo/html-change-fallback",
                                    "description": "Triggered when HTML yields 0 repos",
                                    "language": "Rust",
                                    "stargazers_count": 500,
                                }
                            ]
                        }
                    )
                raise urllib.error.HTTPError(url, 404, "Not Found", {}, None)

            with mock.patch.object(
                fetch_trending, "fetch_text", side_effect=fake_trending_zero_search_ok
            ):
                exit_code = fetch_trending.main(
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
            self.assertEqual(
                json.loads(meta_path.read_text(encoding="utf-8"))["mode"],
                "fallback_search",
            )

            # Case 4: Both fail -> mode "empty" without crashing
            with mock.patch.object(
                fetch_trending, "fetch_text", side_effect=urllib.error.URLError("all down")
            ):
                exit_code = fetch_trending.main(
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
            self.assertEqual(json.loads(out_path.read_text(encoding="utf-8")), [])
            self.assertEqual(json.loads(meta_path.read_text(encoding="utf-8"))["mode"], "empty")

            # Case 5: Omitting --date defaults to Beijing date
            fake_utc_now = datetime(2026, 11, 25, 20, 0, 0, tzinfo=timezone.utc)

            class _FakeDatetime(datetime):
                @classmethod
                def now(cls, tz=None):
                    return fake_utc_now.astimezone(tz) if tz else fake_utc_now.replace(tzinfo=None)

            with mock.patch.object(fetch_trending, "datetime", _FakeDatetime):
                with mock.patch.object(
                    fetch_trending, "fetch_text", side_effect=urllib.error.URLError("offline")
                ):
                    exit_code = fetch_trending.main(
                        [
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
            self.assertEqual(
                json.loads(meta_path.read_text(encoding="utf-8"))["date"],
                "2026-11-26",
            )


if __name__ == "__main__":
    unittest.main()
