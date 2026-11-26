#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把候选和已发记录渲染成当天的羊毛任务指令。"""

import argparse
import json
import os
import sys

from datetime import datetime

from sources import (
    format_official_sources,
    format_search_queries,
    load_official_sources,
    load_search_queries,
)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def cn_date(value):
    return "%d年%d月%d日" % (value.year, value.month, value.day)


def format_candidates(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not data:
        return "（今天没有候选；请直接核验第四节的官方源，找不到就输出 NO_DEALS）"
    lines = []
    for item in data:
        req = "、".join(item.get("requirements") or []) or "无"
        lines.append(
            "- [%s] %s | 权益: %s | 截止: %s | 门槛: %s | 链接: %s | 来源: %s | 说明: %s"
            % (
                item.get("id", ""),
                item.get("title", ""),
                item.get("value") or "未写",
                item.get("end_date") or "长期",
                req,
                item.get("claim_url", ""),
                item.get("source_url", ""),
                item.get("description", ""),
            )
        )
    return "\n".join(lines)


def format_seen(path):
    if not os.path.exists(path):
        return "（暂无）"
    with open(path, "r", encoding="utf-8") as f:
        state = json.load(f)
    items = state.get("items", {})
    rows = sorted(items.items(), key=lambda kv: kv[1].get("date", ""), reverse=True)[:20]
    if not rows:
        return "（暂无）"
    lines = []
    for _, value in rows:
        url = value.get("url") or ""
        lines.append("- %s（%s）%s" % (
            value.get("title", ""), value.get("date", ""),
            "｜%s" % url if url else "",
        ))
    return "\n".join(lines)


def format_source_note(path):
    if not os.path.exists(path):
        return "（数据源状态未知）"
    with open(path, "r", encoding="utf-8") as f:
        meta = json.load(f)

    mode = meta.get("mode") or "upstream"
    latest = meta.get("latest_seen") or "未知"
    cache_at = str(meta.get("cache_fetched_at") or "")[:10] or "未知"

    if mode == "cache":
        return (
            "⚠️ 上游暂不可用，已回退本地缓存（缓存内容更新于 %s，数据源最新条目 %s）。"
            "候选可能不全，请按第四节官方源补足。" % (cache_at, latest)
        )
    if mode == "empty":
        return (
            "⚠️ 上游暂不可用，且没有本地缓存。今天没有候选，"
            "请直接按第四节官方源找；找不到就输出 NO_DEALS，不要编造。"
        )
    if meta.get("stale"):
        return "⚠️ 数据源最新更新：%s，已 %d 天未更新，今天可能有遗漏" % (latest, meta.get("stale_days", 0))
    return "数据源最新更新：%s（正常）" % latest


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="今天，YYYY-MM-DD")
    ap.add_argument("--candidates", default=os.path.join(ROOT, "candidates.json"))
    ap.add_argument("--state", default=os.path.join(ROOT, "state", "seen.json"))
    ap.add_argument("--source-meta", default=os.path.join(ROOT, "source_meta.json"))
    ap.add_argument("--official-sources", default=os.path.join(ROOT, "official_sources.json"))
    ap.add_argument("--template", default=os.path.join(ROOT, "prompt.template.md"))
    ap.add_argument("--out", default="", help="写到文件（UTF-8）；不填则输出到 stdout")
    args = ap.parse_args()

    today = datetime.strptime(args.date, "%Y-%m-%d").date()

    with open(args.template, "r", encoding="utf-8") as f:
        text = f.read()

    text = (
        text.replace("{{TODAY}}", today.isoformat())
        .replace("{{TODAY_CN}}", cn_date(today))
        .replace("{{CANDIDATES}}", format_candidates(args.candidates))
        .replace("{{SEEN}}", format_seen(args.state))
        .replace("{{SOURCE_NOTE}}", format_source_note(args.source_meta))
        .replace("{{OFFICIAL_SOURCES}}", format_official_sources(load_official_sources(args.official_sources)))
        .replace("{{SEARCH_QUERIES}}", format_search_queries(load_search_queries(args.official_sources)))
    )

    if not text.endswith("\n"):
        text += "\n"

    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        print("prompt written: %s (%d chars)" % (args.out, len(text)))
        return 0

    try:
        sys.stdout.reconfigure(encoding="utf-8")
    except AttributeError:
        pass
    sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
