"""DeepSeek API orchestration, anti-hallucination hydration/validation, and archive rendering."""

from __future__ import annotations

import argparse
from datetime import datetime, timedelta, timezone
import gzip
import http.client
import json
import os
from pathlib import Path
import re
import sys
import urllib.error
import urllib.parse
import urllib.request

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from common import (  # noqa: E402
    DEFAULT_USER_AGENT,
    cn_date_with_weekday,
    load_seen_state,
    normalize_url,
)

BEIJING_TZ = timezone(timedelta(hours=8))
DEFAULT_MODEL = "deepseek-chat"
DEFAULT_BASE_URL = "https://api.deepseek.com/chat/completions"
DEFAULT_TIMEOUT = 120
DEFAULT_MAX_RETRIES = 2

MIN_SUMMARY_LEN = 45
MAX_SUMMARY_LEN = 280
NORMAL_MIN_NEWS = 4
NORMAL_MAX_NEWS = 8
NORMAL_MIN_TRENDING = 3
NORMAL_MAX_TRENDING = 6
NORMAL_MIN_TOTAL = 8
NORMAL_MAX_TOTAL = 12
DEGRADED_MIN_TOTAL = 4
SCARCE_MIN_TOTAL = 2

_WHITESPACE_RE = re.compile(r"\s+")
_FENCE_BLOCK_RE = re.compile(
    r"^\s*```(?:json|JSON)?\s*\n?(.*?)\n?\s*```\s*$",
    flags=re.DOTALL,
)
_EMBEDDED_FENCE_RE = re.compile(
    r"```(?:json|JSON)?\s*\n(.*?)\n\s*```",
    flags=re.DOTALL,
)


def _clean_single_line(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return _WHITESPACE_RE.sub(" ", value).strip()


def _safe_int(value: object, default: int = 0) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    if isinstance(value, str):
        cleaned = value.strip().replace(",", "")
        if cleaned.lstrip("-").isdigit():
            try:
                return int(cleaned)
            except ValueError:
                return default
    return default


def _url_domain(url: str) -> str:
    if not isinstance(url, str) or not url.strip():
        return ""
    return urllib.parse.urlsplit(url.strip()).netloc.lower()


def _is_http_url(url: str) -> bool:
    if not isinstance(url, str) or not url.strip():
        return False
    parsed = urllib.parse.urlsplit(url.strip())
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def strip_json_code_fence(text: str) -> str:
    """Strip surrounding Markdown ```json ... ``` fences if present."""
    if not isinstance(text, str):
        return ""
    stripped = text.strip()
    if not stripped:
        return ""
    match = _FENCE_BLOCK_RE.match(stripped)
    if match:
        return match.group(1).strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        return stripped
    embedded = _EMBEDDED_FENCE_RE.search(stripped)
    if embedded:
        return embedded.group(1).strip()
    return stripped


def _format_news_candidates(news_candidates: list[dict]) -> str:
    if not news_candidates:
        return "（今日无可用 AI 前沿动态候选）"
    lines: list[str] = []
    for item in news_candidates:
        if not isinstance(item, dict):
            continue
        cid = _clean_single_line(item.get("id"))
        title = _clean_single_line(item.get("title"))
        source = _clean_single_line(item.get("source"))
        published = _clean_single_line(item.get("published_at"))
        summary = _clean_single_line(item.get("summary"))
        domain = _url_domain(str(item.get("url") or ""))
        header_parts = [p for p in (source, domain, published) if p]
        meta_str = " | ".join(header_parts)
        line = f"- [{cid}] {title}"
        if meta_str:
            line += f" ({meta_str})"
        if summary:
            line += f"\n  摘要：{summary}"
        lines.append(line)
    return "\n".join(lines) if lines else "（今日无可用 AI 前沿动态候选）"


def _format_trending_candidates(trending_candidates: list[dict]) -> str:
    if not trending_candidates:
        return "（今日无可用 GitHub 热榜候选）"
    lines: list[str] = []
    for item in trending_candidates:
        if not isinstance(item, dict):
            continue
        cid = _clean_single_line(item.get("id"))
        repo = _clean_single_line(item.get("repo"))
        lang = _clean_single_line(item.get("language")) or "未知语言"
        total_stars = _safe_int(item.get("total_stars"), 0)
        stars_today = _safe_int(item.get("stars_today"), 0)
        desc = _clean_single_line(item.get("description"))
        readme = _clean_single_line(item.get("readme_excerpt"))
        recent_flag = " | recently_featured=true（近期推过，仅备选）" if item.get("recently_featured") else ""
        line = (
            f"- [{cid}] {repo} | {lang} | 总星 {total_stars} | 今日 +{stars_today}{recent_flag}"
        )
        if desc:
            line += f"\n  简介：{desc}"
        if readme:
            line += f"\n  README 摘要：{readme}"
        lines.append(line)
    return "\n".join(lines) if lines else "（今日无可用 GitHub 热榜候选）"


def _format_recent_seen(seen_state: dict | None) -> str:
    if not isinstance(seen_state, dict):
        return "（暂无历史记录）"

    sections: list[str] = []
    news_items = seen_state.get("news_items")
    if isinstance(news_items, dict) and news_items:
        sorted_news = sorted(
            (rec for rec in news_items.values() if isinstance(rec, dict)),
            key=lambda r: str(r.get("date") or ""),
            reverse=True,
        )
        recent_titles = [
            f"{str(r.get('date') or '')} {_clean_single_line(r.get('title'))}".strip()
            for r in sorted_news[:20]
            if _clean_single_line(r.get("title"))
        ]
        if recent_titles:
            sections.append("近期已发新闻：\n" + "\n".join(f"- {t}" for t in recent_titles))

    trending_repos = seen_state.get("trending_repos")
    if isinstance(trending_repos, dict) and trending_repos:
        sorted_repos = sorted(
            (
                (str(repo), meta)
                for repo, meta in trending_repos.items()
                if isinstance(repo, str) and repo.strip()
            ),
            key=lambda pair: str(
                pair[1].get("last_date", "") if isinstance(pair[1], dict) else pair[1]
            ),
            reverse=True,
        )
        recent_repos = [
            f"{repo}（{meta.get('last_date', '') if isinstance(meta, dict) else meta}）"
            for repo, meta in sorted_repos[:15]
        ]
        if recent_repos:
            sections.append("近期已推仓库：\n" + "\n".join(f"- {r}" for r in recent_repos))

    return "\n\n".join(sections) if sections else "（暂无历史记录）"


def _build_quota_note(news_count: int, trending_count: int) -> str:
    if trending_count < 2 and news_count >= 2:
        target = min(8, max(4, news_count)) if news_count >= 4 else news_count
        return (
            f"【降级模式提示】今日 GitHub 热榜候选不足（仅 {trending_count} 条）。"
            f"请将 github_trending 留空或仅挑有效项，并重点从 AI 前沿动态中挑选约 {target} 条（至少 {min(4, news_count)} 条）撑起本期日报。"
        )
    if news_count < 2 and trending_count >= 2:
        target = min(8, max(4, trending_count)) if trending_count >= 4 else trending_count
        return (
            f"【降级模式提示】今日 AI 前沿动态候选不足（仅 {news_count} 条）。"
            f"请将 ai_news 留空或仅挑有效项，并重点从 GitHub 今日热榜中挑选约 {target} 条（至少 {min(4, trending_count)} 条）撑起本期日报。"
        )
    return (
        "【正常配额】默认精选 6 条 AI 前沿动态 + 4 条 GitHub 今日热榜 = 10 条"
        "（允许在 AI 4~8 条、GitHub 3~6 条、总计 8~12 条范围内按素材质量微调）。"
    )


def build_messages(
    date_str: str,
    news_candidates: list[dict],
    trending_candidates: list[dict],
    seen_state: dict,
    template_path: str,
) -> list[dict]:
    """Build chat completion messages combining editorial template and daily candidate pools."""
    template_text = Path(template_path).read_text(encoding="utf-8").strip()
    date_cn = cn_date_with_weekday(date_str)
    news_block = _format_news_candidates(news_candidates)
    trending_block = _format_trending_candidates(trending_candidates)
    seen_block = _format_recent_seen(seen_state)
    quota_note = _build_quota_note(len(news_candidates), len(trending_candidates))

    replacements = {
        "{{TODAY}}": date_str,
        "{{TODAY_CN}}": date_cn,
        "{{QUOTA_NOTE}}": quota_note,
        "{{NEWS_CANDIDATES}}": news_block,
        "{{TRENDING_CANDIDATES}}": trending_block,
        "{{RECENT_SEEN}}": seen_block,
    }

    has_embedded_candidates = (
        "{{NEWS_CANDIDATES}}" in template_text
        or "{{TRENDING_CANDIDATES}}" in template_text
    )

    if has_embedded_candidates:
        rendered = template_text
        for placeholder, value in replacements.items():
            rendered = rendered.replace(placeholder, value)
        return [
            {
                "role": "system",
                "content": "你是《阿浩的AI日报》主编，严格按要求输出合法 JSON 对象，只引用候选池中的真实 ID。",
            },
            {"role": "user", "content": rendered},
        ]

    system_prompt = template_text
    for placeholder in ("{{TODAY}}", "{{TODAY_CN}}"):
        system_prompt = system_prompt.replace(placeholder, replacements[placeholder])

    user_content = (
        f"今天是 {date_cn}（{date_str}）。请根据以下今日候选素材编排《阿浩的AI日报》，"
        f"并严格返回规定格式的 JSON 对象。\n\n"
        f"{quota_note}\n\n"
        f"### 板块一候选：AI 前沿动态（共 {len(news_candidates)} 条）\n"
        f"{news_block}\n\n"
        f"### 板块二候选：GitHub 今日热榜（共 {len(trending_candidates)} 条）\n"
        f"{trending_block}\n\n"
        f"### 最近已发过（避免重复报道）\n"
        f"{seen_block}\n"
    )
    return [
        {"role": "system", "content": system_prompt},
        {"role": "user", "content": user_content},
    ]


def call_deepseek_api(
    messages: list[dict],
    api_key: str,
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    timeout: int = DEFAULT_TIMEOUT,
) -> str:
    """Call DeepSeek OpenAI-compatible Chat Completions API and return cleaned content string."""
    if not isinstance(api_key, str) or not api_key.strip():
        raise ValueError("DEEPSEEK_API_KEY is required and must be non-empty")
    if not isinstance(messages, list) or not messages:
        raise ValueError("messages must be a non-empty list")

    url_text = base_url.strip() if isinstance(base_url, str) else ""
    parsed_url = urllib.parse.urlsplit(url_text)
    if parsed_url.scheme.lower() not in ("http", "https") or not parsed_url.netloc:
        raise ValueError(f"Unsupported or invalid DeepSeek API base_url: {base_url!r}")

    payload = {
        "model": model or DEFAULT_MODEL,
        "messages": messages,
        "temperature": 0.3,
        "response_format": {"type": "json_object"},
    }
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {
        "Authorization": f"Bearer {api_key.strip()}",
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": DEFAULT_USER_AGENT,
    }
    req = urllib.request.Request(
        url_text,
        data=body_bytes,
        headers=headers,
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            content_encoding = (resp.headers.get("Content-Encoding") or "").lower()
            if "gzip" in content_encoding and raw and raw.startswith(b"\x1f\x8b"):
                raw = gzip.decompress(raw)
            charset = resp.headers.get_content_charset() or "utf-8"
            response_text = raw.decode(charset, errors="replace")
    except urllib.error.HTTPError as exc:
        detail = ""
        try:
            err_raw = exc.read()
            if isinstance(err_raw, bytes):
                detail = err_raw.decode("utf-8", errors="replace").strip()[:500]
        except Exception:
            detail = ""
        finally:
            exc.close()
        raise RuntimeError(
            f"DeepSeek API HTTP {exc.code} {exc.reason}: {detail}"
        ) from None
    except (urllib.error.URLError, http.client.HTTPException, TimeoutError, OSError) as exc:
        raise RuntimeError(f"DeepSeek API request failed: {exc}") from exc

    try:
        data = json.loads(response_text)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"DeepSeek API returned non-JSON body: {exc}") from exc

    if not isinstance(data, dict):
        raise RuntimeError("DeepSeek API response root must be a JSON object")

    choices = data.get("choices")
    if not isinstance(choices, list) or not choices:
        raise RuntimeError("DeepSeek API response missing non-empty 'choices'")

    first_choice = choices[0]
    message = first_choice.get("message") if isinstance(first_choice, dict) else None
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip():
        raise RuntimeError("DeepSeek API response missing message content")

    return strip_json_code_fence(content)


def _count_unique_candidates(
    candidates: list[dict],
    *,
    is_trending: bool = False,
) -> int:
    seen_ids: set[str] = set()
    seen_urls: set[str] = set()
    seen_repos: set[str] = set()
    count = 0
    for item in candidates:
        if not isinstance(item, dict):
            continue
        cid = _clean_single_line(item.get("id"))
        if not cid or cid.upper() in seen_ids:
            continue
        raw_repo = _clean_single_line(item.get("repo")) if is_trending else ""
        raw_url = str(item.get("url") or "").strip() or (
            f"https://github.com/{raw_repo}" if is_trending and raw_repo else ""
        )
        if not _is_http_url(raw_url):
            continue
        seen_ids.add(cid.upper())
        norm_url = normalize_url(raw_url)
        if norm_url and norm_url in seen_urls:
            continue
        if is_trending:
            repo_key = raw_repo.lower()
            if repo_key and repo_key in seen_repos:
                continue
            if repo_key:
                seen_repos.add(repo_key)
        if norm_url:
            seen_urls.add(norm_url)
        count += 1
    return count


def _append_unique_warning(warnings: list[str], message: str) -> None:
    cleaned = _clean_single_line(message)
    if cleaned and cleaned not in warnings:
        warnings.append(cleaned)


def hydrate_and_validate(
    raw_json_text: str,
    news_candidates: list[dict],
    trending_candidates: list[dict],
    date_str: str,
    meta: dict,
) -> tuple[dict | None, list[str]]:
    """Parse model JSON, backfill real URLs/metadata strictly by candidate ID, and validate."""
    errors: list[str] = []
    safe_meta = meta if isinstance(meta, dict) else {}

    if not isinstance(raw_json_text, str) or not raw_json_text.strip():
        return None, ["模型输出为空，请返回合法 JSON 对象"]

    cleaned_json = strip_json_code_fence(raw_json_text)
    try:
        parsed = json.loads(cleaned_json)
    except json.JSONDecodeError as exc:
        return None, [f"模型输出不是合法 JSON（{exc.msg} at line {exc.lineno} col {exc.colno}）"]

    if not isinstance(parsed, dict):
        return None, ["模型输出根节点必须是 JSON 对象"]

    # Build lookup maps from candidate pools (exact + case-insensitive)
    news_map: dict[str, dict] = {}
    for item in news_candidates or []:
        if not isinstance(item, dict):
            continue
        cid = _clean_single_line(item.get("id"))
        if cid:
            news_map[cid] = item
            news_map.setdefault(cid.upper(), item)

    trending_map: dict[str, dict] = {}
    for item in trending_candidates or []:
        if not isinstance(item, dict):
            continue
        cid = _clean_single_line(item.get("id"))
        if cid:
            trending_map[cid] = item
            trending_map.setdefault(cid.upper(), item)

    n_avail = _count_unique_candidates(news_candidates or [], is_trending=False)
    t_avail = _count_unique_candidates(trending_candidates or [], is_trending=True)
    if n_avail == 0 and t_avail == 0:
        return None, ["今日 AI 资讯与 GitHub 热榜候选均为空，无法生成日报"]

    intro = _clean_single_line(parsed.get("intro"))
    if not intro:
        errors.append("缺少非空导语 intro")

    raw_news = parsed.get("ai_news")
    if raw_news is None:
        raw_news = []
    elif not isinstance(raw_news, list):
        errors.append("ai_news 字段必须是数组")
        raw_news = []

    raw_trending = parsed.get("github_trending")
    if raw_trending is None:
        raw_trending = []
    elif not isinstance(raw_trending, list):
        errors.append("github_trending 字段必须是数组")
        raw_trending = []

    seen_urls: set[str] = set()

    # Hydrate AI news strictly from candidate pool
    hydrated_news: list[dict] = []
    seen_news_ids: set[str] = set()
    for entry in raw_news:
        if not isinstance(entry, dict):
            continue
        raw_id = _clean_single_line(entry.get("id"))
        if not raw_id:
            continue
        cand = news_map.get(raw_id) or news_map.get(raw_id.upper())
        if cand is None:
            # Drop unknown/forged ID silently; count checks will trigger retry if too few remain
            continue
        real_id = _clean_single_line(cand.get("id"))
        if real_id.upper() in seen_news_ids:
            continue

        real_url = str(cand.get("url") or "").strip()
        if not _is_http_url(real_url):
            continue
        norm_url = normalize_url(real_url)
        if norm_url and norm_url in seen_urls:
            continue

        seen_news_ids.add(real_id.upper())
        if norm_url:
            seen_urls.add(norm_url)

        title = _clean_single_line(entry.get("title"))
        summary = _clean_single_line(entry.get("summary"))
        tag = _clean_single_line(entry.get("tag")) or "AI动态"

        if not title:
            errors.append(f"ai_news 条目 {real_id} 缺少非空 title")
        summary_len = len(summary)
        if not (MIN_SUMMARY_LEN <= summary_len <= MAX_SUMMARY_LEN):
            errors.append(
                f"ai_news 条目 {real_id} 的 summary 长度为 {summary_len} 字，需在 {MIN_SUMMARY_LEN}~{MAX_SUMMARY_LEN} 字之间"
            )

        hydrated_news.append(
            {
                "id": real_id,
                "title": title,
                "summary": summary,
                "tag": tag,
                "url": real_url,
                "source": str(cand.get("source") or ""),
                "published_at": str(cand.get("published_at") or ""),
            }
        )

    # Hydrate GitHub trending strictly from candidate pool
    hydrated_trending: list[dict] = []
    seen_trending_ids: set[str] = set()
    seen_repos: set[str] = set()
    for entry in raw_trending:
        if not isinstance(entry, dict):
            continue
        raw_id = _clean_single_line(entry.get("id"))
        if not raw_id:
            continue
        cand = trending_map.get(raw_id) or trending_map.get(raw_id.upper())
        if cand is None:
            continue
        real_id = _clean_single_line(cand.get("id"))
        if real_id.upper() in seen_trending_ids:
            continue

        real_repo = _clean_single_line(cand.get("repo"))
        real_url = str(cand.get("url") or "").strip() or (
            f"https://github.com/{real_repo}" if real_repo else ""
        )
        if not _is_http_url(real_url):
            continue
        norm_url = normalize_url(real_url)
        if norm_url and norm_url in seen_urls:
            continue
        if real_repo and real_repo.lower() in seen_repos:
            continue

        seen_trending_ids.add(real_id.upper())
        if norm_url:
            seen_urls.add(norm_url)
        if real_repo:
            seen_repos.add(real_repo.lower())

        title = _clean_single_line(entry.get("title"))
        summary = _clean_single_line(entry.get("summary"))
        usefulness = _clean_single_line(entry.get("usefulness")) or "偏开发者了解趋势"

        if not title:
            errors.append(f"github_trending 条目 {real_id} 缺少非空 title")
        summary_len = len(summary)
        if not (MIN_SUMMARY_LEN <= summary_len <= MAX_SUMMARY_LEN):
            errors.append(
                f"github_trending 条目 {real_id} 的 summary 长度为 {summary_len} 字，需在 {MIN_SUMMARY_LEN}~{MAX_SUMMARY_LEN} 字之间"
            )

        hydrated_trending.append(
            {
                "id": real_id,
                "repo": real_repo,
                "title": title,
                "summary": summary,
                "usefulness": usefulness,
                "url": real_url,
                "language": str(cand.get("language") or ""),
                "total_stars": _safe_int(cand.get("total_stars"), 0),
                "stars_today": _safe_int(cand.get("stars_today"), 0),
            }
        )

    # Count validation and graceful single-section degraded mode
    news_selected = len(hydrated_news)
    trending_selected = len(hydrated_trending)
    total_selected = news_selected + trending_selected
    warnings: list[str] = []

    news_meta = safe_meta.get("news") if isinstance(safe_meta.get("news"), dict) else {}
    trending_meta = (
        safe_meta.get("trending") if isinstance(safe_meta.get("trending"), dict) else {}
    )

    if n_avail >= NORMAL_MIN_NEWS and t_avail >= NORMAL_MIN_TRENDING and (n_avail + t_avail) >= NORMAL_MIN_TOTAL:
        # Normal two-section mode
        if not (NORMAL_MIN_NEWS <= news_selected <= NORMAL_MAX_NEWS):
            errors.append(
                f"ai_news 有效条数为 {news_selected} 条，正常模式要求 {NORMAL_MIN_NEWS}~{NORMAL_MAX_NEWS} 条"
            )
        if not (NORMAL_MIN_TRENDING <= trending_selected <= NORMAL_MAX_TRENDING):
            errors.append(
                f"github_trending 有效条数为 {trending_selected} 条，正常模式要求 {NORMAL_MIN_TRENDING}~{NORMAL_MAX_TRENDING} 条"
            )
        if not (NORMAL_MIN_TOTAL <= total_selected <= NORMAL_MAX_TOTAL):
            errors.append(
                f"有效总条数为 {total_selected} 条，正常模式要求 {NORMAL_MIN_TOTAL}~{NORMAL_MAX_TOTAL} 条"
            )
    elif t_avail < 2 and n_avail >= 2:
        # Single-section degraded mode: GitHub trending missing/insufficient
        total_avail = n_avail + t_avail
        min_total = DEGRADED_MIN_TOTAL if total_avail >= DEGRADED_MIN_TOTAL else SCARCE_MIN_TOTAL
        if total_selected < min_total or news_selected < min(2, n_avail):
            errors.append(
                f"单板块降级模式下有效总条数仅为 {total_selected} 条（ai_news {news_selected} 条），至少需要 {min_total} 条"
            )
        if total_selected > NORMAL_MAX_TOTAL:
            errors.append(f"有效总条数为 {total_selected} 条，超过上限 {NORMAL_MAX_TOTAL} 条")
        _append_unique_warning(
            warnings,
            "今日 GitHub 热榜抓取暂未获取到足够项目，本期以 AI 前沿动态为主。",
        )
    elif n_avail < 2 and t_avail >= 2:
        # Single-section degraded mode: AI news missing/insufficient
        total_avail = n_avail + t_avail
        min_total = DEGRADED_MIN_TOTAL if total_avail >= DEGRADED_MIN_TOTAL else SCARCE_MIN_TOTAL
        if total_selected < min_total or trending_selected < min(2, t_avail):
            errors.append(
                f"单板块降级模式下有效总条数仅为 {total_selected} 条（github_trending {trending_selected} 条），至少需要 {min_total} 条"
            )
        if total_selected > NORMAL_MAX_TOTAL:
            errors.append(f"有效总条数为 {total_selected} 条，超过上限 {NORMAL_MAX_TOTAL} 条")
        _append_unique_warning(
            warnings,
            "今日 AI 前沿资讯源暂未获取到足够动态，本期以 GitHub 今日热榜为主。",
        )
    else:
        # Scarce candidates on one or both sides (e.g. 2-3 candidates each, or <2 total)
        total_avail = n_avail + t_avail
        min_total = (
            min(NORMAL_MIN_TOTAL, total_avail)
            if total_avail >= DEGRADED_MIN_TOTAL
            else min(SCARCE_MIN_TOTAL, total_avail)
        )
        if total_selected < min_total:
            errors.append(
                f"有效总条数为 {total_selected} 条，当前候选规模下至少需要 {min_total} 条"
            )
        if total_selected > NORMAL_MAX_TOTAL:
            errors.append(f"有效总条数为 {total_selected} 条，超过上限 {NORMAL_MAX_TOTAL} 条")
        if total_avail < NORMAL_MIN_TOTAL:
            _append_unique_warning(
                warnings,
                "今日部分信源更新较少，本期按实际有效候选精编呈现。",
            )

    # Non-duplicative gentle meta warnings
    if trending_meta.get("mode") == "fallback_search" and t_avail >= 2:
        _append_unique_warning(
            warnings,
            "今日 GitHub 热榜页面临时受限，已自动切换为近期活跃高星开源项目补位。",
        )
    failed_sources = news_meta.get("failed_sources")
    if isinstance(failed_sources, list) and len(failed_sources) >= 3 and n_avail >= 2:
        _append_unique_warning(
            warnings,
            f"今日有 {len(failed_sources)} 个资讯源访问超时或异常，已自动跳过并使用其余可用信源汇总。",
        )

    if errors:
        return None, errors

    daily_doc = {
        "date": date_str,
        "date_cn": cn_date_with_weekday(date_str),
        "intro": intro,
        "ai_news": hydrated_news,
        "github_trending": hydrated_trending,
        "warnings": warnings,
        "meta": {
            "news": dict(news_meta),
            "trending": dict(trending_meta),
            "model": str(safe_meta.get("model") or DEFAULT_MODEL),
            "attempts": _safe_int(safe_meta.get("attempts"), 1),
        },
    }
    return daily_doc, []


def generate_daily_briefing(
    *,
    date_str: str,
    news_candidates: list[dict],
    trending_candidates: list[dict],
    seen_state: dict,
    template_path: str,
    api_key: str,
    model: str = DEFAULT_MODEL,
    base_url: str = DEFAULT_BASE_URL,
    news_meta: dict | None = None,
    trending_meta: dict | None = None,
    timeout: int = DEFAULT_TIMEOUT,
    max_retries: int = DEFAULT_MAX_RETRIES,
) -> dict:
    """Orchestrate DeepSeek API calls with validation feedback retries up to `max_retries`."""
    base_messages = build_messages(
        date_str,
        news_candidates,
        trending_candidates,
        seen_state,
        template_path,
    )
    conversation = list(base_messages)
    max_attempts = max(0, int(max_retries)) + 1
    last_errors: list[str] = []

    for attempt in range(1, max_attempts + 1):
        try:
            raw_text = call_deepseek_api(
                conversation,
                api_key=api_key,
                model=model,
                base_url=base_url,
                timeout=timeout,
            )
        except ValueError:
            # Configuration errors (empty key, invalid base_url) should fail fast
            raise
        except Exception as exc:
            last_errors = [f"DeepSeek API 调用异常: {exc}"]
            continue

        meta = {
            "news": news_meta if isinstance(news_meta, dict) else {},
            "trending": trending_meta if isinstance(trending_meta, dict) else {},
            "model": model or DEFAULT_MODEL,
            "attempts": attempt,
        }
        doc, errors = hydrate_and_validate(
            raw_text,
            news_candidates,
            trending_candidates,
            date_str,
            meta,
        )
        if doc is not None and not errors:
            return doc

        last_errors = errors or ["未知校验错误"]
        if attempt < max_attempts:
            feedback_text = (
                "你上一次的输出未通过程序校验，请严格修正以下全部问题，并重新输出完整、合法的 JSON 对象"
                "（不要输出任何额外解释或代码块围栏，所有 ID 必须真实存在于候选池且不重复）：\n- "
                + "\n- ".join(last_errors)
            )
            conversation = list(base_messages) + [
                {"role": "assistant", "content": raw_text[:4000]},
                {"role": "user", "content": feedback_text},
            ]

    raise RuntimeError(
        f"生成日报失败（共尝试 {max_attempts} 次）: " + "; ".join(last_errors)
    )


def render_markdown(daily_doc: dict) -> str:
    """Render a structured daily briefing document into clean, scannable Markdown."""
    date_cn = str(daily_doc.get("date_cn") or daily_doc.get("date") or "").strip()
    intro = _clean_single_line(daily_doc.get("intro"))
    ai_news = daily_doc.get("ai_news") if isinstance(daily_doc.get("ai_news"), list) else []
    trending = (
        daily_doc.get("github_trending")
        if isinstance(daily_doc.get("github_trending"), list)
        else []
    )
    warnings = daily_doc.get("warnings") if isinstance(daily_doc.get("warnings"), list) else []

    lines: list[str] = [f"# 🗞️ 阿浩的AI日报 ｜ {date_cn}", ""]
    if intro:
        lines.extend([f"> {intro}", ""])

    lines.extend(["## 一、AI 前沿动态", ""])
    if ai_news:
        for idx, item in enumerate(ai_news, start=1):
            if not isinstance(item, dict):
                continue
            title = _clean_single_line(item.get("title"))
            tag = _clean_single_line(item.get("tag"))
            summary = _clean_single_line(item.get("summary"))
            source = _clean_single_line(item.get("source"))
            url = str(item.get("url") or "").strip()

            tag_suffix = f" `[{tag}]`" if tag else ""
            lines.append(f"### {idx}. {title}{tag_suffix}")
            lines.append("")
            if summary:
                lines.append(summary)
                lines.append("")
            meta_parts: list[str] = []
            if source:
                meta_parts.append(f"来源：{source}")
            if url:
                meta_parts.append(f"🔗 [查看原文]({url})")
            if meta_parts:
                lines.append(" · ".join(meta_parts))
                lines.append("")
    else:
        lines.extend(["_今日暂无 AI 前沿动态入选。_", ""])

    lines.extend(["## 二、GitHub 今日热榜", ""])
    if trending:
        for idx, item in enumerate(trending, start=1):
            if not isinstance(item, dict):
                continue
            title = _clean_single_line(item.get("title"))
            repo = _clean_single_line(item.get("repo"))
            summary = _clean_single_line(item.get("summary"))
            usefulness = _clean_single_line(item.get("usefulness"))
            language = _clean_single_line(item.get("language"))
            total_stars = _safe_int(item.get("total_stars"), 0)
            stars_today = _safe_int(item.get("stars_today"), 0)
            url = str(item.get("url") or "").strip()

            repo_label = f"（`{repo}`）" if repo else ""
            lines.append(f"### {idx}. {title}{repo_label}")
            lines.append("")

            badges: list[str] = []
            if usefulness:
                badges.append(usefulness)
            if language:
                badges.append(language)
            if stars_today > 0:
                badges.append(f"⭐ 今日 +{stars_today:,}")
            if total_stars > 0:
                badges.append(f"总星 {total_stars:,}")
            if badges:
                lines.append(" · ".join(badges))
                lines.append("")

            if summary:
                lines.append(summary)
                lines.append("")
            if url:
                lines.append(f"🔗 [访问仓库]({url})")
                lines.append("")
    else:
        lines.extend(["_今日暂无 GitHub 热榜项目入选。_", ""])

    unique_warnings: list[str] = []
    for warn in warnings:
        _append_unique_warning(unique_warnings, str(warn))
    if unique_warnings:
        lines.extend(["---", "", "> ℹ️ 本期提示："])
        for warn in unique_warnings:
            lines.append(f"> - {warn}")
        lines.append("")

    return "\n".join(lines).rstrip() + "\n"


def _read_json_file(path: str, *, required: bool, default: object) -> object:
    file_path = Path(path)
    if not file_path.exists():
        if required:
            raise FileNotFoundError(f"Required input file not found: {path}")
        return default
    text = file_path.read_text(encoding="utf-8").strip()
    if not text:
        return default
    return json.loads(text)


def _write_text_file(path: str, content: str) -> None:
    target = Path(path)
    if str(target.parent):
        target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(content, encoding="utf-8")


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Generate Ahao AI Daily structured JSON and Markdown via DeepSeek API."
    )
    parser.add_argument(
        "--date",
        default=None,
        help="Target date in YYYY-MM-DD format (defaults to current Beijing date).",
    )
    parser.add_argument(
        "--news",
        default="candidates_news.json",
        help="Path to candidates_news.json.",
    )
    parser.add_argument(
        "--trending",
        default="candidates_trending.json",
        help="Path to candidates_trending.json.",
    )
    parser.add_argument(
        "--news-meta",
        default="source_meta.json",
        help="Path to source_meta.json.",
    )
    parser.add_argument(
        "--trending-meta",
        default="trending_meta.json",
        help="Path to trending_meta.json.",
    )
    parser.add_argument(
        "--state",
        default="state/seen.json",
        help="Path to state/seen.json.",
    )
    parser.add_argument(
        "--template",
        default="prompt.template.md",
        help="Path to prompt.template.md.",
    )
    parser.add_argument(
        "--out-json",
        default=None,
        help="Output path for briefings/YYYY-MM-DD.json.",
    )
    parser.add_argument(
        "--out-md",
        default=None,
        help="Output path for briefings/YYYY-MM-DD.md.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    date_str = (
        args.date.strip()
        if isinstance(args.date, str) and args.date.strip()
        else datetime.now(BEIJING_TZ).date().isoformat()
    )
    # Validate date format early
    cn_date_with_weekday(date_str)

    out_json = args.out_json or f"briefings/{date_str}.json"
    out_md = args.out_md or f"briefings/{date_str}.md"

    api_key = os.environ.get("DEEPSEEK_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("Missing required environment variable: DEEPSEEK_API_KEY")
    model = os.environ.get("DEEPSEEK_MODEL", "").strip() or DEFAULT_MODEL
    base_url = os.environ.get("DEEPSEEK_BASE_URL", "").strip() or DEFAULT_BASE_URL

    raw_news = _read_json_file(args.news, required=True, default=[])
    raw_trending = _read_json_file(args.trending, required=True, default=[])
    news_candidates = raw_news if isinstance(raw_news, list) else []
    trending_candidates = raw_trending if isinstance(raw_trending, list) else []

    raw_news_meta = _read_json_file(args.news_meta, required=False, default={})
    raw_trending_meta = _read_json_file(args.trending_meta, required=False, default={})
    news_meta = raw_news_meta if isinstance(raw_news_meta, dict) else {}
    trending_meta = raw_trending_meta if isinstance(raw_trending_meta, dict) else {}

    seen_state = load_seen_state(args.state)

    daily_doc = generate_daily_briefing(
        date_str=date_str,
        news_candidates=news_candidates,
        trending_candidates=trending_candidates,
        seen_state=seen_state,
        template_path=args.template,
        api_key=api_key,
        model=model,
        base_url=base_url,
        news_meta=news_meta,
        trending_meta=trending_meta,
    )

    _write_text_file(
        out_json,
        json.dumps(daily_doc, ensure_ascii=False, indent=2) + "\n",
    )
    _write_text_file(out_md, render_markdown(daily_doc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
