#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""渲染每周“主动发现”任务指令。"""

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


def format_seen(path):
    if not os.path.exists(path):
        return "（暂无）"
    with open(path, "r", encoding="utf-8") as f:
        state = json.load(f)
    items = state.get("items", {})
    rows = sorted(items.items(), key=lambda kv: kv[1].get("date", ""), reverse=True)[:30]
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


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="今天，YYYY-MM-DD")
    ap.add_argument("--state", default=os.path.join(ROOT, "state", "seen.json"))
    ap.add_argument("--official-sources", default=os.path.join(ROOT, "official_sources.json"))
    ap.add_argument("--template", default=os.path.join(ROOT, "prompt.weekly.md"))
    ap.add_argument("--out", default="", help="写到文件（UTF-8）；不填则输出到 stdout")
    args = ap.parse_args()

    today = datetime.strptime(args.date, "%Y-%m-%d").date()

    with open(args.template, "r", encoding="utf-8") as f:
        text = f.read()

    text = (
        text.replace("{{TODAY}}", today.isoformat())
        .replace("{{TODAY_CN}}", cn_date(today))
        .replace("{{SEEN}}", format_seen(args.state))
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
