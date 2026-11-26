#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""把日报推送到 PushPlus，再送达微信。

默认用 HTML 模板，避免 Markdown 把单行换行折叠成一段。

用法:
    python scripts/push-wechat.py --file briefings/2026-11-16.md
    python scripts/push-wechat.py --file xxx.md --token <PushPlus token>
    python scripts/push-wechat.py --file xxx.md --dry-run
    python scripts/push-wechat.py --file xxx.md --format markdown

token 读取顺序: --token > 环境变量 PUSHPLUS_TOKEN > scripts/.pushplus-token
"""

import argparse
import html
import json
import os
import re
import sys
import urllib.request

API = "https://www.pushplus.plus/send"
URL_RE = re.compile(r"https?://[A-Za-z0-9\-._~:/?#\[\]@!$&'()*+,;=%]+")


def to_html(content):
    parts = []
    for line in content.replace("\r\n", "\n").split("\n"):
        text = line.strip()
        if not text:
            continue
        escaped = html.escape(text, quote=False)
        escaped = URL_RE.sub(lambda m: '<a href="%s">%s</a>' % (m.group(0), m.group(0)), escaped)
        if text.startswith("🥚"):
            parts.append('<h2 style="font-size:18px;line-height:1.5;margin:0 0 14px;">%s</h2>' % escaped)
        elif re.match(r"^[1-5]️⃣", text):
            parts.append(
                '<p style="font-size:16px;font-weight:700;line-height:1.6;margin:22px 0 8px;">%s</p>' % escaped
            )
        elif text.startswith("🔗"):
            parts.append('<p style="font-size:14px;line-height:1.7;margin:6px 0 0;">%s</p>' % escaped)
        else:
            parts.append('<p style="font-size:14px;line-height:1.8;margin:4px 0;">%s</p>' % escaped)
    return (
        '<div style="font-family:-apple-system,BlinkMacSystemFont,\'Helvetica Neue\',Arial,sans-serif;'
        'color:#222;">\n%s\n</div>' % "\n".join(parts)
    )


def read_token(cli_token):
    token = (cli_token or os.environ.get("PUSHPLUS_TOKEN") or "").strip()
    if token:
        return token
    token_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), ".pushplus-token")
    if os.path.exists(token_file):
        with open(token_file, "r", encoding="utf-8-sig") as f:
            return f.read().strip()
    return ""


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--file", required=True, help="早报 Markdown 文件")
    ap.add_argument("--title", default=None)
    ap.add_argument("--token", default=None)
    ap.add_argument("--format", choices=("html", "markdown"), default="html")
    ap.add_argument("--dry-run", action="store_true", help="只校验内容，不发送")
    args = ap.parse_args()

    if not os.path.exists(args.file):
        print("ERROR: 文件不存在: %s" % args.file, file=sys.stderr)
        return 2

    with open(args.file, "r", encoding="utf-8-sig") as f:
        content = f.read().strip()

    if not content:
        print("ERROR: 文件为空: %s" % args.file, file=sys.stderr)
        return 2

    title = args.title
    if not title:
        stem = os.path.splitext(os.path.basename(args.file))[0]
        try:
            _, month, day = stem.split("-")
            title = "AI 羊毛日报 %d月%d日" % (int(month), int(day))
        except ValueError:
            title = "AI 羊毛日报"

    if args.format == "html":
        body_content = to_html(content)
        template = "html"
    else:
        body_content = content
        template = "markdown"

    print("content_chars=%d body_chars=%d template=%s title=%s" % (
        len(content), len(body_content), template, title
    ))
    if args.dry_run:
        print("OK: dry-run，未发送")
        return 0

    token = read_token(args.token)
    if not token:
        print(
            "ERROR: 缺少 token。设置环境变量 PUSHPLUS_TOKEN，"
            "或把 token 写入 scripts/.pushplus-token",
            file=sys.stderr,
        )
        return 2

    payload = json.dumps(
        {
            "token": token,
            "title": title,
            "content": body_content,
            "template": template,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    req = urllib.request.Request(
        API,
        data=payload,
        headers={"Content-Type": "application/json; charset=utf-8"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = resp.read().decode("utf-8", "replace")
    except Exception as exc:  # 网络、TLS、超时
        print("ERROR: 请求失败: %r" % (exc,), file=sys.stderr)
        return 3

    try:
        data = json.loads(body)
    except ValueError:
        print("ERROR: 响应不是 JSON: %s" % body[:300], file=sys.stderr)
        return 4

    if data.get("code") != 200:
        print(
            "ERROR: PushPlus 返回 code=%s msg=%s" % (data.get("code"), data.get("msg")),
            file=sys.stderr,
        )
        return 5

    print("OK: %s" % data.get("data"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
