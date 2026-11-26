#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把这次发出去的羊毛记进 seen.json，避免明天重复。"""

import argparse
import hashlib
import json
import os
import re
import sys

from datetime import datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def normalize(url):
    return (url or "").strip().rstrip("/")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True)
    ap.add_argument("--brief", required=True)
    ap.add_argument("--candidates", default=os.path.join(ROOT, "candidates.json"))
    ap.add_argument("--state", default=os.path.join(ROOT, "state", "seen.json"))
    args = ap.parse_args()

    today = datetime.strptime(args.date, "%Y-%m-%d").date()

    with open(args.brief, "r", encoding="utf-8-sig") as f:
        brief = f.read()
    if "NO_DEALS" in brief:
        print("NO_DEALS，不更新状态")
        return 0

    candidates = []
    if os.path.exists(args.candidates):
        with open(args.candidates, "r", encoding="utf-8") as f:
            candidates = json.load(f)

    state = {"items": {}}
    if os.path.exists(args.state):
        with open(args.state, "r", encoding="utf-8") as f:
            state = json.load(f)
    items = state.setdefault("items", {})

    blocks = re.split(r"(?m)(?=^[1-5]️⃣)", brief)
    added = 0

    for block in blocks:
        block = block.strip()
        if not block:
            continue
        if "🔗 链接" not in block and "领法" not in block:
            continue

        first_line = block.splitlines()[0]
        match = re.match(r"^\s*[1-5]️⃣\s*(.+)$", first_line)
        title = (match.group(1) if match else first_line).replace("🎁", "").strip()
        urls = [normalize(u) for u in re.findall(r"🔗 链接[：:]\s*(\S+)", block)]

        found = None
        for cand in candidates:
            cand_urls = {normalize(cand.get("claim_url")), normalize(cand.get("source_url"))}
            if cand_urls & set(urls):
                found = cand
                break
        if not found and title:
            needle = title[:8]
            for cand in candidates:
                if needle and (needle in cand.get("title", "") or cand.get("title", "")[:8] in title):
                    found = cand
                    break

        if not found:
            if urls:
                key = "url-" + hashlib.sha1(urls[0].encode("utf-8")).hexdigest()[:12]
                if key not in items:
                    added += 1
                items[key] = {"date": today.isoformat(), "title": title[:80], "url": urls[0]}
            else:
                print("WARN: 无法匹配候选：%s" % title[:40], file=sys.stderr)
            continue

        cid = found["id"]
        if cid not in items:
            added += 1
        items[cid] = {
            "date": today.isoformat(),
            # 存“实际发出去的标题”，不要存候选旧标题；否则去重时对不上新模型/新活动。
            "title": title[:80] or found.get("title", "")[:80],
            "url": urls[0] if urls else normalize(found.get("claim_url")),
        }

    cutoff = (today - timedelta(days=365)).isoformat()
    state["items"] = {k: v for k, v in items.items() if v.get("date", "") >= cutoff}

    os.makedirs(os.path.dirname(os.path.abspath(args.state)), exist_ok=True)
    with open(args.state, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print("state: added=%d total=%d" % (added, len(state["items"])))
    return 0


if __name__ == "__main__":
    sys.exit(main())
