"""WeChat card-style HTML rendering, local preview export, and PushPlus delivery."""

from __future__ import annotations

import argparse
from datetime import datetime
import gzip
import html
import http.client
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import urllib.error
import urllib.parse
import urllib.request
import zlib

_SCRIPTS_DIR = Path(__file__).resolve().parent
if str(_SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(_SCRIPTS_DIR))

from common import DEFAULT_USER_AGENT, cn_date_with_weekday  # noqa: E402

PUSHPLUS_API_URL = "https://www.pushplus.plus/send"
DEFAULT_TIMEOUT = 30

_WHITESPACE_RE = re.compile(r"\s+")
_TOKEN_PARAM_RE = re.compile(r"(token=)[^&\s\"']+", flags=re.IGNORECASE)


def _clean_single_line(value: object) -> str:
    if not isinstance(value, str):
        return ""
    return _WHITESPACE_RE.sub(" ", value).strip()


def _escape(value: object) -> str:
    return html.escape(_clean_single_line(value), quote=True)


def _escape_multiline(value: object) -> str:
    if not isinstance(value, str):
        return ""
    normalized = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if not normalized:
        return ""
    lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in normalized.split("\n")]
    non_empty = [line for line in lines if line]
    if len(non_empty) <= 1:
        if not non_empty:
            return ""
        single = non_empty[0]
        escaped = html.escape(single, quote=True)
        return f'<div class="atip">{escaped}</div>' if single.startswith("💡") else escaped
    rendered: list[str] = []
    for line in non_empty:
        escaped = html.escape(line, quote=True)
        if line.startswith("💡"):
            rendered.append(f'<div class="atip">{escaped}</div>')
        else:
            rendered.append(f'<p class="apg">{escaped}</p>')
    return "".join(rendered)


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


def _is_safe_http_url(url: object) -> bool:
    if not isinstance(url, str):
        return False
    cleaned = url.strip()
    if not cleaned:
        return False
    if any(ch.isspace() or ord(ch) < 32 or ord(ch) == 127 or ch in '<>"' for ch in cleaned):
        return False
    parsed = urllib.parse.urlsplit(cleaned)
    return parsed.scheme.lower() in ("http", "https") and bool(parsed.netloc)


def _display_host(url: str) -> str:
    parsed = urllib.parse.urlsplit(url.strip())
    host = (parsed.hostname or parsed.netloc or "").lower()
    if host.startswith("www.") and len(host) > 4:
        host = host[4:]
    return host


def _redact_token(text: str, token: str) -> str:
    if not isinstance(text, str) or not text:
        return ""
    sanitized = text
    secret = token.strip() if isinstance(token, str) else ""
    if secret:
        sanitized = sanitized.replace(secret, "[REDACTED]")
        encoded = urllib.parse.quote(secret, safe="")
        if encoded and encoded != secret:
            sanitized = sanitized.replace(encoded, "[REDACTED]")
    sanitized = _TOKEN_PARAM_RE.sub(r"\1[REDACTED]", sanitized)
    return sanitized


def _decode_bytes_safe(raw: bytes, charset: str | None) -> str:
    if charset:
        try:
            return raw.decode(charset, errors="replace")
        except LookupError:
            pass
    return raw.decode("utf-8", errors="replace")


def _decompress_and_decode(
    raw: bytes,
    content_encoding: str,
    charset: str | None,
) -> str:
    data = raw
    if ("gzip" in content_encoding.lower() or data.startswith(b"\x1f\x8b")) and data:
        data = gzip.decompress(data)
    return _decode_bytes_safe(data, charset)


def build_push_title(daily_doc: dict) -> str:
    """Format PushPlus title as '阿浩的AI日报 · M月D日' (fallback '阿浩的AI日报')."""
    if not isinstance(daily_doc, dict):
        return "阿浩的AI日报"
    raw_date = daily_doc.get("date")
    if isinstance(raw_date, str) and raw_date.strip():
        try:
            dt = datetime.strptime(raw_date.strip(), "%Y-%m-%d").date()
            return f"阿浩的AI日报 · {dt.month}月{dt.day}日"
        except ValueError:
            pass
    return "阿浩的AI日报"


def _resolve_date_cn(daily_doc: dict) -> str:
    date_cn = _clean_single_line(daily_doc.get("date_cn"))
    if date_cn:
        return date_cn
    raw_date = _clean_single_line(daily_doc.get("date"))
    if raw_date:
        try:
            return cn_date_with_weekday(raw_date)
        except ValueError:
            return raw_date
    return ""


_CARD_STYLE_BLOCK = (
    "<style>"
    ".aw{background:#f5f7fa;padding:12px 10px 22px;margin:0;"
    "font-family:-apple-system,BlinkMacSystemFont,'PingFang SC','Microsoft YaHei',sans-serif;"
    "color:#1f2937;word-break:break-word;overflow-wrap:anywhere}"
    ".ai{max-width:600px;margin:0 auto}"
    ".ah{background:#1e293b;background-image:linear-gradient(135deg,#1e293b 0%,#312e81 55%,#1e40af 100%);"
    "border-radius:14px;padding:18px 16px;color:#fff;margin-bottom:14px}"
    ".aht{font-size:20px;font-weight:700;line-height:1.35}"
    ".ahd{font-size:13px;color:#cbd5e1;margin-top:5px}"
    ".ahi{background:rgba(255,255,255,.12);border:1px solid rgba(255,255,255,.18);"
    "border-radius:10px;padding:9px 11px;margin-top:11px;font-size:13.5px;line-height:1.65;color:#f1f5f9}"
    ".as{display:flex;align-items:center;justify-content:space-between;margin:16px 2px 9px}"
    ".asl{display:flex;align-items:center}"
    ".asb{display:inline-block;width:4px;height:15px;border-radius:4px;margin-right:8px}"
    ".ast{font-size:15.5px;font-weight:700;color:#0f172a}"
    ".asc{font-size:11.5px;font-weight:600;padding:2px 9px;border-radius:999px}"
    ".ac{background:#fff;border:1px solid #e2e8f0;border-radius:13px;padding:14px 14px 12px;margin-bottom:11px}"
    ".ach{display:flex;align-items:flex-start;gap:8px}"
    ".an{display:inline-block;min-width:22px;height:22px;line-height:22px;text-align:center;"
    "font-size:12px;font-weight:700;color:#fff;border-radius:6px;flex-shrink:0;margin-top:1px}"
    ".an1{background:#3730a3}.an2{background:#0f766e}"
    ".at{font-size:15.5px;font-weight:700;line-height:1.45;color:#0f172a}"
    ".ap{display:flex;flex-wrap:wrap;gap:6px;margin-top:8px}"
    ".ag{display:inline-block;font-size:11.5px;font-weight:600;padding:2px 8px;border-radius:999px}"
    ".ag1{color:#4338ca;background:#eef2ff;border:1px solid #e0e7ff}"
    ".ag2{color:#9a3412;background:#fff7ed;border:1px solid #fed7aa}"
    ".ag3{color:#475569;background:#f8fafc;border:1px solid #e2e8f0;font-weight:500}"
    ".ag4{color:#047857;background:#ecfdf5;border:1px solid #a7f3d0}"
    ".am{font-size:14.5px;line-height:1.75;color:#334155;margin:9px 0 11px}"
    ".apg{margin:0 0 8px}.apg:last-child{margin-bottom:0}"
    ".atip{background:#f8fafc;border-left:3px solid #6366f1;border-radius:0 8px 8px 0;"
    "padding:7px 10px;margin-top:8px;font-size:13.5px;line-height:1.65;color:#334155}"
    ".af{display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:6px;"
    "border-top:1px solid #f1f5f9;padding-top:9px;font-size:12.5px;color:#64748b}"
    ".asrc{font-weight:600;color:#475569}.ahost{color:#94a3b8}"
    ".arepo{font-family:ui-monospace,Menlo,Consolas,monospace;font-size:12px;color:#334155;font-weight:600}"
    ".al1{color:#2563eb;text-decoration:none;font-weight:600;white-space:nowrap}"
    ".al2{color:#0f766e;text-decoration:none;font-weight:600;white-space:nowrap}"
    ".ae{background:#fff;border:1px dashed #cbd5e1;border-radius:12px;padding:13px;"
    "margin-bottom:11px;font-size:13.5px;color:#64748b;text-align:center}"
    ".awn{background:#fffbeb;border:1px solid #fde68a;border-radius:12px;padding:10px 13px;"
    "margin-top:13px;font-size:12.5px;line-height:1.65;color:#92400e}"
    ".aft{text-align:center;font-size:11.5px;color:#94a3b8;margin-top:14px}"
    "</style>"
)


def _render_section_header(title: str, count: int, accent_color: str, badge_bg: str) -> str:
    escaped_title = html.escape(title, quote=True)
    count_label = f"{count} 条" if count > 0 else "暂无"
    return (
        '<div class="as"><div class="asl">'
        f'<span class="asb" style="background:{accent_color}"></span>'
        f'<span class="ast">{escaped_title}</span></div>'
        f'<span class="asc" style="color:{accent_color};background:{badge_bg}">{count_label}</span></div>'
    )


def _strip_tip_prefix(value: object) -> str:
    cleaned = _clean_single_line(value)
    while cleaned.startswith("💡"):
        cleaned = cleaned[1:].lstrip(" ：:-—\t ")
    return cleaned


def _render_item_body_html(item: dict) -> str:
    raw_facts = item.get("facts")
    raw_takeaway = item.get("takeaway")
    facts_str = raw_facts if isinstance(raw_facts, str) else ""
    takeaway_clean = _strip_tip_prefix(raw_takeaway)

    if facts_str.strip() or takeaway_clean:
        rendered: list[str] = []
        if facts_str.strip():
            normalized = facts_str.replace("\r\n", "\n").replace("\r", "\n").strip()
            lines = [_WHITESPACE_RE.sub(" ", line).strip() for line in normalized.split("\n")]
            for line in lines:
                if line:
                    rendered.append(f'<p class="apg">{html.escape(line, quote=True)}</p>')
        if takeaway_clean:
            rendered.append(f'<div class="atip">💡 {html.escape(takeaway_clean, quote=True)}</div>')
        return "".join(rendered)
    return _escape_multiline(item.get("summary"))


def render_alert_html(title: str, message: str, url: str = "") -> str:
    """Render a compact WeChat failure-alert card HTML."""
    title_html = _escape(title) or "⚠️ 阿浩的AI日报运行异常"
    msg_html = _escape_multiline(message) or "今日日报流程执行失败，请前往 GitHub Actions 查看日志。"
    raw_url = str(url or "").strip()
    link_html = ""
    if _is_safe_http_url(raw_url):
        safe_href = html.escape(raw_url, quote=True)
        link_html = (
            f'<div style="margin-top:12px;padding-top:10px;border-top:1px solid #fee2e2">'
            f'<a href="{safe_href}" target="_blank" rel="noopener noreferrer" '
            f'style="color:#b91c1c;font-weight:700;text-decoration:none">查看 GitHub Actions 运行日志 →</a></div>'
        )
    return (
        '<div style="background:#f5f7fa;padding:14px 12px;font-family:-apple-system,BlinkMacSystemFont,'
        "'PingFang SC','Microsoft YaHei',sans-serif;color:#1f2937\">"
        '<div style="max-width:600px;margin:0 auto;background:#fff;border:1px solid #fecaca;'
        'border-left:4px solid #dc2626;border-radius:12px;padding:16px">'
        f'<div style="font-size:16px;font-weight:700;color:#991b1b;margin-bottom:8px">{title_html}</div>'
        f'<div style="font-size:14px;line-height:1.7;color:#334155">{msg_html}</div>'
        f"{link_html}</div></div>"
    )


def _render_news_card(idx: int, item: dict) -> str:
    title_html = _escape(item.get("title")) or "未命名资讯"
    tag_html = _escape(item.get("tag"))
    summary_html = _render_item_body_html(item)
    source_html = _escape(item.get("source"))
    raw_url = str(item.get("url") or "").strip()
    has_safe_url = _is_safe_http_url(raw_url)

    tag_pill = f'<div class="ap"><span class="ag ag1">{tag_html}</span></div>' if tag_html else ""
    summary_block = f'<div class="am">{summary_html}</div>' if summary_html else ""

    left_parts: list[str] = []
    if source_html:
        left_parts.append(f'<span class="asrc">{source_html}</span>')
    if has_safe_url:
        host_html = html.escape(_display_host(raw_url), quote=True)
        if host_html:
            left_parts.append(f'<span class="ahost">{host_html}</span>')
    left_meta = " · ".join(left_parts) if left_parts else '<span class="ahost">AI 资讯</span>'

    link_html = ""
    if has_safe_url:
        safe_href = html.escape(raw_url, quote=True)
        link_html = f'<a class="al1" href="{safe_href}" target="_blank" rel="noopener noreferrer">查看原文 →</a>'

    return (
        f'<div class="ac"><div class="ach"><span class="an an1">{idx}</span>'
        f'<div class="at">{title_html}</div></div>{tag_pill}{summary_block}'
        f'<div class="af"><div>{left_meta}</div>{link_html}</div></div>'
    )


def _render_trending_card(idx: int, item: dict) -> str:
    title_html = _escape(item.get("title")) or "未命名开源项目"
    repo_html = _escape(item.get("repo"))
    language_html = _escape(item.get("language"))
    usefulness_raw = _clean_single_line(item.get("usefulness"))
    usefulness_html = html.escape(usefulness_raw, quote=True)
    summary_html = _render_item_body_html(item)
    stars_today = _safe_int(item.get("stars_today"), 0)
    total_stars = _safe_int(item.get("total_stars"), 0)
    raw_url = str(item.get("url") or "").strip()
    has_safe_url = _is_safe_http_url(raw_url)

    pills: list[str] = []
    star_parts: list[str] = []
    if stars_today > 0:
        star_parts.append(f"⭐ 今日 +{stars_today:,}")
    elif total_stars > 0:
        star_parts.append(f"⭐ {total_stars:,}")
    if language_html:
        star_parts.append(language_html)
    if star_parts:
        pills.append(f'<span class="ag ag2">{" · ".join(star_parts)}</span>')
    if stars_today > 0 and total_stars > 0:
        pills.append(f'<span class="ag ag3">总星 {total_stars:,}</span>')
    if usefulness_html:
        is_direct_use = "普通人" in usefulness_raw or "直接" in usefulness_raw
        u_cls = "ag4" if is_direct_use else "ag3"
        pills.append(f'<span class="ag {u_cls}">{usefulness_html}</span>')

    pills_block = f'<div class="ap">{"".join(pills)}</div>' if pills else ""
    summary_block = f'<div class="am">{summary_html}</div>' if summary_html else ""

    left_parts: list[str] = []
    if repo_html:
        left_parts.append(f'<span class="arepo">{repo_html}</span>')
    if has_safe_url:
        host_html = html.escape(_display_host(raw_url), quote=True)
        if host_html:
            left_parts.append(f'<span class="ahost">{host_html}</span>')
    left_meta = " · ".join(left_parts) if left_parts else '<span class="ahost">GitHub</span>'

    link_html = ""
    if has_safe_url:
        safe_href = html.escape(raw_url, quote=True)
        link_html = f'<a class="al2" href="{safe_href}" target="_blank" rel="noopener noreferrer">访问仓库 →</a>'

    return (
        f'<div class="ac"><div class="ach"><span class="an an2">{idx}</span>'
        f'<div class="at">{title_html}</div></div>{pills_block}{summary_block}'
        f'<div class="af"><div>{left_meta}</div>{link_html}</div></div>'
    )


def _render_empty_card(message: str) -> str:
    return f'<div class="ae">{html.escape(message, quote=True)}</div>'


def render_wechat_html(daily_doc: dict) -> str:
    """Render structured daily briefing JSON into compact WeChat-friendly mobile card HTML."""
    doc = daily_doc if isinstance(daily_doc, dict) else {}
    date_cn_html = html.escape(_resolve_date_cn(doc), quote=True)
    intro_html = _escape(doc.get("intro"))

    raw_news = doc.get("ai_news")
    news_items = [item for item in raw_news if isinstance(item, dict)] if isinstance(raw_news, list) else []

    raw_trending = doc.get("github_trending")
    trending_items = (
        [item for item in raw_trending if isinstance(item, dict)]
        if isinstance(raw_trending, list)
        else []
    )

    raw_warnings = doc.get("warnings")
    unique_warnings: list[str] = []
    if isinstance(raw_warnings, list):
        for warn in raw_warnings:
            cleaned = _clean_single_line(warn)
            if cleaned and cleaned not in unique_warnings:
                unique_warnings.append(cleaned)

    parts: list[str] = [_CARD_STYLE_BLOCK, '<div class="aw"><div class="ai">']

    header_parts = ['<div class="ah"><div class="aht">🗞️ 阿浩的AI日报</div>']
    if date_cn_html:
        header_parts.append(f'<div class="ahd">{date_cn_html}</div>')
    if intro_html:
        header_parts.append(f'<div class="ahi">{intro_html}</div>')
    header_parts.append("</div>")
    parts.append("".join(header_parts))

    parts.append(_render_section_header("一、AI 前沿动态", len(news_items), "#3730a3", "#eef2ff"))
    if news_items:
        for idx, item in enumerate(news_items, start=1):
            parts.append(_render_news_card(idx, item))
    else:
        parts.append(_render_empty_card("今日暂无 AI 前沿动态入选。"))

    parts.append(_render_section_header("二、GitHub 今日热榜", len(trending_items), "#0f766e", "#ecfdf5"))
    if trending_items:
        for idx, item in enumerate(trending_items, start=1):
            parts.append(_render_trending_card(idx, item))
    else:
        parts.append(_render_empty_card("今日暂无 GitHub 热榜项目入选。"))

    if unique_warnings:
        warning_lines = "".join(
            f'<div style="margin-top:4px">• {html.escape(w, quote=True)}</div>'
            for w in unique_warnings
        )
        parts.append(
            f'<div class="awn"><div style="font-weight:700;margin-bottom:2px">ℹ️ 本期小贴士</div>{warning_lines}</div>'
        )

    parts.append('<div class="aft">《阿浩的AI日报》自动精选 · 所有链接直达原始来源</div></div></div>')
    return "\n".join(parts)


def render_preview_document(daily_doc: dict, title: str | None = None) -> str:
    """Wrap rendered WeChat HTML fragment in a standalone mobile-ready UTF-8 HTML document."""
    doc_title = _clean_single_line(title) or build_push_title(daily_doc)
    escaped_title = html.escape(doc_title, quote=True)
    fragment = render_wechat_html(daily_doc)
    return (
        "<!DOCTYPE html>\n"
        '<html lang="zh-CN">\n'
        "<head>\n"
        '  <meta charset="utf-8">\n'
        '  <meta name="viewport" content="width=device-width, initial-scale=1.0">\n'
        f"  <title>{escaped_title}</title>\n"
        "</head>\n"
        '<body style="margin:0;padding:0;background:#f5f7fa;">\n'
        f"{fragment}\n"
        "</body>\n"
        "</html>\n"
    )


def send_pushplus(
    token: str,
    title: str,
    html_content: str,
    timeout: int = DEFAULT_TIMEOUT,
) -> dict:
    """Send rendered HTML briefing via PushPlus API with token-redacted error handling."""
    if not isinstance(token, str) or not token.strip():
        raise ValueError("PUSHPLUS_TOKEN is required and must be non-empty")
    if not isinstance(title, str) or not title.strip():
        raise ValueError("PushPlus title must be non-empty")
    if not isinstance(html_content, str) or not html_content.strip():
        raise ValueError("PushPlus html_content must be non-empty")

    secret_token = token.strip()
    payload = {
        "token": secret_token,
        "title": title.strip(),
        "content": html_content,
        "template": "html",
    }
    body_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        PUSHPLUS_API_URL,
        data=body_bytes,
        headers={
            "Content-Type": "application/json; charset=utf-8",
            "Accept": "application/json",
            "User-Agent": DEFAULT_USER_AGENT,
        },
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
            content_encoding = (resp.headers.get("Content-Encoding") or "").lower()
            charset = resp.headers.get_content_charset()
            response_text = _decompress_and_decode(raw, content_encoding, charset)
    except urllib.error.HTTPError as exc:
        status_code = exc.code
        reason = str(exc.reason)
        detail = ""
        try:
            err_raw = exc.read()
            if isinstance(err_raw, bytes) and err_raw:
                err_headers = getattr(exc, "headers", None)
                err_enc = (
                    (err_headers.get("Content-Encoding") or "")
                    if err_headers is not None and hasattr(err_headers, "get")
                    else ""
                )
                err_charset = (
                    err_headers.get_content_charset()
                    if err_headers is not None and hasattr(err_headers, "get_content_charset")
                    else None
                )
                try:
                    detail = _decompress_and_decode(err_raw, err_enc, err_charset).strip()[:300]
                except (EOFError, zlib.error, OSError):
                    detail = _decode_bytes_safe(err_raw, err_charset).strip()[:300]
        except Exception:
            detail = ""
        finally:
            exc.close()

        msg = _redact_token(
            f"PushPlus HTTP {status_code} {reason}: {detail}",
            secret_token,
        )
        raise RuntimeError(msg) from None
    except (
        urllib.error.URLError,
        http.client.HTTPException,
        TimeoutError,
        OSError,
        EOFError,
        zlib.error,
    ) as exc:
        msg = _redact_token(f"PushPlus request failed: {exc}", secret_token)
        raise RuntimeError(msg) from None

    try:
        data = json.loads(response_text)
    except json.JSONDecodeError as exc:
        preview = _redact_token(response_text[:300], secret_token)
        raise RuntimeError(f"PushPlus returned non-JSON response ({exc.msg}): {preview}") from None

    if not isinstance(data, dict):
        raise RuntimeError("PushPlus response root must be a JSON object")

    if data.get("code") != 200:
        err_msg = _redact_token(str(data.get("msg") or ""), secret_token)
        err_data = _redact_token(str(data.get("data") or ""), secret_token)
        detail_suffix = f" data={err_data}" if err_data else ""
        raise RuntimeError(f"PushPlus API returned code={data.get('code')} msg={err_msg}{detail_suffix}")

    return data


def _write_text_atomic(path: str, content: str) -> None:
    target = Path(path)
    parent = target.parent
    if str(parent):
        parent.mkdir(parents=True, exist_ok=True)

    tmp_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding="utf-8",
            dir=str(parent) if str(parent) else ".",
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            tmp_file.write(content)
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


def _build_arg_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Render Ahao AI Daily WeChat card HTML and deliver via PushPlus."
    )
    parser.add_argument(
        "--json",
        default=None,
        dest="json_path",
        help="Path to structured daily briefing JSON (briefings/YYYY-MM-DD.json).",
    )
    parser.add_argument(
        "--alert-title",
        default=None,
        help="Alert notification title (enables failure-alert mode without --json).",
    )
    parser.add_argument(
        "--alert-message",
        default=None,
        help="Alert notification message body (enables failure-alert mode without --json).",
    )
    parser.add_argument(
        "--alert-url",
        default=None,
        help="Optional http/https link (e.g. GitHub Actions run URL) for failure-alert mode.",
    )
    parser.add_argument(
        "--title",
        default=None,
        help="Optional PushPlus title override (defaults to '阿浩的AI日报 · M月D日').",
    )
    parser.add_argument(
        "--token",
        default=None,
        help="Optional PushPlus token (defaults to PUSHPLUS_TOKEN environment variable).",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Render and validate without requiring token or sending network requests.",
    )
    parser.add_argument(
        "--preview-out",
        default=None,
        help="Optional output path to write a standalone browser-viewable HTML preview.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_arg_parser()
    args = parser.parse_args(argv)

    is_alert_mode = bool(args.alert_title or args.alert_message)
    if is_alert_mode:
        title = _clean_single_line(args.alert_title) or _clean_single_line(args.title) or "⚠️ 阿浩的AI日报运行异常"
        message = (args.alert_message or "").strip() or "今日日报任务执行失败，请查看 GitHub Actions 日志。"
        html_fragment = render_alert_html(title, message, args.alert_url or "")
        if args.preview_out:
            _write_text_atomic(args.preview_out, html_fragment)
            print(f"preview_out={args.preview_out} preview_chars={len(html_fragment)}")
        print(f"alert=true title={title} html_chars={len(html_fragment)}")
    else:
        if not args.json_path:
            print("ERROR: --json is required unless using --alert-title/--alert-message", file=sys.stderr)
            return 2

        input_path = Path(args.json_path)
        if not input_path.exists():
            print(f"ERROR: briefing JSON not found: {input_path}", file=sys.stderr)
            return 2

        try:
            raw_text = input_path.read_text(encoding="utf-8")
            daily_doc = json.loads(raw_text)
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            print(f"ERROR: failed to read briefing JSON: {exc}", file=sys.stderr)
            return 2

        if not isinstance(daily_doc, dict):
            print("ERROR: briefing JSON root must be an object", file=sys.stderr)
            return 2

        title = _clean_single_line(args.title) or build_push_title(daily_doc)
        html_fragment = render_wechat_html(daily_doc)

        if args.preview_out:
            standalone_html = render_preview_document(daily_doc, title=title)
            _write_text_atomic(args.preview_out, standalone_html)
            print(f"preview_out={args.preview_out} preview_chars={len(standalone_html)}")

        print(f"title={title} html_chars={len(html_fragment)}")

    if args.dry_run:
        print("OK: dry-run mode, skipped PushPlus delivery")
        return 0

    token = (args.token or os.environ.get("PUSHPLUS_TOKEN") or "").strip()
    if not token:
        print(
            "ERROR: missing PushPlus token (pass --token or set PUSHPLUS_TOKEN)",
            file=sys.stderr,
        )
        return 2

    try:
        result = send_pushplus(token=token, title=title, html_content=html_fragment)
    except Exception as exc:
        print(f"ERROR: {_redact_token(str(exc), token)}", file=sys.stderr)
        return 1

    print(f"OK: pushplus delivered data={result.get('data')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
