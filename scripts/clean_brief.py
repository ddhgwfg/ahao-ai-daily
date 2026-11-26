#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""清洗、去重并校验羊毛日报/周报输出。"""

import argparse
import json
import os
import re
import sys

from difflib import SequenceMatcher

NUMBERS = ("1️⃣", "2️⃣", "3️⃣", "4️⃣", "5️⃣")
NEW_MARKERS = ("更新", "限时", "新模型", "新活动", "新福利", "首发", "上线", "发布", "推出", "新增")


def set_output(key, value):
    path = os.environ.get("GITHUB_OUTPUT")
    if path:
        with open(path, "a", encoding="utf-8") as f:
            f.write("%s=%s\n" % (key, value))


def load_meta(path):
    if not path or not os.path.exists(path):
        return {}
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def normalize_url(url):
    return (url or "").strip().rstrip("/")


def normalize_title(title):
    text = re.sub(r"^\s*[1-5]️⃣\s*", "", title or "")
    text = text.replace("🎁", "")
    text = re.sub(r"[^\w\u4e00-\u9fff]+", "", text).lower()
    return text


def load_seen(path):
    """返回 (已发 URL 集合, 已发标题指纹列表)。"""
    if not path or not os.path.exists(path):
        return set(), []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return set(), []
    items = data.get("items", {}) if isinstance(data, dict) else {}
    urls = set()
    titles = []
    for value in items.values():
        if not isinstance(value, dict):
            continue
        url = normalize_url(value.get("url"))
        if url:
            urls.add(url)
        title = normalize_title(value.get("title"))
        if title:
            titles.append(title)
    return urls, titles


def split_brief(text):
    parts = re.split(r"(?m)(?=^[1-5]️⃣)", text)
    header = parts[0].rstrip()
    blocks = [part.strip() for part in parts[1:] if part.strip()]
    return header, blocks


def block_title(block):
    first = block.splitlines()[0] if block else ""
    return re.sub(r"^\s*[1-5]️⃣\s*", "", first).replace("🎁", "").strip()


def block_urls(block):
    return [normalize_url(url) for url in re.findall(r"🔗 链接[：:]\s*(\S+)", block)]


def has_threshold(block):
    for line in block.splitlines():
        if line.strip().startswith("门槛") and "🌐 外网" in line:
            return True
    return False


def is_duplicate(block, seen_urls, seen_titles):
    first = block_title(block)
    marked_new = any(marker in first for marker in NEW_MARKERS)
    title = normalize_title(first)

    for old in seen_titles:
        if not old:
            continue
        if title == old:
            return True
        if marked_new:
            # 同一个“新模型/限时”条目重发一次，标题通常一模一样，仍然要去重；
            # 标题只要有变化（比如 Gemini 4 → Gemini 5），就允许借同一个官网 URL 再发。
            continue
        if len(title) >= 8 and len(old) >= 8 and (title in old or old in title):
            return True
        if SequenceMatcher(None, title, old).ratio() >= 0.7:
            return True

    # 标题已发过就直接丢；同一个官方 URL 也视为同一活动。
    # 标题带“更新/限时/新模型”等标记的，允许借同一个 URL 承载新一代活动。
    if set(block_urls(block)) & seen_urls:
        return not marked_new
    return False


def rebuild(header, blocks):
    numbered = []
    for index, block in enumerate(blocks):
        number = NUMBERS[index] if index < len(NUMBERS) else "%d." % (index + 1)
        numbered.append(re.sub(r"^\s*[1-5]️⃣", number, block, count=1))
    if not numbered:
        return header + "\n"
    return header + "\n\n" + "\n\n".join(numbered) + "\n"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True)
    ap.add_argument("--min-items", type=int, default=2)
    ap.add_argument("--max-items", type=int, default=5)
    ap.add_argument("--source-meta", default="source_meta.json")
    ap.add_argument("--seen", default=os.path.join("state", "seen.json"))
    args = ap.parse_args()

    meta = load_meta(args.source_meta)
    degraded = bool(meta.get("degraded"))
    candidate_count = meta.get("candidate_count")

    with open(args.file, "r", encoding="utf-8-sig") as f:
        raw = f.read()

    if "NO_DEALS" in raw:
        with open(args.file, "w", encoding="utf-8", newline="\n") as f:
            f.write("NO_DEALS\n")
        print("OK: NO_DEALS，跳过推送")
        set_output("skip", "true")
        return 0

    lines = [ln for ln in raw.replace("\r\n", "\n").split("\n") if not ln.strip().startswith("```")]
    start = None
    for index, line in enumerate(lines):
        if "AI 羊毛" in line:
            start = index
            break

    if start is None:
        print("ERROR: 输出里找不到「AI 羊毛日报/周报」", file=sys.stderr)
        return 1

    text = "\n".join(lines[start:]).strip() + "\n"
    header, blocks = split_brief(text)

    if not blocks:
        if degraded or candidate_count == 0:
            with open(args.file, "w", encoding="utf-8", newline="\n") as f:
                f.write("NO_DEALS\n")
            print("OK: 降级模式下没有可用条目，按 NO_DEALS 跳过")
            set_output("skip", "true")
            return 0
        print("ERROR: 输出里没有条目", file=sys.stderr)
        return 1

    seen_urls, seen_titles = load_seen(args.seen)
    kept = []
    kept_urls = set()
    kept_titles = []
    dropped = 0
    for block in blocks:
        if is_duplicate(block, seen_urls | kept_urls, seen_titles + kept_titles):
            dropped += 1
            print("DEDUPE: 已发过/重复，跳过：%s" % block_title(block)[:48], file=sys.stderr)
        else:
            kept.append(block)
            kept_urls.update(block_urls(block))
            title = normalize_title(block_title(block))
            if title:
                kept_titles.append(title)

    if not kept:
        with open(args.file, "w", encoding="utf-8", newline="\n") as f:
            f.write("NO_DEALS\n")
        print("OK: 全部是已发过的常驻政策，按 NO_DEALS 跳过")
        set_output("skip", "true")
        return 0

    missing = [block_title(block) for block in kept if not has_threshold(block)]
    if missing:
        print(
            "ERROR: 以下条目“门槛”缺少 🌐 外网：%s" % "；".join(missing[:5]),
            file=sys.stderr,
        )
        return 1

    items = len(kept)
    tutorials = sum(1 for block in kept if "领法" in block)
    links = sum(1 for block in kept if "🔗 链接" in block)
    thresholds = sum(1 for block in kept if has_threshold(block))
    effective_min = 1 if degraded or candidate_count == 0 or dropped else args.min_items

    if items > args.max_items:
        print("ERROR: 条数 %d，最多 %d 条" % (items, args.max_items), file=sys.stderr)
        return 1
    if items < effective_min:
        print(
            "ERROR: 条数 %d，应在 %d–%d 之间（%s）" % (
                items, effective_min, args.max_items,
                "降级/去重后" if effective_min != args.min_items else "正常",
            ),
            file=sys.stderr,
        )
        return 1
    if tutorials < items or links < items:
        print(
            "ERROR: 字段不全：items=%d 领法=%d 链接=%d" % (items, tutorials, links),
            file=sys.stderr,
        )
        return 1

    warning = ""
    if degraded:
        if meta.get("mode") == "cache":
            warning = "⚠️ 上游数据源暂不可用，本期基于本地缓存生成，可能有遗漏。"
        else:
            warning = "⚠️ 上游数据源暂不可用，本期基于官方源生成，可能有遗漏。"
    elif meta.get("stale"):
        warning = "⚠️ 数据源已 %d 天未更新，本期可能有遗漏。" % meta.get("stale_days", 0)

    text = rebuild(header, kept)
    if warning:
        text = text.rstrip() + "\n\n" + warning + "\n"

    with open(args.file, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)

    print("OK: items=%d dropped=%d thresholds=%d tutorials=%d links=%d chars=%d mode=%s" % (
        items, dropped, thresholds, tutorials, links, len(text), meta.get("mode", "upstream")
    ))
    set_output("skip", "false")
    return 0


if __name__ == "__main__":
    sys.exit(main())
