"""GitHub Daily Trending and README fetcher (pure Python stdlib)."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import os
from pathlib import Path
import re
import sys
import threading
import time
import urllib.error
import urllib.parse

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from common import (  # noqa: E402
    fetch_text,
    load_seen_state,
    load_sources_config,
    strip_html,
)

BEIJING_TZ = timezone(timedelta(hours=8))
DEFAULT_TRENDING_URL = "https://github.com/trending?since=daily"
GITHUB_SEARCH_API_URL = "https://api.github.com/search/repositories"
DEFAULT_MAX_README_FETCH = 12
DEFAULT_README_MAX_CHARS = 1000
MAX_README_RAW_CHARS = 65536
DEFAULT_COOLDOWN_DAYS = 7
MIN_TRENDING_CANDIDATES = 6
MAX_DESCRIPTION_LEN = 320
README_CANDIDATE_FILENAMES = ("README.md", "readme.md", "Readme.md")
TRENDING_REQUEST_HEADERS = {"Accept-Language": "en-US,en;q=0.9"}

_VOID_HTML_TAGS = frozenset(
    {
        "area",
        "base",
        "br",
        "col",
        "embed",
        "hr",
        "img",
        "input",
        "link",
        "meta",
        "param",
        "source",
        "track",
        "wbr",
    }
)

_P_CLOSING_BLOCK_TAGS = frozenset(
    {
        "address",
        "article",
        "aside",
        "blockquote",
        "details",
        "div",
        "dl",
        "fieldset",
        "figcaption",
        "figure",
        "footer",
        "form",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "header",
        "hgroup",
        "hr",
        "main",
        "menu",
        "nav",
        "ol",
        "p",
        "pre",
        "section",
        "table",
        "ul",
    }
)

_RESERVED_GITHUB_OWNERS = frozenset(
    {
        "about",
        "account",
        "apps",
        "collections",
        "contact",
        "customer-stories",
        "enterprise",
        "events",
        "explore",
        "features",
        "issues",
        "join",
        "login",
        "logout",
        "marketplace",
        "new",
        "notifications",
        "orgs",
        "pricing",
        "pulls",
        "search",
        "security",
        "settings",
        "signup",
        "site",
        "sponsors",
        "team",
        "topics",
        "trending",
        "users",
    }
)

_VALID_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")
_NON_NEG_INT_STR_RE = re.compile(r"^\+?\d[\d,]*$")
_STAR_NUMBER_RE = re.compile(r"(?<![-\w])(\d[\d,]*(?:\.\d+)?)\s*([kKmM])?(?![\w])")
_STARS_PERIOD_RE = re.compile(
    r"(?<![-\w])(\d[\d,]*(?:\.\d+)?)\s*([kKmM])?\s+stars?\s+(?:today|this\s+week|this\s+month)",
    flags=re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"\s+")

_FENCE_OPEN_RE = re.compile(r"^[ \t]{0,3}(`{3,}|~{3,})")
_HTML_NONCONTENT_BLOCK_RE = re.compile(
    r"<(svg|picture)\b[^>]*>.*?</\1>",
    flags=re.IGNORECASE | re.DOTALL,
)
_HTML_BLOCK_BREAK_RE = re.compile(
    r"</?(?:p|div|br|li|ul|ol|tr|td|th|h[1-6]|blockquote|section|article|hr|header|footer|details|summary)\b[^>]*>",
    flags=re.IGNORECASE,
)

# Markdown badge/image patterns (badge links first, then standalone images)
_MD_BADGE_INLINE_RE = re.compile(
    r"\[\s*!\[[^\]]*\]\([^)\n]*\)\s*\]\([^)\n]*\)"
)
_MD_BADGE_REF_IMG_INLINE_LINK_RE = re.compile(
    r"\[\s*!\[[^\]]*\]\[[^\]]*\]\s*\]\([^)\n]*\)"
)
_MD_BADGE_INLINE_IMG_REF_LINK_RE = re.compile(
    r"\[\s*!\[[^\]]*\]\([^)\n]*\)\s*\]\[[^\]]*\]"
)
_MD_BADGE_REF_BOTH_RE = re.compile(
    r"\[\s*!\[[^\]]*\]\[[^\]]*\]\s*\]\[[^\]]*\]"
)
_MD_IMAGE_INLINE_RE = re.compile(r"!\[[^\]]*\]\([^)\n]*\)")
_MD_IMAGE_REF_RE = re.compile(r"!\[[^\]]*\]\[[^\]]*\]")
_MD_REF_DEF_RE = re.compile(
    r"^[ \t]{0,3}\[[^\]]+\]:[ \t]*(?:<[^>\s]+>|(?:https?://|mailto:|/|#|\./|\.\./)\S+)(?:[ \t]+.*)?$",
    flags=re.MULTILINE | re.IGNORECASE,
)

# Markdown inline/block formatting cleanup
_MD_LINK_INLINE_RE = re.compile(r"\[([^\]]+)\]\([^)\n]+\)")
_MD_LINK_REF_RE = re.compile(r"\[([^\]]+)\]\[[^\]]*\]")
_MD_HEADING_PREFIX_RE = re.compile(r"^[ \t]*#{1,6}[ \t]+")
_MD_BLOCKQUOTE_PREFIX_RE = re.compile(r"^[ \t]*>[ \t]*")
_MD_HR_RE = re.compile(r"^[ \t]*(?:[-*_][ \t]*){3,}$")
_MD_TABLE_SEP_RE = re.compile(r"^[ \t]*\|?[\s:\-|+]+\|?[ \t]*$")
_MD_BOLD_RE = re.compile(r"(\*\*|__)(.*?)\1")
_MD_INLINE_CODE_RE = re.compile(r"(`+)([^`\n]+?)\1")
_NOISE_ONLY_LINE_RE = re.compile(r"^[\s|\-*•·/\\=_~]+$")

_NL_SENTINEL = "\x00NL\x00"


def _coerce_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value).strip()[:10], "%Y-%m-%d").date()


def _parse_non_negative_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value if value >= 0 else default
    if isinstance(value, float):
        return int(value) if value >= 0 else default
    if isinstance(value, str):
        stripped = value.strip()
        if not stripped or not _NON_NEG_INT_STR_RE.match(stripped):
            return default
        try:
            parsed = int(stripped.replace(",", ""))
        except ValueError:
            return default
        return parsed if parsed >= 0 else default
    return default


def _parse_star_count(raw: str, default: int = 0) -> int:
    if not isinstance(raw, str):
        return default
    stripped = raw.strip()
    if not stripped or stripped.startswith("-"):
        return default
    match = _STAR_NUMBER_RE.search(stripped)
    if not match:
        return default
    num_str = match.group(1).replace(",", "")
    suffix = (match.group(2) or "").lower()
    try:
        val = float(num_str)
    except ValueError:
        return default
    if suffix == "k":
        val *= 1_000
    elif suffix == "m":
        val *= 1_000_000
    return max(0, int(round(val)))


def _parse_star_value(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value if value >= 0 else default
    if isinstance(value, float):
        return int(value) if value >= 0 else default
    if isinstance(value, str):
        return _parse_star_count(value, default=default)
    return default


def _clean_plain_text(raw: str, max_len: int = MAX_DESCRIPTION_LEN) -> str:
    if not isinstance(raw, str) or not raw:
        return ""
    cleaned = _WHITESPACE_RE.sub(" ", raw.replace("\xa0", " ")).strip()
    if max_len > 0 and len(cleaned) > max_len:
        if max_len == 1:
            return cleaned[:1]
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _is_valid_repo_slug(slug: str) -> bool:
    if not isinstance(slug, str) or not _VALID_SLUG_RE.match(slug):
        return False
    owner, name = slug.split("/", 1)
    if owner in (".", "..") or name in (".", ".."):
        return False
    return True


def _extract_repo_slug(href: str) -> str:
    if not isinstance(href, str):
        return ""
    cleaned = href.strip()
    if not cleaned:
        return ""
    parsed = urllib.parse.urlsplit(cleaned)
    if parsed.scheme and parsed.scheme.lower() not in ("http", "https"):
        return ""
    if parsed.netloc and parsed.netloc.lower() not in ("github.com", "www.github.com"):
        return ""
    segments = [seg for seg in parsed.path.strip("/").split("/") if seg]
    if len(segments) != 2:
        return ""
    owner, name = segments[0], segments[1]
    if owner.lower() in _RESERVED_GITHUB_OWNERS:
        return ""
    candidate = f"{owner}/{name}"
    if not _is_valid_repo_slug(candidate):
        return ""
    return candidate


def _is_stargazers_href(href: str) -> bool:
    if not isinstance(href, str) or not href.strip():
        return False
    parsed = urllib.parse.urlsplit(href.strip())
    if parsed.scheme and parsed.scheme.lower() not in ("http", "https"):
        return False
    if parsed.netloc and parsed.netloc.lower() not in ("github.com", "www.github.com"):
        return False
    path = parsed.path.rstrip("/").lower()
    return path.endswith("/stargazers")


class _GitHubTrendingParser(HTMLParser):
    """HTMLParser that extracts repository rows from GitHub Trending <article class='Box-row'>."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.repos: list[dict] = []

        self._ignored_depth = 0
        self._in_article = False
        self._article_depth = 0
        self._current: dict | None = None

        self._in_h2 = False
        self._h2_depth = 0
        self._in_p = False
        self._p_depth = 0
        self._p_parts: list[str] = []

        self._in_stargazers_a = False
        self._stargazers_parts: list[str] = []

        # Stack of open <span> elements inside an article
        self._span_stack: list[dict] = []

    def _start_box_row_article(self) -> None:
        self._in_article = True
        self._article_depth = 1
        self._current = {
            "repo": "",
            "description": "",
            "language": "",
            "total_stars": 0,
            "stars_today": 0,
            "_stars_today_from_float": False,
        }
        self._in_h2 = False
        self._h2_depth = 0
        self._in_p = False
        self._p_depth = 0
        self._p_parts = []
        self._in_stargazers_a = False
        self._stargazers_parts = []
        self._span_stack = []

    def _flush_current_p(self) -> None:
        if not self._in_p:
            return
        if self._current is not None and not self._current["description"]:
            desc = _clean_plain_text("".join(self._p_parts), max_len=MAX_DESCRIPTION_LEN)
            if desc:
                self._current["description"] = desc
        self._in_p = False
        self._p_depth = 0
        self._p_parts = []

    def _flush_stargazers_a(self) -> None:
        if not self._in_stargazers_a:
            return
        if self._current is not None and self._current["total_stars"] == 0:
            raw_stars = "".join(self._stargazers_parts)
            self._current["total_stars"] = _parse_star_count(raw_stars, default=0)
        self._in_stargazers_a = False
        self._stargazers_parts = []

    def _flush_current_article(self) -> None:
        self._flush_current_p()
        self._flush_stargazers_a()
        if self._current is not None and self._current["repo"]:
            self.repos.append(
                {
                    "repo": self._current["repo"],
                    "url": f"https://github.com/{self._current['repo']}",
                    "description": self._current["description"],
                    "language": self._current["language"],
                    "total_stars": self._current["total_stars"],
                    "stars_today": self._current["stars_today"],
                }
            )
        self._in_article = False
        self._article_depth = 0
        self._current = None
        self._in_h2 = False
        self._h2_depth = 0
        self._span_stack = []

    def close(self) -> None:
        super().close()
        if self._in_article:
            self._flush_current_article()

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        is_void = tag_l in _VOID_HTML_TAGS

        if tag_l in ("script", "style", "svg"):
            if not is_void:
                self._ignored_depth += 1
            return
        if self._ignored_depth > 0:
            return

        classes = {c.lower() for c in attr_map.get("class", "").split() if c}

        if not self._in_article:
            if tag_l == "article" and "box-row" in classes:
                self._start_box_row_article()
            return

        # Handle nested or unclosed <article>
        if tag_l == "article":
            if "box-row" in classes:
                self._flush_current_article()
                self._start_box_row_article()
            else:
                self._article_depth += 1
            return

        if self._current is None:
            return

        # Implicitly close unclosed <p> when a block-level tag starts
        if self._in_p and tag_l in _P_CLOSING_BLOCK_TAGS:
            self._flush_current_p()

        # Implicitly close unclosed stargazers <a> on new <a> or block tag
        if self._in_stargazers_a and (tag_l == "a" or tag_l in _P_CLOSING_BLOCK_TAGS):
            self._flush_stargazers_a()

        # Track <h2> strictly on tag_l == "h2"
        if tag_l == "h2":
            if not self._in_h2:
                self._in_h2 = True
                self._h2_depth = 1
            else:
                self._h2_depth += 1
            return
        if self._in_h2:
            if tag_l == "a" and not self._current["repo"]:
                slug = _extract_repo_slug(attr_map.get("href", ""))
                if slug:
                    self._current["repo"] = slug
            return

        # Track <p> strictly on tag_l == "p"
        if tag_l == "p":
            if not self._in_p and not self._current["description"]:
                self._in_p = True
                self._p_depth = 1
                self._p_parts = []
            elif self._in_p:
                self._p_depth += 1
            return
        if self._in_p:
            if tag_l == "br":
                self._p_parts.append(" ")
            return

        # Track <a href=".../stargazers"> strictly on tag_l == "a"
        if tag_l == "a" and _is_stargazers_href(attr_map.get("href", "")):
            self._in_stargazers_a = True
            self._stargazers_parts = []
            return
        if self._in_stargazers_a:
            return

        # Track <span> stack for language and stars_today
        if tag_l == "span":
            itemprop = attr_map.get("itemprop", "").strip().lower()
            self._span_stack.append(
                {
                    "is_lang": itemprop == "programminglanguage",
                    "is_float_right": "float-sm-right" in classes or "float-right" in classes,
                    "parts": [],
                }
            )

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()

        if tag_l in ("script", "style", "svg"):
            if self._ignored_depth > 0:
                self._ignored_depth -= 1
            return
        if self._ignored_depth > 0 or not self._in_article:
            return

        if tag_l == "article":
            self._article_depth -= 1
            if self._article_depth <= 0:
                self._flush_current_article()
            return

        if tag_l == "h2" and self._in_h2:
            self._h2_depth -= 1
            if self._h2_depth <= 0:
                self._in_h2 = False
                self._h2_depth = 0
            return

        if tag_l == "p" and self._in_p:
            self._p_depth -= 1
            if self._p_depth <= 0:
                self._flush_current_p()
            return

        if tag_l == "a" and self._in_stargazers_a:
            self._flush_stargazers_a()
            return

        if (
            tag_l == "span"
            and not self._in_h2
            and not self._in_p
            and not self._in_stargazers_a
            and self._span_stack
        ):
            span_ctx = self._span_stack.pop()
            text = _WHITESPACE_RE.sub(" ", "".join(span_ctx["parts"])).strip()
            if self._current is not None and text:
                if span_ctx["is_lang"] and not self._current["language"]:
                    self._current["language"] = text
                else:
                    match = _STARS_PERIOD_RE.search(text)
                    if match:
                        parsed_today = _parse_star_count(match.group(0), default=0)
                        if span_ctx["is_float_right"] or not self._current["_stars_today_from_float"]:
                            self._current["stars_today"] = parsed_today
                            if span_ctx["is_float_right"]:
                                self._current["_stars_today_from_float"] = True

    def handle_data(self, data: str) -> None:
        if self._ignored_depth > 0 or not self._in_article or not data:
            return
        if self._in_p:
            self._p_parts.append(data)
            return
        if self._in_stargazers_a:
            self._stargazers_parts.append(data)
            return
        if self._span_stack:
            for span_ctx in self._span_stack:
                span_ctx["parts"].append(data)


def parse_trending_html(html_text: str) -> list[dict]:
    """Parse GitHub Trending HTML (<article class='Box-row'>) into repo metadata dicts."""
    if not isinstance(html_text, str) or not html_text.strip():
        return []

    parser = _GitHubTrendingParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        return []

    deduped: list[dict] = []
    seen_slugs: set[str] = set()
    for item in parser.repos:
        slug_key = item["repo"].lower()
        if slug_key in seen_slugs:
            continue
        seen_slugs.add(slug_key)
        deduped.append(item)
    return deduped


def _strip_fenced_code_blocks(text: str) -> str:
    """Remove ``` and ~~~ fenced code blocks line-by-line (CommonMark backtick rule)."""
    kept_lines: list[str] = []
    in_fence = False
    fence_char = ""
    fence_len = 0

    for line in text.split("\n"):
        if not in_fence:
            match = _FENCE_OPEN_RE.match(line)
            if match:
                marker = match.group(1)
                candidate_char = marker[0]
                rest = line[match.end() :]
                # CommonMark: backtick fence info string cannot contain backticks
                if candidate_char == "`" and "`" in rest:
                    kept_lines.append(line)
                    continue
                fence_char = candidate_char
                fence_len = len(marker)
                in_fence = True
                continue
            kept_lines.append(line)
        else:
            stripped = line.strip()
            if len(stripped) >= fence_len and set(stripped) == {fence_char}:
                in_fence = False
                fence_char = ""
                fence_len = 0
            continue

    return "\n".join(kept_lines)


def clean_readme_excerpt(markdown_text: str, max_chars: int = DEFAULT_README_MAX_CHARS) -> str:
    """Clean README Markdown by stripping code blocks, badges, images, and HTML, then truncate."""
    if not isinstance(markdown_text, str) or not markdown_text.strip():
        return ""

    effective_max_chars = (
        max_chars
        if isinstance(max_chars, int) and not isinstance(max_chars, bool) and max_chars > 0
        else DEFAULT_README_MAX_CHARS
    )

    # Cap raw input before regex passes to guard against multi-MB awesome-* READMEs
    raw = markdown_text[:MAX_README_RAW_CHARS]
    text = raw.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n")

    # 1. Strip fenced code blocks first so HTML/markdown inside code is never leaked
    text = _strip_fenced_code_blocks(text)

    # 2. Protect inline code spans (e.g. `Vec<T>`) before HTML tag stripping
    inline_codes: list[str] = []

    def _stash_inline_code(match: re.Match[str]) -> str:
        code_body = match.group(2).strip()
        idx = len(inline_codes)
        inline_codes.append(code_body)
        return f"\x00IC{idx}\x00"

    text = _MD_INLINE_CODE_RE.sub(_stash_inline_code, text)

    # 3. Strip Markdown badge links, images, and URL reference definitions
    text = _MD_BADGE_INLINE_RE.sub("", text)
    text = _MD_BADGE_REF_IMG_INLINE_LINK_RE.sub("", text)
    text = _MD_BADGE_INLINE_IMG_REF_LINK_RE.sub("", text)
    text = _MD_BADGE_REF_BOTH_RE.sub("", text)
    text = _MD_IMAGE_INLINE_RE.sub("", text)
    text = _MD_IMAGE_REF_RE.sub("", text)
    text = _MD_REF_DEF_RE.sub("", text)

    # 4. Strip <svg>/<picture> blocks, encode line breaks, then run a single common.strip_html pass
    text = _HTML_NONCONTENT_BLOCK_RE.sub(" ", text)
    text = _HTML_BLOCK_BREAK_RE.sub("\n", text)
    text = text.replace("\n", f" {_NL_SENTINEL} ")
    text = strip_html(text, max_len=0)

    # 5. Simplify remaining Markdown syntax, restore protected inline code, drop noise lines
    cleaned_lines: list[str] = []
    for raw_line in text.split(_NL_SENTINEL):
        line = raw_line.strip()
        if not line:
            continue
        if _MD_HR_RE.match(line) or _MD_TABLE_SEP_RE.match(line):
            continue
        line = _MD_LINK_INLINE_RE.sub(r"\1", line)
        line = _MD_LINK_REF_RE.sub(r"\1", line)
        line = _MD_BOLD_RE.sub(r"\2", line)
        line = _MD_HEADING_PREFIX_RE.sub("", line)
        line = _MD_BLOCKQUOTE_PREFIX_RE.sub("", line)
        if inline_codes:
            line = re.sub(
                r"\x00IC(\d+)\x00",
                lambda m: inline_codes[int(m.group(1))],
                line,
            )
        line = _WHITESPACE_RE.sub(" ", line).strip()
        if not line or _NOISE_ONLY_LINE_RE.match(line):
            continue
        cleaned_lines.append(line)

    result = "\n".join(cleaned_lines).strip()
    if len(result) > effective_max_chars:
        if effective_max_chars == 1:
            return result[:1]
        return result[: effective_max_chars - 1].rstrip() + "…"
    return result


def _extract_seen_repo_dates(seen_state: dict | None) -> dict[str, date]:
    seen_dates: dict[str, date] = {}
    if not isinstance(seen_state, dict):
        return seen_dates

    trending_repos = seen_state.get("trending_repos")
    if not isinstance(trending_repos, dict):
        return seen_dates

    for raw_repo, meta in trending_repos.items():
        if not isinstance(raw_repo, str) or not raw_repo.strip():
            continue
        raw_date = ""
        if isinstance(meta, dict):
            raw_date = str(meta.get("last_date") or meta.get("date") or "").strip()
        elif isinstance(meta, str):
            raw_date = meta.strip()
        if not raw_date:
            continue
        try:
            parsed_date = _coerce_date(raw_date)
        except ValueError:
            continue
        repo_key = raw_repo.strip().lower()
        existing = seen_dates.get(repo_key)
        if existing is None or parsed_date > existing:
            seen_dates[repo_key] = parsed_date

    return seen_dates


def _normalize_repo_record(item: dict, *, recently_featured: bool) -> dict | None:
    if not isinstance(item, dict):
        return None
    repo = str(item.get("repo") or "").strip().strip("/")
    if not _is_valid_repo_slug(repo):
        return None
    url = str(item.get("url") or "").strip() or f"https://github.com/{repo}"
    description = _clean_plain_text(str(item.get("description") or ""), max_len=MAX_DESCRIPTION_LEN)
    language = str(item.get("language") or "").strip()
    total_stars = _parse_star_value(item.get("total_stars"), default=0)
    stars_today = _parse_star_value(item.get("stars_today"), default=0)
    readme_excerpt = str(item.get("readme_excerpt") or "")
    return {
        "repo": repo,
        "url": url,
        "description": description,
        "language": language,
        "total_stars": total_stars,
        "stars_today": stars_today,
        "readme_excerpt": readme_excerpt,
        "recently_featured": bool(recently_featured),
    }


def filter_trending_candidates(
    repos: list[dict],
    today: date,
    seen_state: dict,
    cooldown_days: int = DEFAULT_COOLDOWN_DAYS,
) -> list[dict]:
    """Filter repos by cooldown window, relaxing to oldest cooled repos if fewer than 6 remain."""
    today_date = _coerce_date(today)
    cooldown = max(0, int(cooldown_days))
    seen_dates = _extract_seen_repo_dates(seen_state)

    eligible: list[dict] = []
    cooled_down: list[tuple[date, int, dict]] = []
    seen_in_batch: set[str] = set()

    for idx, raw_item in enumerate(repos):
        normalized = _normalize_repo_record(raw_item, recently_featured=False)
        if normalized is None:
            continue
        repo_key = normalized["repo"].lower()
        if repo_key in seen_in_batch:
            continue
        seen_in_batch.add(repo_key)

        last_date = seen_dates.get(repo_key)
        if last_date is not None and 0 <= (today_date - last_date).days < cooldown:
            cooled_down.append((last_date, idx, normalized))
        else:
            eligible.append(normalized)

    if len(eligible) < MIN_TRENDING_CANDIDATES and cooled_down:
        cooled_down.sort(key=lambda tup: (tup[0], tup[1]))
        needed = MIN_TRENDING_CANDIDATES - len(eligible)
        for _, _, item in cooled_down[:needed]:
            relaxed_item = dict(item)
            relaxed_item["recently_featured"] = True
            eligible.append(relaxed_item)

    numbered: list[dict] = []
    for idx, item in enumerate(eligible, start=1):
        numbered.append(
            {
                "id": f"G{idx}",
                "repo": item["repo"],
                "url": item["url"],
                "description": item["description"],
                "language": item["language"],
                "total_stars": item["total_stars"],
                "stars_today": item["stars_today"],
                "readme_excerpt": item["readme_excerpt"],
                "recently_featured": item["recently_featured"],
            }
        )
    return numbered


def _query_github_search(query: str, headers: dict[str, str]) -> list[dict]:
    params = urllib.parse.urlencode(
        {
            "q": query,
            "sort": "stars",
            "order": "desc",
            "per_page": 20,
        }
    )
    url = f"{GITHUB_SEARCH_API_URL}?{params}"
    raw_body = fetch_text(url, headers=headers)
    payload = json.loads(raw_body)
    items = payload.get("items") if isinstance(payload, dict) else None
    if not isinstance(items, list):
        return []

    parsed: list[dict] = []
    for entry in items:
        if not isinstance(entry, dict):
            continue
        full_name = str(entry.get("full_name") or "").strip().strip("/")
        if not _is_valid_repo_slug(full_name):
            continue
        html_url = str(entry.get("html_url") or "").strip() or f"https://github.com/{full_name}"
        description = _clean_plain_text(
            str(entry.get("description") or ""), max_len=MAX_DESCRIPTION_LEN
        )
        language = str(entry.get("language") or "").strip()
        total_stars = _parse_star_value(entry.get("stargazers_count"), default=0)
        parsed.append(
            {
                "repo": full_name,
                "url": html_url,
                "description": description,
                "language": language,
                "total_stars": total_stars,
                "stars_today": 0,
                "readme_excerpt": "",
                "recently_featured": False,
            }
        )
    return parsed


def fetch_fallback_github_search(today: date) -> list[dict]:
    """Fallback to GitHub Search API: prefer newly created (14d), backfill with recently pushed (7d)."""
    today_date = _coerce_date(today)
    created_since = (today_date - timedelta(days=14)).isoformat()
    pushed_since = (today_date - timedelta(days=7)).isoformat()

    headers: dict[str, str] = {
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
    }
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"

    combined: list[dict] = []
    seen_slugs: set[str] = set()

    def _extend_unique(records: list[dict]) -> None:
        for rec in records:
            slug_key = rec["repo"].lower()
            if slug_key in seen_slugs:
                continue
            seen_slugs.add(slug_key)
            combined.append(rec)

    primary = _query_github_search(f"created:>={created_since} stars:>=20", headers)
    _extend_unique(primary)

    if len(combined) < MIN_TRENDING_CANDIDATES:
        try:
            secondary = _query_github_search(f"pushed:>={pushed_since} stars:>=50", headers)
        except urllib.error.HTTPError as exc:
            if combined:
                exc.close()
                secondary = []
            else:
                raise
        except Exception:
            if combined:
                secondary = []
            else:
                raise
        _extend_unique(secondary)

    return [
        {"id": f"G{idx}", **rec}
        for idx, rec in enumerate(combined, start=1)
    ]


def fetch_readme_excerpt(
    repo: str,
    max_chars: int = DEFAULT_README_MAX_CHARS,
) -> str:
    """Fetch and clean a repository's README from raw.githubusercontent.com without failing."""
    slug = str(repo or "").strip().strip("/")
    if not _is_valid_repo_slug(slug):
        return ""

    effective_max_chars = (
        max_chars
        if isinstance(max_chars, int) and not isinstance(max_chars, bool) and max_chars > 0
        else DEFAULT_README_MAX_CHARS
    )

    for filename in README_CANDIDATE_FILENAMES:
        raw_url = f"https://raw.githubusercontent.com/{slug}/HEAD/{filename}"
        try:
            content = fetch_text(raw_url, timeout=10, retries=1)
        except urllib.error.HTTPError as exc:
            status_code = exc.code
            exc.close()
            if status_code == 404:
                continue
            break
        except Exception:
            break
        if isinstance(content, str) and content.strip():
            return clean_readme_excerpt(content, max_chars=effective_max_chars)
        break
    return ""


def enrich_with_readmes(
    candidates: list[dict],
    max_readme_fetch: int = DEFAULT_MAX_README_FETCH,
    readme_max_chars: int = DEFAULT_README_MAX_CHARS,
    max_workers: int = 6,
    total_timeout: float = 35.0,
) -> tuple[list[dict], int, int]:
    """Concurrently fetch README excerpts for top candidates with a hard wall-clock cap."""
    enriched = [dict(item) for item in candidates]
    limit = min(max(0, int(max_readme_fetch)), len(enriched))
    if limit == 0:
        return enriched, 0, 0

    effective_max_chars = (
        readme_max_chars
        if isinstance(readme_max_chars, int)
        and not isinstance(readme_max_chars, bool)
        and readme_max_chars > 0
        else DEFAULT_README_MAX_CHARS
    )
    worker_count = min(max(1, max_workers), limit)
    semaphore = threading.BoundedSemaphore(worker_count)
    results_lock = threading.Lock()
    excerpts_by_idx: dict[int, str] = {}

    def _run_one(idx: int, repo: str) -> None:
        with semaphore:
            try:
                excerpt = fetch_readme_excerpt(repo, effective_max_chars)
            except Exception:
                excerpt = ""
            with results_lock:
                excerpts_by_idx[idx] = excerpt

    threads: list[threading.Thread] = []
    for idx in range(limit):
        thread = threading.Thread(
            target=_run_one,
            args=(idx, enriched[idx]["repo"]),
            name=f"fetch-readme-{idx}",
            daemon=True,
        )
        thread.start()
        threads.append(thread)

    deadline = time.monotonic() + max(1.0, float(total_timeout))
    for thread in threads:
        remaining = deadline - time.monotonic()
        if remaining > 0:
            thread.join(timeout=remaining)

    with results_lock:
        snapshot = dict(excerpts_by_idx)

    fetched_count = 0
    for idx in range(limit):
        excerpt = snapshot.get(idx, "")
        enriched[idx]["readme_excerpt"] = excerpt
        if excerpt:
            fetched_count += 1

    return enriched, limit, fetched_count


def _write_json(path: str, payload: object) -> None:
    target = Path(path)
    if str(target.parent):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Fetch GitHub Daily Trending repositories and README excerpts."
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Target date in YYYY-MM-DD format (defaults to current Beijing date).",
    )
    parser.add_argument(
        "--sources",
        default="sources.json",
        help="Path to sources.json configuration file.",
    )
    parser.add_argument(
        "--state",
        default="state/seen.json",
        help="Path to seen.json state file.",
    )
    parser.add_argument(
        "--out",
        default="candidates_trending.json",
        help="Output path for trending candidates JSON.",
    )
    parser.add_argument(
        "--meta-out",
        default="trending_meta.json",
        help="Output path for trending fetch metadata JSON.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    target_date = (
        _coerce_date(args.date)
        if args.date
        else datetime.now(BEIJING_TZ).date()
    )
    sources_cfg = load_sources_config(args.sources)
    seen_state = load_seen_state(args.state)
    trending_cfg = sources_cfg.get("github_trending", {})

    trending_url = str(trending_cfg.get("url") or DEFAULT_TRENDING_URL).strip()
    max_readme_fetch = _parse_non_negative_int(
        trending_cfg.get("max_readme_fetch"), default=DEFAULT_MAX_README_FETCH
    )
    readme_max_chars = _parse_non_negative_int(
        trending_cfg.get("readme_max_chars"), default=DEFAULT_README_MAX_CHARS
    )
    if readme_max_chars <= 0:
        readme_max_chars = DEFAULT_README_MAX_CHARS
    cooldown_days = _parse_non_negative_int(
        trending_cfg.get("cooldown_days"), default=DEFAULT_COOLDOWN_DAYS
    )
    allow_fallback = bool(trending_cfg.get("fallback_search", True))

    raw_repos: list[dict] = []
    mode = "empty"
    trending_error = ""
    fallback_error = ""

    try:
        html_text = fetch_text(trending_url, headers=dict(TRENDING_REQUEST_HEADERS))
        raw_repos = parse_trending_html(html_text)
        if raw_repos:
            mode = "trending"
        else:
            trending_error = "Parsed 0 repositories from GitHub Trending HTML"
    except urllib.error.HTTPError as exc:
        trending_error = f"{type(exc).__name__}: {exc}"
        exc.close()
    except Exception as exc:
        trending_error = f"{type(exc).__name__}: {exc}"

    if not raw_repos and allow_fallback:
        try:
            raw_repos = fetch_fallback_github_search(target_date)
            if raw_repos:
                mode = "fallback_search"
            else:
                fallback_error = "GitHub Search API returned 0 repositories"
        except urllib.error.HTTPError as exc:
            fallback_error = f"{type(exc).__name__}: {exc}"
            exc.close()
        except Exception as exc:
            fallback_error = f"{type(exc).__name__}: {exc}"

    candidates = filter_trending_candidates(
        raw_repos,
        today=target_date,
        seen_state=seen_state,
        cooldown_days=cooldown_days,
    )
    enriched, readme_attempted, readme_fetched = enrich_with_readmes(
        candidates,
        max_readme_fetch=max_readme_fetch,
        readme_max_chars=readme_max_chars,
    )

    meta_payload = {
        "date": target_date.isoformat(),
        "mode": mode,
        "trending_url": trending_url,
        "raw_count": len(raw_repos),
        "candidate_count": len(enriched),
        "readme_attempted": readme_attempted,
        "readme_fetched": readme_fetched,
        "relaxed_cooldown": any(item["recently_featured"] for item in enriched),
        "error": trending_error,
        "fallback_error": fallback_error,
    }

    _write_json(args.out, enriched)
    _write_json(args.meta_out, meta_payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
