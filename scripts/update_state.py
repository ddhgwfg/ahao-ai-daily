"""Update state/seen.json (v2 schema) from briefings/YYYY-MM-DD.json."""

from __future__ import annotations

import argparse
from datetime import date, datetime, timedelta
import hashlib
import json
from pathlib import Path
import re
import sys
import urllib.parse

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from common import load_seen_state, normalize_url, save_seen_state  # noqa: E402

NEWS_RETENTION_DAYS = 60
TRENDING_RETENTION_DAYS = 30
MAX_TITLE_CHARS = 120

_WHITESPACE_RE = re.compile(r"\s+")
_VALID_REPO_SLUG_RE = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def _clean_single_line(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return _WHITESPACE_RE.sub(" ", value).strip()


def _parse_iso_date(raw: object) -> date | None:
    if not isinstance(raw, str):
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    try:
        return datetime.strptime(cleaned, "%Y-%m-%d").date()
    except ValueError:
        return None


def _safe_positive_int(value: object, default: int = 1) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value if value >= 1 else default
    if isinstance(value, float):
        parsed = int(value)
        return parsed if parsed >= 1 else default
    if isinstance(value, str):
        stripped = value.strip()
        if stripped.isdigit():
            parsed = int(stripped)
            return parsed if parsed >= 1 else default
    return default


def _is_http_url(url: str) -> bool:
    if not isinstance(url, str) or not url:
        return False
    parsed = urllib.parse.urlsplit(url)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def _normalize_repo_key(repo: object, url: object = "") -> str:
    """Return a canonical lowercase 'owner/repo' key, falling back to GitHub URL path."""
    candidate = _clean_single_line(repo).strip("/")
    if not candidate and isinstance(url, str) and url.strip():
        parsed = urllib.parse.urlsplit(url.strip())
        if parsed.netloc.lower() in ("github.com", "www.github.com"):
            parts = [seg for seg in parsed.path.strip("/").split("/") if seg]
            if len(parts) >= 2:
                candidate = f"{parts[0]}/{parts[1]}"
    if not candidate or not _VALID_REPO_SLUG_RE.match(candidate):
        return ""
    owner, name = candidate.split("/", 1)
    if owner in (".", "..") or name in (".", ".."):
        return ""
    return f"{owner}/{name}".lower()


def _normalize_state_to_v2(state: object) -> dict:
    """Safely normalize any loaded state (v2, legacy v1, or malformed) into a fresh v2 dict."""
    if not isinstance(state, dict):
        return {"schema_version": 2, "news_items": {}, "trending_repos": {}}

    # Standard v2 structure
    if state.get("schema_version") == 2:
        raw_news = state.get("news_items")
        raw_trending = state.get("trending_repos")

        news_items: dict[str, dict] = {}
        if isinstance(raw_news, dict):
            for key, rec in raw_news.items():
                if not isinstance(rec, dict) or not isinstance(key, str) or not key.strip():
                    continue
                news_items[key.strip()] = {
                    "date": str(rec.get("date") or "").strip(),
                    "title": _clean_single_line(rec.get("title"))[:MAX_TITLE_CHARS],
                    "url": str(rec.get("url") or "").strip(),
                }

        trending_repos: dict[str, dict] = {}
        if isinstance(raw_trending, dict):
            for raw_repo, rec in raw_trending.items():
                repo_key = _normalize_repo_key(raw_repo)
                if not repo_key:
                    continue
                if isinstance(rec, dict):
                    rec_date = str(rec.get("last_date") or rec.get("date") or "").strip()
                    rec_title = _clean_single_line(rec.get("title"))[:MAX_TITLE_CHARS]
                    rec_count = _safe_positive_int(rec.get("count"), default=1)
                elif isinstance(rec, str):
                    rec_date = rec.strip()
                    rec_title = ""
                    rec_count = 1
                else:
                    continue

                existing = trending_repos.get(repo_key)
                if existing is None:
                    trending_repos[repo_key] = {
                        "last_date": rec_date,
                        "title": rec_title,
                        "count": rec_count,
                    }
                else:
                    # Merge case-variant collisions deterministically
                    if rec_date > existing["last_date"]:
                        existing["last_date"] = rec_date
                        if rec_title:
                            existing["title"] = rec_title
                    elif not existing["title"] and rec_title:
                        existing["title"] = rec_title
                    existing["count"] = max(existing["count"], rec_count)

        return {
            "schema_version": 2,
            "news_items": news_items,
            "trending_repos": trending_repos,
        }

    # Migrate legacy v1 format: {"items": {...}}
    migrated_news: dict[str, dict] = {}
    legacy_items = state.get("items")
    if isinstance(legacy_items, dict):
        for key, item in legacy_items.items():
            if not isinstance(item, dict):
                continue
            raw_url = item.get("url") if isinstance(item.get("url"), str) else ""
            norm_url = normalize_url(raw_url)
            target_key = (
                hashlib.sha1(norm_url.encode("utf-8")).hexdigest()
                if norm_url
                else str(key).strip()
            )
            if not target_key:
                continue
            cand_date = str(item.get("date") or "").strip()
            cand_record = {
                "date": cand_date,
                "title": _clean_single_line(item.get("title"))[:MAX_TITLE_CHARS],
                "url": norm_url or raw_url.strip(),
            }
            existing = migrated_news.get(target_key)
            if existing is None or cand_date > existing.get("date", ""):
                migrated_news[target_key] = cand_record

    return {
        "schema_version": 2,
        "news_items": migrated_news,
        "trending_repos": {},
    }


def update_seen_from_daily(daily_doc: dict, state: dict) -> dict:
    """Record daily AI news & GitHub trending items into v2 state and prune expired entries."""
    if not isinstance(daily_doc, dict):
        raise ValueError("daily_doc must be a dict")

    date_str = _clean_single_line(daily_doc.get("date"))
    today = _parse_iso_date(date_str)
    if today is None:
        raise ValueError(
            f"daily_doc must contain a valid 'date' in YYYY-MM-DD format, got {daily_doc.get('date')!r}"
        )
    date_iso = today.isoformat()

    normalized = _normalize_state_to_v2(state)
    news_items: dict[str, dict] = normalized["news_items"]
    trending_repos: dict[str, dict] = normalized["trending_repos"]

    # 1. Record AI news items keyed by SHA1 of normalized URL
    raw_news = daily_doc.get("ai_news")
    if isinstance(raw_news, list):
        for item in raw_news:
            if not isinstance(item, dict):
                continue
            norm_url = normalize_url(str(item.get("url") or ""))
            if not norm_url or not _is_http_url(norm_url):
                continue
            key = hashlib.sha1(norm_url.encode("utf-8")).hexdigest()
            title = _clean_single_line(item.get("title"))[:MAX_TITLE_CHARS]
            news_items[key] = {
                "date": date_iso,
                "title": title,
                "url": norm_url,
            }

    # 2. Record GitHub trending repos keyed by canonical lowercase owner/repo
    raw_trending = daily_doc.get("github_trending")
    seen_in_today_doc: set[str] = set()
    if isinstance(raw_trending, list):
        for item in raw_trending:
            if not isinstance(item, dict):
                continue
            repo_key = _normalize_repo_key(item.get("repo"), item.get("url"))
            if not repo_key or repo_key in seen_in_today_doc:
                continue
            seen_in_today_doc.add(repo_key)

            title = _clean_single_line(item.get("title"))[:MAX_TITLE_CHARS]
            existing = trending_repos.get(repo_key)
            if existing is None:
                trending_repos[repo_key] = {
                    "last_date": date_iso,
                    "title": title,
                    "count": 1,
                }
            else:
                prev_date = str(existing.get("last_date") or "").strip()
                prev_count = _safe_positive_int(existing.get("count"), default=1)
                if prev_date == date_iso:
                    # Idempotent on same-day re-runs: do not double-count
                    new_count = prev_count
                    new_last_date = date_iso
                else:
                    new_count = prev_count + 1
                    new_last_date = date_iso if date_iso >= prev_date else prev_date
                trending_repos[repo_key] = {
                    "last_date": new_last_date,
                    "title": title or existing.get("title", ""),
                    "count": new_count,
                }

    # 3. Prune expired entries relative to daily_doc["date"]
    news_cutoff = today - timedelta(days=NEWS_RETENTION_DAYS)
    pruned_news: dict[str, dict] = {}
    for key, rec in news_items.items():
        rec_date = _parse_iso_date(rec.get("date"))
        if rec_date is not None and rec_date >= news_cutoff:
            pruned_news[key] = rec

    trending_cutoff = today - timedelta(days=TRENDING_RETENTION_DAYS)
    pruned_trending: dict[str, dict] = {}
    for repo_key, rec in trending_repos.items():
        rec_date = _parse_iso_date(rec.get("last_date"))
        if rec_date is not None and rec_date >= trending_cutoff:
            pruned_trending[repo_key] = rec

    return {
        "schema_version": 2,
        "news_items": pruned_news,
        "trending_repos": pruned_trending,
    }


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Update state/seen.json from briefings/YYYY-MM-DD.json."
    )
    parser.add_argument(
        "--json",
        required=True,
        dest="json_path",
        help="Path to structured daily briefing JSON (briefings/YYYY-MM-DD.json).",
    )
    parser.add_argument(
        "--state",
        default="state/seen.json",
        help="Path to seen state file (default: state/seen.json).",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    input_path = Path(args.json_path)
    if not input_path.exists():
        print(f"ERROR: briefing JSON not found: {input_path}", file=sys.stderr)
        return 2

    try:
        daily_doc = json.loads(input_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        print(f"ERROR: failed to read briefing JSON: {exc}", file=sys.stderr)
        return 2

    current_state = load_seen_state(args.state)
    try:
        updated_state = update_seen_from_daily(daily_doc, current_state)
    except ValueError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 2

    save_seen_state(args.state, updated_state)
    print(
        f"state updated: news_items={len(updated_state['news_items'])} "
        f"trending_repos={len(updated_state['trending_repos'])}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
