"""Shared utilities for Ahao AI Daily (pure Python standard library)."""

from __future__ import annotations

from datetime import datetime, timezone
from difflib import SequenceMatcher
from email.utils import parsedate_to_datetime
import gzip
import hashlib
import html
import http.client
import json
import os
from pathlib import Path
import re
import tempfile
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
import zlib

DEFAULT_USER_AGENT = (
    "Mozilla/5.0 (compatible; AhaoAIDaily/1.0; +https://github.com/)"
)

_TRACKING_QUERY_KEYS = frozenset(
    {
        "fbclid",
        "gclid",
        "mc_cid",
        "mc_eid",
        "spm",
        "igshid",
    }
)

_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style)\b[^>]*>.*?</\1>",
    flags=re.IGNORECASE | re.DOTALL,
)
_HTML_COMMENT_RE = re.compile(r"<!--.*?-->", flags=re.DOTALL)
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|div|br|li|ul|ol|tr|td|th|h[1-6]|blockquote|section|article|hr)\b[^>]*>",
    flags=re.IGNORECASE,
)
_ANY_TAG_RE = re.compile(
    r"</?[a-zA-Z][^>]*>|<!DOCTYPE[^>]*>",
    flags=re.IGNORECASE,
)
_WHITESPACE_RE = re.compile(r"\s+")
_FINGERPRINT_KEEP_RE = re.compile(r"[^a-z0-9\u4e00-\u9fff]+")

_CN_WEEKDAYS = ("周一", "周二", "周三", "周四", "周五", "周六", "周日")


def _default_seen_state() -> dict:
    return {
        "schema_version": 2,
        "news_items": {},
        "trending_repos": {},
    }


def _decode_bytes(raw: bytes, charset: str | None) -> str:
    candidates: list[str] = []
    if charset:
        candidates.append(charset)
    for enc in ("utf-8", "gb18030"):
        if enc not in candidates:
            candidates.append(enc)
    for enc in candidates:
        try:
            return raw.decode(enc)
        except (LookupError, UnicodeDecodeError):
            continue
    return raw.decode("utf-8", errors="replace")


def fetch_text(
    url: str,
    timeout: int = 15,
    retries: int = 2,
    headers: dict | None = None,
) -> str:
    """Fetch an HTTP(S) URL and return decoded text with User-Agent and exponential backoff."""
    scheme = urllib.parse.urlsplit(url).scheme.lower() if isinstance(url, str) else ""
    if scheme not in ("http", "https"):
        raise ValueError(f"Unsupported URL scheme for fetch_text: {url!r}")

    merged_headers: dict[str, str] = {
        "User-Agent": DEFAULT_USER_AGENT,
        "Accept": "*/*",
        "Accept-Encoding": "gzip",
    }
    if headers:
        lower_to_key = {k.lower(): k for k in merged_headers}
        for key, value in headers.items():
            existing = lower_to_key.get(key.lower())
            if existing is not None:
                del merged_headers[existing]
            merged_headers[key] = value
            lower_to_key[key.lower()] = key

    max_attempts = max(0, retries) + 1
    last_exc: Exception | None = None
    max_read_bytes = 12 * 1024 * 1024
    read_chunk_size = 65536

    for attempt in range(max_attempts):
        req = urllib.request.Request(url, headers=merged_headers)
        attempt_deadline = time.monotonic() + max(timeout, 5) + 10
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                chunks: list[bytes] = []
                total_bytes = 0
                while True:
                    if time.monotonic() > attempt_deadline:
                        raise TimeoutError(f"Response read exceeded total deadline for {url}")
                    try:
                        chunk = resp.read(read_chunk_size)
                    except TypeError:
                        chunk = resp.read()
                        if chunk:
                            chunks.append(chunk)
                        break
                    if not chunk:
                        break
                    total_bytes += len(chunk)
                    if total_bytes > max_read_bytes:
                        raise ValueError(f"Response exceeded {max_read_bytes} bytes limit for {url}")
                    chunks.append(chunk)
                raw = b"".join(chunks)
                content_encoding = (resp.headers.get("Content-Encoding") or "").lower()
                if "gzip" in content_encoding and raw and raw.startswith(b"\x1f\x8b"):
                    raw = gzip.decompress(raw)
                charset = resp.headers.get_content_charset()
                return _decode_bytes(raw, charset)
        except urllib.error.HTTPError as exc:
            last_exc = exc
            # Do not retry client errors except Request Timeout (408) and Too Many Requests (429)
            if 400 <= exc.code < 500 and exc.code not in (408, 429):
                raise
            if attempt < max_attempts - 1:
                exc.close()
        except (
            urllib.error.URLError,
            http.client.HTTPException,
            TimeoutError,
            OSError,
            EOFError,
            zlib.error,
        ) as exc:
            last_exc = exc

        if attempt < max_attempts - 1:
            time.sleep(0.8 * (2**attempt))

    assert last_exc is not None
    raise last_exc


def normalize_url(url: str) -> str:
    """Normalize a URL by lowercasing host, stripping tracking params/fragments/trailing slash."""
    if not isinstance(url, str):
        return ""
    cleaned = url.strip()
    if not cleaned:
        return ""

    parts = urllib.parse.urlsplit(cleaned)
    scheme = parts.scheme.lower()
    netloc = parts.netloc.lower()
    if scheme == "http" and netloc.endswith(":80"):
        netloc = netloc[:-3]
    elif scheme == "https" and netloc.endswith(":443"):
        netloc = netloc[:-4]

    path = parts.path.rstrip("/")

    filtered_query: list[tuple[str, str]] = []
    if parts.query:
        for key, value in urllib.parse.parse_qsl(parts.query, keep_blank_values=True):
            lower_key = key.lower()
            if lower_key.startswith("utm_") or lower_key in _TRACKING_QUERY_KEYS:
                continue
            filtered_query.append((key, value))
    filtered_query.sort()
    query = urllib.parse.urlencode(filtered_query, doseq=True)

    return urllib.parse.urlunsplit((scheme, netloc, path, query, ""))


def title_fingerprint(title: str) -> str:
    """Generate a normalized alphanumeric/CJK fingerprint for title deduplication."""
    if not isinstance(title, str) or not title:
        return ""
    normalized = unicodedata.normalize("NFKC", title).lower()
    return _FINGERPRINT_KEEP_RE.sub("", normalized)


def is_similar_title(
    title: str,
    existing_titles: list[str],
    threshold: float = 0.72,
) -> bool:
    """Check whether `title` is highly similar to any title in `existing_titles`."""
    fp = title_fingerprint(title)
    if not fp:
        return False

    for other in existing_titles:
        other_fp = title_fingerprint(other)
        if not other_fp:
            continue
        if fp == other_fp:
            return True
        if SequenceMatcher(None, fp, other_fp).ratio() >= threshold:
            return True
    return False


def strip_html(raw: str, max_len: int = 320) -> str:
    """Remove HTML tags/scripts/styles, unescape entities, collapse whitespace, and truncate."""
    if not isinstance(raw, str) or not raw:
        return ""

    text = _SCRIPT_STYLE_RE.sub(" ", raw)
    text = _HTML_COMMENT_RE.sub(" ", text)
    text = _BLOCK_TAG_RE.sub(" ", text)
    text = _ANY_TAG_RE.sub("", text)
    text = html.unescape(text)
    text = text.replace("\xa0", " ")
    text = _WHITESPACE_RE.sub(" ", text).strip()

    if max_len > 0 and len(text) > max_len:
        if max_len == 1:
            return text[:1]
        return text[: max_len - 1].rstrip() + "…"
    return text


def parse_pub_date(raw: str) -> datetime | None:
    """Parse RFC 2822 (RSS) or ISO 8601 (Atom) date strings into UTC-aware datetime."""
    if not isinstance(raw, str):
        return None
    text = raw.strip()
    if not text:
        return None

    # 1. Try RFC 2822 (e.g. "Thu, 26 Nov 2026 01:08:42 GMT")
    try:
        dt = parsedate_to_datetime(text)
        if dt is not None:
            if dt.tzinfo is None:
                return dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
    except (TypeError, ValueError, IndexError):
        pass

    # 2. Try ISO 8601 (e.g. "2026-11-26T08:00:00Z" or "2026-11-26T16:00:00+08:00")
    iso_candidate = text
    if iso_candidate.endswith(("Z", "z")):
        iso_candidate = iso_candidate[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(iso_candidate)
        if dt.tzinfo is None:
            return dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except ValueError:
        pass

    # 3. Common fallback formats
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d"):
        try:
            dt = datetime.strptime(text, fmt)
            return dt.replace(tzinfo=timezone.utc)
        except ValueError:
            continue

    return None


def load_seen_state(path: str) -> dict:
    """Load seen.json and always return a valid v2 state dict without crashing."""
    default = _default_seen_state()
    file_path = Path(path)
    if not file_path.exists():
        return default

    try:
        content = file_path.read_text(encoding="utf-8").strip()
        if not content:
            return default
        data = json.loads(content)
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return default

    if not isinstance(data, dict):
        return default

    # Standard v2 format
    if data.get("schema_version") == 2:
        news_items = data.get("news_items")
        trending_repos = data.get("trending_repos")
        return {
            "schema_version": 2,
            "news_items": dict(news_items) if isinstance(news_items, dict) else {},
            "trending_repos": (
                dict(trending_repos) if isinstance(trending_repos, dict) else {}
            ),
        }

    # Migrate legacy v1 format: {"items": {...}}
    migrated_news: dict[str, dict] = {}
    legacy_items = data.get("items")
    if isinstance(legacy_items, dict):
        for key, item in legacy_items.items():
            if not isinstance(item, dict):
                continue
            raw_url = item.get("url") if isinstance(item.get("url"), str) else ""
            norm_url = normalize_url(raw_url)
            target_key = (
                hashlib.sha1(norm_url.encode("utf-8")).hexdigest()
                if norm_url
                else str(key)
            )
            candidate_date = (
                item.get("date", "") if isinstance(item.get("date"), str) else ""
            )
            candidate = {
                "date": candidate_date,
                "title": (
                    item.get("title", "") if isinstance(item.get("title"), str) else ""
                ),
                "url": norm_url or raw_url,
            }
            existing = migrated_news.get(target_key)
            if existing is None or candidate_date > existing.get("date", ""):
                migrated_news[target_key] = candidate

    return {
        "schema_version": 2,
        "news_items": migrated_news,
        "trending_repos": {},
    }


def save_seen_state(path: str, state: dict) -> None:
    """Atomically write v2 seen state JSON via a sibling temporary file."""
    target = Path(path)
    parent = target.parent
    if str(parent):
        parent.mkdir(parents=True, exist_ok=True)

    payload = {
        "schema_version": 2,
        "news_items": (
            dict(state.get("news_items", {}))
            if isinstance(state.get("news_items"), dict)
            else {}
        ),
        "trending_repos": (
            dict(state.get("trending_repos", {}))
            if isinstance(state.get("trending_repos"), dict)
            else {}
        ),
    }

    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(parent) if str(parent) else ".",
            prefix=".seen_",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            json.dump(payload, tmp_file, ensure_ascii=False, indent=2)
            tmp_file.write("\n")
            tmp_file.flush()
            os.fsync(tmp_file.fileno())
        os.replace(tmp_path, target)
    except Exception:
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
        raise


def load_sources_config(path: str) -> dict:
    """Load and validate sources.json configuration."""
    content = Path(path).read_text(encoding="utf-8")
    data = json.loads(content)
    if not isinstance(data, dict):
        raise ValueError("sources config root must be a JSON object")
    news_sources = data.get("news_sources")
    if not isinstance(news_sources, list):
        raise ValueError("sources config must contain a 'news_sources' list")
    if not isinstance(data.get("github_trending"), dict):
        raise ValueError("sources config must contain a 'github_trending' object")

    seen_ids: set[str] = set()
    for idx, source in enumerate(news_sources):
        if not isinstance(source, dict):
            raise ValueError(f"news_sources[{idx}] must be a JSON object")
        for field in ("id", "url", "type"):
            val = source.get(field)
            if not isinstance(val, str) or not val.strip():
                raise ValueError(
                    f"news_sources[{idx}] must contain a non-empty string '{field}'"
                )
        src_id = source["id"].strip()
        if src_id in seen_ids:
            raise ValueError(f"Duplicate news source id: {src_id!r}")
        seen_ids.add(src_id)

    return data


def cn_date_with_weekday(date_str: str) -> str:
    """Format 'YYYY-MM-DD' as Chinese date with weekday, e.g. '2026年11月26日 · 周四'."""
    dt = datetime.strptime(date_str.strip(), "%Y-%m-%d").date()
    weekday_cn = _CN_WEEKDAYS[dt.weekday()]
    return f"{dt.year}年{dt.month}月{dt.day}日 · {weekday_cn}"
