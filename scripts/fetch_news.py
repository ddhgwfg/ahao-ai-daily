"""Multi-source AI news fetcher and candidate selector (pure Python stdlib)."""

from __future__ import annotations

import argparse
from datetime import date, datetime, time as dt_time, timedelta, timezone
import hashlib
from html.parser import HTMLParser
import json
from pathlib import Path
import re
import sys
import threading
import time
import urllib.parse
import xml.etree.ElementTree as ET

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from common import (  # noqa: E402
    fetch_text,
    is_similar_title,
    load_seen_state,
    load_sources_config,
    normalize_url,
    parse_pub_date,
    strip_html,
)

BEIJING_TZ = timezone(timedelta(hours=8))
SEEN_LOOKBACK_DAYS = 60
PRIMARY_WINDOW_HOURS = 48
RELAXED_WINDOW_HOURS = 72
MIN_CANDIDATES_FOR_PRIMARY_WINDOW = 15
DEFAULT_SOURCE_QUOTA = 8
MAX_SUMMARY_LEN = 650
MAX_TITLE_LEN = 240
SHORT_SUMMARY_THRESHOLD = 120
MAX_SHORT_SUMMARY_ENRICH = 8
ENRICH_HTML_MAX_BYTES = 262144
ENRICH_TOTAL_TIMEOUT = 12.0
_SKIP_ENRICH_HOSTS = frozenset(
    {
        "x.com",
        "twitter.com",
        "t.co",
        "youtube.com",
        "youtu.be",
        "reddit.com",
        "news.ycombinator.com",
        "mp.weixin.qq.com",
        "github.com",
    }
)

_XML_ILLEGAL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f]")
_WHITESPACE_RE = re.compile(r"\s+")
_TRAILING_DECOR_RE = re.compile(r"[\s↗→🔗]+$")
_ICON_ONLY_LINK_RE = re.compile(r"^[\s↗→←↔🔗#0-9•·\-–—]+$")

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

_SECTION_CONTAINER_TAGS = frozenset({"section", "article", "div"})
_HEADING_TAGS = frozenset({"h1", "h2", "h3", "h4", "h5", "h6"})
_CONTENT_BLOCK_TAGS = frozenset({"p", "li", "blockquote"})

_AI_EN_PATTERN = re.compile(
    r"(?<![A-Za-z0-9])("
    r"ai|agi|asi|llms?|vlms?|rag|mcp|rlhf|q?lora|moe|tpu|npu|gpu|cuda|"
    r"vllm|ollama|gguf|onnx|pytorch|tensorflow|jax|"
    r"artificial\s+intelligence|machine\s+learning|deep\s+learning|"
    r"neural\s+networks?|transformers?|diffusion|generative|"
    r"foundation\s+models?|language\s+models?|reasoning\s+models?|"
    r"multimodal|agentic|ai\s+agents?|coding\s+agents?|multi-?agent|"
    r"copilot|chatbots?|prompt\s+engineering|system\s+prompt|embeddings?|"
    r"fine-?tuning|inference|tokenizers?|ai\s+alignment|hallucination|"
    r"openai|anthropic|claude|chatgpt|gpt-?\d[\w.-]*|openai\s+o[134]|o[134]-?(?:mini|pro|preview)|"
    r"gemini|deepmind|gemma|llama|mistral|deepseek|qwen|kimi|moonshot|zhipu|glm-?\d[\w.-]*|"
    r"minimax|doubao|grok|xai|perplexity|hugging\s*face|"
    r"cursor|windsurf|codex|sora|midjourney|stable\s+diffusion|comfyui|"
    r"langchain|langgraph|autogen|crewai|openclaw|manus|notebooklm|nvidia|blackwell"
    r")(?![A-Za-z0-9])",
    flags=re.IGNORECASE,
)

_AI_ZH_KEYWORDS = (
    "人工智能",
    "大模型",
    "语言模型",
    "多模态",
    "智能体",
    "具身智能",
    "机器学习",
    "深度学习",
    "神经网络",
    "算力",
    "推理模型",
    "生成式",
    "文生图",
    "文生视频",
    "图生视频",
    "语音合成",
    "知识图谱",
    "模型微调",
    "提示词",
    "向量数据库",
    "向量检索",
    "检索增强",
    "开源模型",
    "编程助手",
    "通义",
    "千问",
    "豆包",
    "文心",
    "混元",
    "智谱",
    "月之暗面",
    "商汤",
    "旷视",
    "科大讯飞",
    "星火",
    "英伟达",
    "宇树",
    "人形机器人",
    "橘鸦",
)


def is_ai_related(title: str, summary: str = "") -> bool:
    """Return True if title or summary matches AI/LLM/Agent keywords."""
    combined = f"{title or ''} {summary or ''}"
    if not combined.strip():
        return False
    if _AI_EN_PATTERN.search(combined):
        return True
    return any(keyword in combined for keyword in _AI_ZH_KEYWORDS)


def _local_name(tag: str) -> str:
    if "}" in tag:
        return tag.rsplit("}", 1)[1]
    return tag


def _format_utc_iso(dt: datetime | None) -> str:
    if dt is None:
        return ""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _clean_text(text: str, max_len: int = MAX_SUMMARY_LEN) -> str:
    cleaned = _WHITESPACE_RE.sub(" ", text).strip()
    if max_len > 0 and len(cleaned) > max_len:
        if max_len == 1:
            return cleaned[:1]
        return cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _resolve_http_url(raw_url: str, base_url: str = "") -> str:
    if not isinstance(raw_url, str):
        return ""
    candidate = raw_url.strip()
    if not candidate or candidate.startswith("#"):
        return ""
    if base_url and not urllib.parse.urlsplit(candidate).scheme:
        candidate = urllib.parse.urljoin(base_url, candidate)
    scheme = urllib.parse.urlsplit(candidate).scheme.lower()
    if scheme not in ("http", "https"):
        return ""
    return normalize_url(candidate)


def _parse_positive_int(value: object, default: int) -> int:
    if isinstance(value, bool):
        return default
    if isinstance(value, int):
        return value if value > 0 else default
    if isinstance(value, str):
        text = value.strip()
        if text.isdigit():
            parsed = int(text)
            return parsed if parsed > 0 else default
    return default


def _collect_child_texts(elem: ET.Element) -> dict[str, list[str]]:
    by_name: dict[str, list[str]] = {}
    for child in elem:
        lname = _local_name(child.tag).lower()
        text = "".join(child.itertext()).strip()
        if text:
            by_name.setdefault(lname, []).append(text)
    return by_name


def _first_raw_child_text(elem: ET.Element, names: tuple[str, ...]) -> str:
    by_name = _collect_child_texts(elem)
    for name in names:
        values = by_name.get(name.lower())
        if values:
            return values[0]
    return ""


def _first_clean_child_text(
    elem: ET.Element,
    names: tuple[str, ...],
    max_len: int,
) -> str:
    by_name = _collect_child_texts(elem)
    for name in names:
        for raw in by_name.get(name.lower(), ()):
            cleaned = strip_html(raw, max_len=max_len)
            if cleaned:
                return cleaned
    return ""


def _extract_rss_url(item_elem: ET.Element, base_url: str) -> str:
    link_candidates: list[str] = []
    guid_candidates: list[str] = []

    for child in item_elem:
        lname = _local_name(child.tag).lower()
        if lname == "link":
            href = (child.attrib.get("href") or "").strip()
            text = "".join(child.itertext()).strip()
            if text:
                link_candidates.append(text)
            if href:
                link_candidates.append(href)
        elif lname == "guid":
            text = "".join(child.itertext()).strip()
            if text:
                is_perma = (child.attrib.get("isPermaLink") or "").strip().lower()
                if is_perma == "true" or text.lower().startswith(("http://", "https://")):
                    guid_candidates.append(text)

    for raw in link_candidates + guid_candidates:
        resolved = _resolve_http_url(raw, base_url)
        if resolved:
            return resolved
    return ""


def _extract_atom_url(entry_elem: ET.Element, base_url: str) -> str:
    preferred_html: list[str] = []
    alternate_any: list[str] = []
    other_links: list[str] = []
    fallback_links: list[str] = []
    id_links: list[str] = []

    for child in entry_elem:
        lname = _local_name(child.tag).lower()
        if lname == "link":
            href = (child.attrib.get("href") or "").strip()
            text = "".join(child.itertext()).strip()
            target = href or text
            if not target:
                continue
            rel = (child.attrib.get("rel") or "").strip().lower()
            link_type = (child.attrib.get("type") or "").strip().lower()
            if rel in ("", "alternate"):
                if link_type in ("", "text/html", "application/xhtml+xml"):
                    preferred_html.append(target)
                else:
                    alternate_any.append(target)
            elif rel not in ("self", "enclosure", "replies", "edit", "via", "hub"):
                other_links.append(target)
            else:
                fallback_links.append(target)
        elif lname == "id":
            text = "".join(child.itertext()).strip()
            if text.lower().startswith(("http://", "https://")):
                id_links.append(text)

    for raw in preferred_html + alternate_any + other_links + id_links + fallback_links:
        resolved = _resolve_http_url(raw, base_url)
        if resolved:
            return resolved
    return ""


def _build_raw_item(
    *,
    title: str,
    url: str,
    published_at: str,
    summary: str,
    source_cfg: dict,
) -> dict:
    return {
        "title": title,
        "url": url,
        "source": str(source_cfg.get("name") or source_cfg.get("id") or ""),
        "source_id": str(source_cfg.get("id") or ""),
        "lang": str(source_cfg.get("lang") or "en"),
        "published_at": published_at,
        "summary": summary,
        "priority": _parse_positive_int(source_cfg.get("priority"), 2),
        "quota": _parse_positive_int(source_cfg.get("quota"), DEFAULT_SOURCE_QUOTA),
        "ai_keywords_only": bool(source_cfg.get("ai_keywords_only", False)),
    }


def parse_feed_xml(xml_text: str, source_cfg: dict) -> list[dict]:
    """Parse RSS 2.0 or Atom XML by auto-detecting structure from the XML tree."""
    if not isinstance(xml_text, str):
        return []
    cleaned_xml = _XML_ILLEGAL_CHARS_RE.sub("", xml_text.lstrip("\ufeff")).strip()
    if not cleaned_xml:
        return []

    root = ET.fromstring(cleaned_xml)
    root_name = _local_name(root.tag).lower()

    rss_nodes = [el for el in root.iter() if _local_name(el.tag).lower() == "item"]
    atom_nodes = [el for el in root.iter() if _local_name(el.tag).lower() == "entry"]

    if root_name == "feed":
        is_atom = bool(atom_nodes) or not rss_nodes
    else:
        is_atom = not rss_nodes and bool(atom_nodes)

    nodes = atom_nodes if is_atom else rss_nodes
    if not nodes:
        return []

    base_url = str(source_cfg.get("url") or "")
    ai_only = bool(source_cfg.get("ai_keywords_only", False))
    results: list[dict] = []

    for node in nodes:
        title = _first_clean_child_text(node, ("title",), MAX_TITLE_LEN)
        if not title:
            continue

        url = (
            _extract_atom_url(node, base_url)
            if is_atom
            else _extract_rss_url(node, base_url)
        )
        if not url:
            continue

        raw_date = (
            _first_raw_child_text(node, ("published", "updated", "pubDate", "date"))
            if is_atom
            else _first_raw_child_text(node, ("pubDate", "published", "updated", "date"))
        )
        pub_dt = parse_pub_date(raw_date) if raw_date else None
        published_at = _format_utc_iso(pub_dt)

        summary = (
            _first_clean_child_text(
                node, ("summary", "content", "description"), MAX_SUMMARY_LEN
            )
            if is_atom
            else _first_clean_child_text(
                node, ("description", "encoded", "summary", "content"), MAX_SUMMARY_LEN
            )
        )

        if ai_only and not is_ai_related(title, summary):
            continue

        results.append(
            _build_raw_item(
                title=title,
                url=url,
                published_at=published_at,
                summary=summary,
                source_cfg=source_cfg,
            )
        )

    return results


class _JuyaIssueParser(HTMLParser):
    """HTMLParser that extracts Juya overview items and their referenced #sN detail sections."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.overview_items: list[dict] = []
        self.sections: dict[str, list[str]] = {}

        self._ignored_depth = 0
        self._dom_depth = 0
        self._in_overview_li = False
        self._overview_li_depth = 0
        self._current_item: dict | None = None
        self._current_link: dict | None = None

        self._active_section_id: str | None = None
        self._active_heading_level: int | None = None
        self._section_parent_depth: int | None = None
        self._section_container_depth: int | None = None
        self._block_depth = 0
        self._current_block_parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        tag_l = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        is_void = tag_l in _VOID_HTML_TAGS

        if tag_l in ("script", "style"):
            self._ignored_depth += 1
            return
        if self._ignored_depth > 0:
            return

        parent_depth = self._dom_depth
        if not is_void:
            self._dom_depth += 1

        elem_id = attr_map.get("id", "").strip()

        # Overview item start
        if not self._in_overview_li and tag_l == "li" and elem_id.startswith("overview-item-"):
            self._in_overview_li = True
            self._overview_li_depth = 1
            self._current_item = {
                "title_parts": [],
                "external_links": [],
                "anchor_id": "",
            }
            self._current_link = None
            return

        if self._in_overview_li:
            if not is_void:
                self._overview_li_depth += 1
            if tag_l == "a" and self._current_link is None:
                classes = {c.lower() for c in attr_map.get("class", "").split() if c}
                self._current_link = {
                    "href": attr_map.get("href", "").strip(),
                    "classes": classes,
                    "text_parts": [],
                }
            return

        # Track section container depth if active section is a container element
        if self._section_container_depth is not None and not is_void:
            self._section_container_depth += 1

        # Detail section transitions on headings
        if tag_l in _HEADING_TAGS:
            level = int(tag_l[1])
            self._flush_block()
            if self._active_heading_level is not None and level > self._active_heading_level:
                # Subheading (e.g. <h4> inside an <h3 id="s9"> section): stay in active section
                return
            if elem_id and not elem_id.startswith("overview-item-"):
                self._active_section_id = elem_id
                self._active_heading_level = level
                self._section_parent_depth = parent_depth
                self._section_container_depth = None
            elif self._section_container_depth is None:
                self._active_section_id = None
                self._active_heading_level = None
                self._section_parent_depth = None
            return

        if tag_l == "hr":
            self._flush_block()
            if self._section_container_depth is None:
                self._active_section_id = None
                self._active_heading_level = None
                self._section_parent_depth = None
            return

        # Container-started section only when no section is currently active
        if (
            self._active_section_id is None
            and tag_l in _SECTION_CONTAINER_TAGS
            and elem_id
            and not elem_id.startswith("overview-item-")
        ):
            self._flush_block()
            self._active_section_id = elem_id
            self._active_heading_level = None
            self._section_parent_depth = None
            self._section_container_depth = 1 if not is_void else None
            return

        # Collect paragraph/list/blockquote content inside active detail section
        if self._active_section_id and tag_l in _CONTENT_BLOCK_TAGS:
            if self._block_depth == 0:
                self._current_block_parts = []
            if not is_void:
                self._block_depth += 1
        elif self._block_depth > 0 and tag_l == "br":
            self._current_block_parts.append(" ")
        elif self._block_depth > 0 and not is_void:
            self._block_depth += 1

    def handle_endtag(self, tag: str) -> None:
        tag_l = tag.lower()
        is_void = tag_l in _VOID_HTML_TAGS

        if tag_l in ("script", "style"):
            if self._ignored_depth > 0:
                self._ignored_depth -= 1
            return
        if self._ignored_depth > 0:
            return

        if not is_void and self._dom_depth > 0:
            self._dom_depth -= 1

        if self._in_overview_li:
            if tag_l == "a" and self._current_link is not None and self._current_item is not None:
                link_info = self._current_link
                self._current_link = None
                href = link_info["href"]
                classes = link_info["classes"]
                link_text = "".join(link_info["text_parts"]).strip()

                if href.startswith("#") or "article-ref" in classes:
                    if href.startswith("#") and len(href) > 1:
                        if "article-ref" in classes or not self._current_item["anchor_id"]:
                            self._current_item["anchor_id"] = href[1:].strip()
                    if (
                        "article-ref" not in classes
                        and link_text
                        and not _ICON_ONLY_LINK_RE.match(link_text)
                    ):
                        self._current_item["title_parts"].append(f" {link_text} ")
                elif href.lower().startswith(("http://", "https://")):
                    self._current_item["external_links"].append(href)
                    if link_text and not _ICON_ONLY_LINK_RE.match(link_text):
                        self._current_item["title_parts"].append(f" {link_text} ")
                else:
                    if link_text and not _ICON_ONLY_LINK_RE.match(link_text):
                        self._current_item["title_parts"].append(f" {link_text} ")

            if not is_void:
                self._overview_li_depth -= 1
                if self._overview_li_depth <= 0:
                    if self._current_item is not None:
                        self.overview_items.append(self._current_item)
                    self._in_overview_li = False
                    self._overview_li_depth = 0
                    self._current_item = None
                    self._current_link = None
            return

        if self._block_depth > 0 and not is_void:
            self._block_depth -= 1
            if self._block_depth == 0:
                self._flush_block()

        if self._section_container_depth is not None and not is_void:
            self._section_container_depth -= 1
            if self._section_container_depth <= 0:
                self._flush_block()
                self._active_section_id = None
                self._section_container_depth = None
        elif (
            self._active_heading_level is not None
            and self._section_parent_depth is not None
            and self._dom_depth < self._section_parent_depth
        ):
            self._flush_block()
            self._active_section_id = None
            self._active_heading_level = None
            self._section_parent_depth = None

    def handle_data(self, data: str) -> None:
        if self._ignored_depth > 0 or not data:
            return

        if self._in_overview_li and self._current_item is not None:
            if self._current_link is not None:
                self._current_link["text_parts"].append(data)
            else:
                self._current_item["title_parts"].append(data)
            return

        if self._active_section_id and self._block_depth > 0:
            self._current_block_parts.append(data)

    def _flush_block(self) -> None:
        if self._active_section_id and self._current_block_parts:
            text = _clean_text("".join(self._current_block_parts), max_len=0)
            if text:
                self.sections.setdefault(self._active_section_id, []).append(text)
        self._current_block_parts = []
        self._block_depth = 0


def _pick_juya_primary_url(external_links: list[str], issue_url: str) -> str:
    non_juya: list[str] = []
    any_http: list[str] = []
    for raw in external_links:
        resolved = _resolve_http_url(raw, issue_url)
        if not resolved:
            continue
        any_http.append(resolved)
        host = urllib.parse.urlsplit(resolved).netloc.lower()
        if not host.endswith("daily.juya.uk"):
            non_juya.append(resolved)

    if non_juya:
        return non_juya[0]
    if any_http:
        return any_http[0]
    return _resolve_http_url(issue_url)


def parse_juya_issue_html(
    html_text: str,
    issue_url: str,
    pub_dt: datetime | None,
) -> list[dict]:
    """Extract individual news items and primary external URLs from a Juya issue HTML page."""
    if not isinstance(html_text, str) or not html_text.strip():
        return []

    parser = _JuyaIssueParser()
    try:
        parser.feed(html_text)
        parser.close()
    except Exception:
        return []

    if not parser.overview_items:
        return []

    published_at = _format_utc_iso(pub_dt)
    items: list[dict] = []

    for raw in parser.overview_items:
        raw_title = "".join(raw["title_parts"])
        title = _clean_text(_TRAILING_DECOR_RE.sub("", raw_title), max_len=MAX_TITLE_LEN)
        if not title:
            continue

        url = _pick_juya_primary_url(raw["external_links"], issue_url)
        if not url:
            continue

        anchor_id = raw.get("anchor_id") or ""
        paragraphs = parser.sections.get(anchor_id, []) if anchor_id else []
        summary = _clean_text(" ".join(paragraphs), max_len=MAX_SUMMARY_LEN)

        items.append(
            {
                "title": title,
                "url": url,
                "source": "橘鸦 AI 早报",
                "source_id": "juya",
                "lang": "zh",
                "published_at": published_at,
                "summary": summary,
                "priority": 1,
                "quota": 10,
                "ai_keywords_only": False,
            }
        )

    return items


def _coerce_date(value: date | datetime | str) -> date:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    return datetime.strptime(str(value).strip(), "%Y-%m-%d").date()


def _window_cutoff(today: date, window_hours: int) -> datetime:
    beijing_day_end = datetime.combine(
        today + timedelta(days=1), dt_time.min, tzinfo=BEIJING_TZ
    )
    return (beijing_day_end - timedelta(hours=window_hours)).astimezone(timezone.utc)


def fetch_source_items(source_cfg: dict, today: date) -> list[dict]:
    """Fetch and parse items for a single configured news source."""
    today_date = _coerce_date(today)
    feed_xml = fetch_text(source_cfg["url"], timeout=12, retries=1)
    feed_items = parse_feed_xml(feed_xml, source_cfg)

    if str(source_cfg.get("type", "")).lower() != "juya_issue":
        return feed_items

    if not feed_items:
        return []

    # Sort descending by published_at (items without valid date fall to the end)
    def _sort_key(entry: dict) -> tuple[int, datetime]:
        dt = parse_pub_date(entry.get("published_at", ""))
        if dt is None:
            return (0, datetime.min.replace(tzinfo=timezone.utc))
        return (1, dt)

    latest_issue = max(feed_items, key=_sort_key)
    issue_dt = parse_pub_date(latest_issue.get("published_at", ""))
    cutoff_relaxed = _window_cutoff(today_date, RELAXED_WINDOW_HOURS)
    if issue_dt is not None and issue_dt < cutoff_relaxed:
        return []

    try:
        issue_html = fetch_text(latest_issue["url"], timeout=12, retries=1)
        extracted = parse_juya_issue_html(issue_html, latest_issue["url"], issue_dt)
    except Exception:
        extracted = []

    if not extracted:
        return [latest_issue]

    source_name = str(source_cfg.get("name") or source_cfg.get("id") or "橘鸦 AI 早报")
    source_id = str(source_cfg.get("id") or "juya")
    lang = str(source_cfg.get("lang") or "zh")
    priority = _parse_positive_int(source_cfg.get("priority"), 1)
    quota = _parse_positive_int(source_cfg.get("quota"), 10)
    ai_only = bool(source_cfg.get("ai_keywords_only", False))

    enriched: list[dict] = []
    for item in extracted:
        if ai_only and not is_ai_related(item["title"], item.get("summary", "")):
            continue
        enriched.append(
            {
                **item,
                "source": source_name,
                "source_id": source_id,
                "lang": lang,
                "priority": priority,
                "quota": quota,
                "ai_keywords_only": ai_only,
            }
        )
    return enriched or [latest_issue]


def _extract_recent_seen(
    seen_state: dict | None,
    today: date,
    lookback_days: int = SEEN_LOOKBACK_DAYS,
) -> tuple[set[str], set[str], list[str]]:
    seen_urls: set[str] = set()
    seen_hashes: set[str] = set()
    seen_titles: list[str] = []

    if not isinstance(seen_state, dict):
        return seen_urls, seen_hashes, seen_titles

    news_items = seen_state.get("news_items")
    if not isinstance(news_items, dict):
        return seen_urls, seen_hashes, seen_titles

    for key, record in news_items.items():
        if not isinstance(record, dict):
            continue
        rec_date_raw = record.get("date")
        if isinstance(rec_date_raw, str) and rec_date_raw.strip():
            try:
                rec_date = datetime.strptime(rec_date_raw.strip()[:10], "%Y-%m-%d").date()
                if (today - rec_date).days > lookback_days:
                    continue
            except ValueError:
                pass

        if isinstance(key, str) and key.strip():
            seen_hashes.add(key.strip().lower())

        raw_url = record.get("url")
        if isinstance(raw_url, str) and raw_url.strip():
            norm = normalize_url(raw_url)
            if norm:
                seen_urls.add(norm)
                seen_hashes.add(hashlib.sha1(norm.encode("utf-8")).hexdigest())

        title = record.get("title")
        if isinstance(title, str) and title.strip():
            seen_titles.append(title.strip())

    return seen_urls, seen_hashes, seen_titles


def _select_within_window(
    raw_items: list[dict],
    today: date,
    seen_urls: set[str],
    seen_hashes: set[str],
    seen_titles: list[str],
    window_hours: int,
    max_total: int,
) -> list[dict]:
    cutoff = _window_cutoff(today, window_hours)
    eligible: list[tuple[int, int, float, int, dict]] = []

    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            continue
        title = _clean_text(str(item.get("title") or ""), max_len=MAX_TITLE_LEN)
        url = _resolve_http_url(str(item.get("url") or ""))
        if not title or not url:
            continue

        summary = _clean_text(str(item.get("summary") or ""), max_len=MAX_SUMMARY_LEN)
        if item.get("ai_keywords_only") and not is_ai_related(title, summary):
            continue

        raw_pub = str(item.get("published_at") or "").strip()
        pub_dt = parse_pub_date(raw_pub) if raw_pub else None
        if pub_dt is not None and pub_dt < cutoff:
            continue

        url_hash = hashlib.sha1(url.encode("utf-8")).hexdigest()
        if url in seen_urls or url_hash in seen_hashes:
            continue
        if is_similar_title(title, seen_titles):
            continue

        priority = _parse_positive_int(item.get("priority"), 2)
        quota = _parse_positive_int(item.get("quota"), DEFAULT_SOURCE_QUOTA)

        source_name = str(item.get("source") or item.get("source_id") or "")
        source_key = str(item.get("source_id") or source_name or "unknown")
        normalized_entry = {
            "title": title,
            "url": url,
            "source": source_name,
            "source_key": source_key,
            "lang": str(item.get("lang") or "en"),
            "published_at": _format_utc_iso(pub_dt) if pub_dt is not None else "",
            "summary": summary,
            "priority": priority,
            "quota": quota,
            "_has_dt": 1 if pub_dt is not None else 0,
            "_ts": pub_dt.timestamp() if pub_dt is not None else 0.0,
        }
        eligible.append((priority, -normalized_entry["_has_dt"], -normalized_entry["_ts"], idx, normalized_entry))

    eligible.sort(key=lambda tup: (tup[0], tup[1], tup[2], tup[3]))

    # Group eligible items by source while preserving per-source freshness order
    buckets: dict[str, list[dict]] = {}
    bucket_meta: dict[str, tuple[int, int, int]] = {}  # (priority, first_order, quota)
    for order_idx, (_, _, _, _, entry) in enumerate(eligible):
        skey = entry["source_key"]
        if skey not in buckets:
            buckets[skey] = []
            bucket_meta[skey] = (entry["priority"], order_idx, entry["quota"])
        else:
            prev_prio, first_order, prev_quota = bucket_meta[skey]
            bucket_meta[skey] = (
                min(prev_prio, entry["priority"]),
                first_order,
                max(prev_quota, entry["quota"]),
            )
        buckets[skey].append(entry)

    ordered_sources = sorted(
        buckets.keys(),
        key=lambda sk: (bucket_meta[sk][0], bucket_meta[sk][1]),
    )

    chosen: list[dict] = []
    chosen_per_source: dict[str, int] = {sk: 0 for sk in ordered_sources}
    cursor: dict[str, int] = {sk: 0 for sk in ordered_sources}

    def _find_collisions(cand: dict) -> list[int]:
        hits: list[int] = []
        cand_url = cand["url"]
        cand_title = cand["title"]
        for i, existing in enumerate(chosen):
            if existing["url"] == cand_url or is_similar_title(
                cand_title, [existing["title"]]
            ):
                hits.append(i)
        return hits

    while True:
        progressed = False
        for sk in ordered_sources:
            quota_limit = bucket_meta[sk][2]
            if chosen_per_source[sk] >= quota_limit:
                continue

            queue = buckets[sk]
            pos = cursor[sk]
            if len(chosen) < max_total:
                while pos < len(queue):
                    candidate = queue[pos]
                    pos += 1
                    collisions = _find_collisions(candidate)
                    if not collisions:
                        chosen.append(candidate)
                        chosen_per_source[sk] += 1
                        progressed = True
                        break
                    if all(
                        candidate["priority"] < chosen[i]["priority"]
                        for i in collisions
                    ):
                        for i in reversed(collisions):
                            removed = chosen.pop(i)
                            chosen_per_source[removed["source_key"]] -= 1
                        chosen.append(candidate)
                        chosen_per_source[sk] += 1
                        progressed = True
                        break
                cursor[sk] = pos
            else:
                max_chosen_prio = max((e["priority"] for e in chosen), default=0)
                if bucket_meta[sk][0] >= max_chosen_prio:
                    continue
                for idx_in_q in range(pos, len(queue)):
                    candidate = queue[idx_in_q]
                    collisions = _find_collisions(candidate)
                    if collisions and all(
                        candidate["priority"] < chosen[i]["priority"]
                        for i in collisions
                    ):
                        queue.pop(idx_in_q)
                        for i in reversed(collisions):
                            removed = chosen.pop(i)
                            chosen_per_source[removed["source_key"]] -= 1
                        chosen.append(candidate)
                        chosen_per_source[sk] += 1
                        progressed = True
                        break

        if not progressed:
            break

    chosen.sort(key=lambda e: (e["priority"], -e["_has_dt"], -e["_ts"]))
    return chosen


def select_candidates(
    raw_items: list[dict],
    today: date,
    seen_state: dict,
    max_total: int = 40,
) -> tuple[list[dict], dict]:
    """Deduplicate against 60d seen state, apply 48h->72h window, balance sources, and number N1..Nk."""
    today_date = _coerce_date(today)
    limit = max(0, int(max_total))
    if limit == 0:
        return [], {
            "window_hours": PRIMARY_WINDOW_HOURS,
            "candidate_count": 0,
            "by_source": {},
        }

    seen_urls, seen_hashes, seen_titles = _extract_recent_seen(seen_state, today_date)

    chosen = _select_within_window(
        raw_items,
        today_date,
        seen_urls,
        seen_hashes,
        seen_titles,
        PRIMARY_WINDOW_HOURS,
        limit,
    )
    window_hours = PRIMARY_WINDOW_HOURS

    relax_threshold = min(MIN_CANDIDATES_FOR_PRIMARY_WINDOW, limit)
    if len(chosen) < relax_threshold:
        relaxed = _select_within_window(
            raw_items,
            today_date,
            seen_urls,
            seen_hashes,
            seen_titles,
            RELAXED_WINDOW_HOURS,
            limit,
        )
        chosen = relaxed
        window_hours = RELAXED_WINDOW_HOURS

    output: list[dict] = []
    by_source: dict[str, int] = {}
    for idx, item in enumerate(chosen, start=1):
        source_name = item["source"]
        by_source[source_name] = by_source.get(source_name, 0) + 1
        output.append(
            {
                "id": f"N{idx}",
                "title": item["title"],
                "url": item["url"],
                "source": source_name,
                "lang": item["lang"],
                "published_at": item["published_at"],
                "summary": item["summary"],
            }
        )

    meta = {
        "window_hours": window_hours,
        "candidate_count": len(output),
        "by_source": by_source,
    }
    return output, meta


def fetch_all_sources(
    news_sources: list[dict],
    today: date,
    max_workers: int = 6,
    total_timeout: float = 45.0,
) -> tuple[list[dict], list[str], list[dict]]:
    """Concurrently fetch all enabled news sources with a hard wall-clock cap."""
    enabled_sources = [src for src in news_sources if src.get("enabled", True) is True]
    if not enabled_sources:
        return [], [], []

    order_index = {
        str(src.get("id") or ""): idx for idx, src in enumerate(enabled_sources)
    }
    results_lock = threading.Lock()
    results_by_idx: dict[int, tuple[bool, list[dict] | str]] = {}
    worker_count = min(max(1, max_workers), len(enabled_sources))
    semaphore = threading.BoundedSemaphore(worker_count)

    def _run_one(idx: int, src: dict) -> None:
        with semaphore:
            try:
                items = fetch_source_items(src, today)
                with results_lock:
                    results_by_idx[idx] = (True, items)
            except Exception as exc:
                with results_lock:
                    results_by_idx[idx] = (False, f"{type(exc).__name__}: {exc}")

    threads: list[tuple[int, dict, threading.Thread]] = []
    for idx, src in enumerate(enabled_sources):
        thread = threading.Thread(
            target=_run_one,
            args=(idx, src),
            name=f"fetch-news-{idx}",
            daemon=True,
        )
        thread.start()
        threads.append((idx, src, thread))

    deadline = time.monotonic() + max(1.0, float(total_timeout))
    for _, _, thread in threads:
        remaining = deadline - time.monotonic()
        if remaining > 0:
            thread.join(timeout=remaining)

    raw_items: list[dict] = []
    ok_sources: list[str] = []
    failed_sources: list[dict] = []

    with results_lock:
        snapshot = dict(results_by_idx)

    for idx, src, _ in threads:
        src_id = str(src.get("id") or "")
        src_name = str(src.get("name") or src_id)
        outcome = snapshot.get(idx)
        if outcome is None:
            failed_sources.append(
                {
                    "id": src_id,
                    "name": src_name,
                    "error": f"TimeoutError: Source fetch timed out after {int(total_timeout)}s",
                }
            )
            continue
        ok, payload = outcome
        if ok:
            ok_sources.append(src_id)
            raw_items.extend(payload)  # type: ignore[arg-type]
        else:
            failed_sources.append(
                {
                    "id": src_id,
                    "name": src_name,
                    "error": str(payload),
                }
            )

    ok_sources.sort(key=lambda sid: order_index.get(sid, 0))
    failed_sources.sort(key=lambda entry: order_index.get(entry["id"], 0))
    return raw_items, ok_sources, failed_sources


class _ArticleParagraphExtractor(HTMLParser):
    """Lightweight stdlib HTML paragraph extractor preferring <article>/<main> text."""

    _IGNORE_TAGS = frozenset(
        {"script", "style", "noscript", "nav", "header", "footer", "aside", "form", "svg"}
    )

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignore_depth = 0
        self._main_depth = 0
        self._in_p = False
        self._p_in_main = False
        self._buf: list[str] = []
        self.main_paragraphs: list[str] = []
        self.all_paragraphs: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lower = tag.lower()
        if lower in self._IGNORE_TAGS:
            self._ignore_depth += 1
            return
        if self._ignore_depth > 0:
            return
        if lower in ("article", "main"):
            self._main_depth += 1
        elif lower == "p" and not self._in_p:
            self._in_p = True
            self._p_in_main = self._main_depth > 0
            self._buf = []

    def handle_endtag(self, tag: str) -> None:
        lower = tag.lower()
        if lower in self._IGNORE_TAGS:
            if self._ignore_depth > 0:
                self._ignore_depth -= 1
            return
        if self._ignore_depth > 0:
            return
        if lower in ("article", "main") and self._main_depth > 0:
            self._main_depth -= 1
        elif lower == "p" and self._in_p:
            text = _WHITESPACE_RE.sub(" ", "".join(self._buf)).strip()
            if len(text) >= 20:
                self.all_paragraphs.append(text)
                if self._p_in_main:
                    self.main_paragraphs.append(text)
            self._in_p = False
            self._p_in_main = False
            self._buf = []

    def handle_data(self, data: str) -> None:
        if self._ignore_depth == 0 and self._in_p:
            self._buf.append(data)


def extract_article_excerpt(html_text: str, max_chars: int = MAX_SUMMARY_LEN) -> str:
    """Extract a clean leading body excerpt from an article HTML page."""
    if not isinstance(html_text, str) or not html_text.strip():
        return ""
    parser = _ArticleParagraphExtractor()
    try:
        parser.feed(html_text[:ENRICH_HTML_MAX_BYTES])
        parser.close()
    except Exception:
        return ""

    paragraphs = parser.main_paragraphs if parser.main_paragraphs else parser.all_paragraphs
    if not paragraphs:
        return ""

    parts: list[str] = []
    total = 0
    for para in paragraphs:
        if para in parts:
            continue
        sep = 1 if parts else 0
        if total + sep + len(para) <= max_chars:
            parts.append(para)
            total += sep + len(para)
        else:
            remaining = max_chars - total - sep
            if remaining >= 40:
                parts.append(para[: remaining - 1].rstrip() + "…")
            break
    return " ".join(parts).strip()


def _should_enrich_url(url: str) -> bool:
    if not isinstance(url, str) or not url.strip():
        return False
    parsed = urllib.parse.urlsplit(url.strip())
    if parsed.scheme.lower() not in ("http", "https") or not parsed.netloc:
        return False
    host = (parsed.hostname or "").lower()
    if host.startswith("www.") and len(host) > 4:
        host = host[4:]
    if host in _SKIP_ENRICH_HOSTS or any(
        host.endswith("." + blocked) for blocked in _SKIP_ENRICH_HOSTS
    ):
        return False
    return True


def enrich_short_summaries(
    candidates: list[dict],
    *,
    short_threshold: int = SHORT_SUMMARY_THRESHOLD,
    max_enrich: int = MAX_SHORT_SUMMARY_ENRICH,
    max_chars: int = MAX_SUMMARY_LEN,
    per_request_timeout: int = 6,
    total_timeout: float = ENRICH_TOTAL_TIMEOUT,
    max_workers: int = 4,
) -> tuple[list[dict], int]:
    """Best-effort concurrent body-excerpt enrichment for short RSS summaries."""
    enriched = [dict(item) for item in candidates]
    targets: list[tuple[int, str, str]] = []
    for idx, item in enumerate(enriched):
        summary = str(item.get("summary") or "").strip()
        url = str(item.get("url") or "").strip()
        if len(summary) < short_threshold and _should_enrich_url(url):
            targets.append((idx, url, summary))
            if len(targets) >= max(0, int(max_enrich)):
                break

    if not targets:
        return enriched, 0

    results_lock = threading.Lock()
    excerpts_by_idx: dict[int, str] = {}
    worker_count = min(max(1, int(max_workers)), len(targets))
    semaphore = threading.BoundedSemaphore(worker_count)

    def _run_one(idx: int, url: str) -> None:
        with semaphore:
            try:
                page_html = fetch_text(
                    url,
                    timeout=per_request_timeout,
                    retries=0,
                    max_bytes=ENRICH_HTML_MAX_BYTES,
                )
                excerpt = extract_article_excerpt(page_html, max_chars=max_chars)
                if excerpt:
                    with results_lock:
                        excerpts_by_idx[idx] = excerpt
            except Exception:
                return

    threads: list[threading.Thread] = []
    for idx, url, _ in targets:
        thread = threading.Thread(
            target=_run_one,
            args=(idx, url),
            name=f"enrich-summary-{idx}",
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

    enriched_count = 0
    for idx, _, orig_summary in targets:
        excerpt = snapshot.get(idx, "")
        if len(excerpt) >= max(80, len(orig_summary) + 30):
            enriched[idx]["summary"] = excerpt
            enriched_count += 1

    return enriched, enriched_count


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
        description="Fetch multi-source AI news candidates and write JSON outputs."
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
        default="candidates_news.json",
        help="Output path for selected news candidates JSON.",
    )
    parser.add_argument(
        "--meta-out",
        default="source_meta.json",
        help="Output path for source fetch metadata JSON.",
    )
    parser.add_argument(
        "--max-total",
        type=int,
        default=40,
        help="Maximum number of candidate news items to output.",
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

    raw_items, ok_sources, failed_sources = fetch_all_sources(
        sources_cfg.get("news_sources", []),
        today=target_date,
    )
    candidates, select_meta = select_candidates(
        raw_items,
        today=target_date,
        seen_state=seen_state,
        max_total=args.max_total,
    )
    candidates, enriched_count = enrich_short_summaries(candidates)

    meta_payload = {
        "date": target_date.isoformat(),
        "ok_sources": ok_sources,
        "failed_sources": failed_sources,
        "window_hours": select_meta["window_hours"],
        "candidate_count": select_meta["candidate_count"],
        "raw_count": len(raw_items),
        "enriched_short_summaries": enriched_count,
        "by_source": select_meta["by_source"],
    }

    _write_json(args.out, candidates)
    _write_json(args.meta_out, meta_payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
