#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从 wool-gathering 读取 AI 活动库，筛出“今天还能领、没发过”的候选。

上游不可用时自动回退到 state/upstream_cache.json，保证日报降级运行、不中断。
"""

import argparse
import hashlib
import json
import os
import sys
import tempfile
import urllib.request

from datetime import datetime

UPSTREAM = "https://raw.githubusercontent.com/jiuyuan233/wool-gathering/main/data/ai/activities.json"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CACHE_VERSION = 1

FREE_WORDS = (
    "免费", "试用", "额度", "送", "领", "白嫖", "0元", "0 元", "token", "tokens",
    "积分", "credit", "credits", "free", "赠送", "体验",
)
BAD_WORDS = ("大会员", "vip", "优惠", "折扣", "8折", "8 折", "低价", "促销", "代金券", "满减")
BAD_URL_EXT = (".png", ".jpg", ".jpeg", ".webp", ".avif", ".gif", ".svg")


def parse_date(value):
    if not value:
        return None
    text = str(value)[:10]
    try:
        return datetime.strptime(text, "%Y-%m-%d").date()
    except ValueError:
        return None


def normalize(url):
    return (url or "").strip().rstrip("/")


def load_source(location, timeout=40):
    """返回 (raw_bytes, parsed_json)。支持 http(s) URL 和本地路径（测试用）。"""
    if location.startswith(("http://", "https://")):
        req = urllib.request.Request(location, headers={"User-Agent": "ai-wool-daily/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read()
    else:
        with open(location, "rb") as f:
            raw = f.read()
    return raw, json.loads(raw.decode("utf-8-sig"))


def string_list(value):
    out = []
    if not isinstance(value, list):
        return out
    for entry in value:
        if isinstance(entry, dict):
            entry = entry.get("name") or entry.get("label") or ""
        entry = str(entry).strip()
        if entry:
            out.append(entry)
    return out[:10]


def normalize_item(item):
    """只保留日报需要的字段，缓存也按这个结构存，避免整份上游 JSON 进 git。"""
    if not isinstance(item, dict):
        return None
    return {
        "id": str(item.get("id") or "").strip(),
        "title": str(item.get("title") or "").replace("\n", " ").strip(),
        "category": str(item.get("category") or "").strip(),
        "source_url": str(item.get("source_url") or "").strip(),
        "claim_url": str(item.get("claim_url") or "").strip(),
        "start_date": str(item.get("start_date") or "")[:10],
        "end_date": str(item.get("end_date") or "")[:10],
        "value": str(item.get("value") or "").strip(),
        "requirements": string_list(item.get("requirements")),
        "description": str(item.get("description") or "").replace("\n", " ").strip(),
        "tags": string_list(item.get("tags")),
        "discovered_at": str(item.get("discovered_at") or "")[:10],
        "last_seen": str(item.get("last_seen") or "")[:10],
        "status": str(item.get("status") or "").strip(),
    }


def clean_items(values):
    out = []
    for value in values:
        item = normalize_item(value)
        if item and item["id"] and item["title"]:
            out.append(item)
    return out


def read_cache(path):
    if not os.path.exists(path):
        return None
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError) as exc:
        print("WARN: 本地缓存不可读，忽略：%r" % (exc,), file=sys.stderr)
        return None
    if not isinstance(data, dict) or not isinstance(data.get("items"), list):
        print("WARN: 本地缓存格式不对，忽略", file=sys.stderr)
        return None
    return data


def write_cache(path, source, raw, items):
    payload = {
        "version": CACHE_VERSION,
        "source": source,
        "source_repo": "https://github.com/jiuyuan233/wool-gathering",
        "license": "MIT",
        "content_sha1": hashlib.sha1(raw).hexdigest(),
        "fetched_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "count": len(items),
        "items": items,
    }
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=directory, prefix=".upstream_cache.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(payload, f, ensure_ascii=False, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    return payload


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--date", required=True, help="今天，YYYY-MM-DD")
    ap.add_argument("--out", default=os.path.join(ROOT, "candidates.json"))
    ap.add_argument("--meta-out", default=os.path.join(ROOT, "source_meta.json"))
    ap.add_argument("--state", default=os.path.join(ROOT, "state", "seen.json"))
    ap.add_argument("--cache", default=os.path.join(ROOT, "state", "upstream_cache.json"))
    ap.add_argument("--upstream", default=UPSTREAM, help="上游 JSON URL，或本地路径（测试用）")
    ap.add_argument("--limit", type=int, default=30)
    args = ap.parse_args()

    today = datetime.strptime(args.date, "%Y-%m-%d").date()

    seen = {}
    if os.path.exists(args.state):
        try:
            with open(args.state, "r", encoding="utf-8-sig") as f:
                seen = json.load(f).get("items", {})
        except (OSError, ValueError) as exc:
            print("WARN: 已发记录不可读，忽略：%r" % (exc,), file=sys.stderr)
    seen_urls = {normalize(v.get("url")) for v in seen.values() if v.get("url")}

    mode = "upstream"
    degraded = False
    reason = ""
    cache_fetched_at = ""
    items = []
    raw = None

    try:
        raw, data = load_source(args.upstream)
        if not isinstance(data, list):
            raise ValueError("上游返回的不是列表")
        if not data:
            raise ValueError("上游返回空列表")
        items = clean_items(data)
        if not items:
            raise ValueError("上游没有可用条目")
    except Exception as exc:
        reason = "%s: %s" % (type(exc).__name__, exc)
        print("WARN: 拉取上游失败：%s" % reason, file=sys.stderr)
        raw = None

    cache = read_cache(args.cache)

    if raw is not None:
        try:
            sha = hashlib.sha1(raw).hexdigest()
            if not cache or cache.get("content_sha1") != sha:
                payload = write_cache(args.cache, args.upstream, raw, items)
                cache_fetched_at = payload["fetched_at"]
                print("cache: updated (%d items)" % len(items))
            else:
                cache_fetched_at = str(cache.get("fetched_at") or "")
                print("cache: unchanged")
        except Exception as exc:
            print("WARN: 写本地缓存失败（不影响本次日报）：%r" % (exc,), file=sys.stderr)
            cache_fetched_at = str((cache or {}).get("fetched_at") or "")
    else:
        degraded = True
        if cache and cache.get("items"):
            mode = "cache"
            items = clean_items(cache["items"])
            cache_fetched_at = str(cache.get("fetched_at") or "")
            reason += "；已回退本地缓存（%d 条）" % len(items)
            print("WARN: 使用本地缓存：%d 条" % len(items), file=sys.stderr)
        else:
            mode = "empty"
            items = []
            reason += "；且无本地缓存"
            print("WARN: 无上游、无缓存，今天没有候选", file=sys.stderr)

    dates = []
    for item in items:
        for key in ("last_seen", "discovered_at"):
            value = parse_date(item.get(key))
            if value:
                dates.append(value)
    latest = max(dates) if dates else None
    stale_days = max(0, (today - latest).days) if latest else 999
    stale = latest is None or stale_days > 3

    out = []
    seen_titles = set()

    for item in items:
        if item.get("status") != "active":
            continue
        cid = item.get("id")
        if not cid or cid in seen:
            continue

        end = parse_date(item.get("end_date"))
        if end and end < today:
            continue

        claim = (item.get("claim_url") or "").strip()
        source_url = (item.get("source_url") or "").strip()
        if not claim.startswith("http"):
            continue
        if normalize(claim) in seen_urls or normalize(source_url) in seen_urls:
            continue
        if claim.lower().endswith(BAD_URL_EXT):
            continue

        title = item.get("title") or ""
        if not title:
            continue

        text = "%s %s %s" % (title, item.get("description") or "", item.get("value") or "")
        low = text.lower()
        if not any(word.lower() in low for word in FREE_WORDS):
            continue

        title_low = title.lower()
        value_low = str(item.get("value") or "").lower()
        if any(bad.lower() in title_low for bad in BAD_WORDS):
            if not any(good in title_low or good in value_low for good in ("免费", "送", "领", "0元", "额度", "白嫖")):
                continue

        dedupe_key = title[:30]
        if dedupe_key in seen_titles:
            continue
        seen_titles.add(dedupe_key)

        out.append({
            "id": cid,
            "title": title[:120],
            "value": (item.get("value") or "").strip()[:80],
            "requirements": item.get("requirements") or [],
            "end_date": item.get("end_date") or "",
            "claim_url": claim,
            "source_url": source_url,
            "description": (item.get("description") or "").replace("\n", " ").strip()[:160],
            "discovered_at": str(item.get("discovered_at") or "")[:10],
            "tags": item.get("tags") or [],
        })

    out.sort(key=lambda z: (z["discovered_at"], 1 if z["value"] else 0), reverse=True)
    out = out[: args.limit]

    meta = {
        "mode": mode,
        "degraded": degraded,
        "reason": reason,
        "latest_seen": latest.isoformat() if latest else "",
        "stale_days": stale_days,
        "stale": stale,
        "cache_fetched_at": cache_fetched_at,
        "candidate_count": len(out),
        "source": args.upstream,
    }
    with open(args.meta_out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(meta, f, ensure_ascii=False, indent=2)
        f.write("\n")

    with open(args.out, "w", encoding="utf-8", newline="\n") as f:
        json.dump(out, f, ensure_ascii=False, indent=2)
        f.write("\n")

    print("source_mode=%s degraded=%s reason=%s" % (mode, degraded, reason or "-"))
    print("source_latest=%s stale_days=%d stale=%s cache=%s" % (
        meta["latest_seen"] or "unknown", stale_days, stale, cache_fetched_at or "-"
    ))
    print("candidates=%d" % len(out))
    for item in out[:12]:
        print("- %s | %s | 截止 %s | %s" % (
            item["id"], item["title"][:56], item["end_date"] or "长期", item["value"][:28]
        ))
    return 0


if __name__ == "__main__":
    sys.exit(main())
