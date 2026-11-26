#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""读取并渲染官方源清单。只做配置加载，不抓页面；抓取交给 DSH 的 web_fetch。"""

import json
import os


def load_official_sources(path):
    """返回 [{'name','region','network','focus','urls':[{'label','url'}]}]；文件缺失/损坏时返回空列表。"""
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []

    sources = data.get("sources") if isinstance(data, dict) else data
    if not isinstance(sources, list):
        return []

    out = []
    for source in sources:
        if not isinstance(source, dict):
            continue
        urls = []
        for entry in source.get("urls") or []:
            if isinstance(entry, str):
                url = entry.strip()
                label = "官方页"
            elif isinstance(entry, dict):
                url = str(entry.get("url") or "").strip()
                label = str(entry.get("label") or "官方页").strip()
            else:
                continue
            if not url.startswith("http"):
                continue
            urls.append({"label": label, "url": url})
        if not urls:
            continue
        out.append({
            "name": str(source.get("name") or "未命名").strip(),
            "region": str(source.get("region") or "").strip(),
            "network": str(source.get("network") or "").strip(),
            "focus": str(source.get("focus") or "").strip(),
            "urls": urls,
        })
    return out


def load_search_queries(path):
    """返回官方源清单里的每日搜索关键词；文件缺失/损坏时返回空列表。"""
    if not path or not os.path.exists(path):
        return []
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return []
    if not isinstance(data, dict):
        return []
    out = []
    for query in data.get("search_queries") or []:
        query = str(query).strip()
        if query:
            out.append(query)
    return out[:20]


def format_search_queries(queries):
    if not queries:
        return "（搜索关键词清单缺失；可以直接搜“AI 新模型 免费额度 限时”）"
    return "\n".join("- %s" % query for query in queries)


def format_official_sources(sources):
    if not sources:
        return "（官方源清单缺失；今天只能核验候选里的链接）"
    lines = []
    for source in sources:
        head = "- %s" % source["name"]
        tags = [tag for tag in (source.get("region"), source.get("network")) if tag]
        if tags:
            head += "（%s）" % "｜".join(tags)
        if source.get("focus"):
            head += "｜重点：%s" % source["focus"]
        lines.append(head)
        for entry in source["urls"]:
            lines.append("  · %s：%s" % (entry["label"], entry["url"]))
    return "\n".join(lines)
