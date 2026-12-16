"""用 GitHub 的公开数据更新 README 中的开源近况，不碰手写内容。"""

import html
import json
import os
import re
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

OWNER = os.environ.get("GITHUB_REPOSITORY_OWNER", "kekemao00")
README = Path(__file__).resolve().parents[2] / "README.md"
START, END = "<!-- RELEASES:START -->", "<!-- RELEASES:END -->"
LOCAL_TIME = timezone(timedelta(hours=8))


def fetch_page(url):
    headers = {"Accept": "application/vnd.github+json"}
    if token := os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as resp:
                return json.load(resp), 'rel="next"' in resp.headers.get("Link", "")
        except (urllib.error.URLError, TimeoutError) as exc:
            if attempt == 2 or (isinstance(exc, urllib.error.HTTPError) and exc.code < 500):
                raise
            time.sleep(2**attempt)


def pages(path):
    """根据 Link 翻页，始终向固定的 GitHub API 主机发送请求。"""
    page = 1
    while True:
        url = f"https://api.github.com/{path}?per_page=100&page={page}"
        data, more = fetch_page(url)
        if not isinstance(data, list):
            raise ValueError(f"{path} 未返回列表")
        yield from data
        if not more:
            return
        page += 1


def public_repos():
    for repo in pages(f"users/{OWNER}/repos"):
        if repo["private"] or repo["fork"] or repo["archived"] or repo["disabled"]:
            continue
        if repo["name"].casefold() != OWNER.casefold():
            yield repo


def timestamp(value):
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def link(label, path):
    # 标签名可能包含方括号、反引号和括号，不能直接拼进 Markdown。
    text = re.sub(r"([\\`*_\[\]~|])", r"\\\1", html.escape(label))
    return f"[{text}](https://github.com/{OWNER}/{quote(path)})"


def render(now):
    since = now - timedelta(days=30)
    active, latest = [], []
    published_projects = set()
    count = 0
    for repo in public_repos():
        name = repo["name"]
        if repo["pushed_at"] and since <= (pushed := timestamp(repo["pushed_at"])) <= now:
            active.append((pushed, name))

        # 同一项目只展示一个版本，但近 30 天的统计涵盖每次公开发布。
        releases = []
        for release in pages(f"repos/{OWNER}/{name}/releases"):
            if release["draft"] or not release["published_at"]:
                continue
            published = timestamp(release["published_at"])
            if published > now:
                continue
            releases.append((published, release["tag_name"], release["prerelease"]))
            if published >= since:
                published_projects.add(name)
                count += 1
        if releases:
            published, tag, preview = max(releases)
            latest.append((published, name, tag, preview))

    lines = [
        f"近 30 天有 **{len(active)}** 个项目更新，"
        f"**{len(published_projects)}** 个项目发布 **{count}** 个版本。",
        "",
    ]
    shown = set()
    if latest:
        lines.extend(["**最近发布**", ""])
    for published, name, tag, preview in sorted(latest, reverse=True)[:5]:
        shown.add(name)
        day = published.astimezone(LOCAL_TIME).strftime("%Y.%m.%d")
        version = link(tag, f"{name}/releases/tag/{tag}")
        suffix = "（预发布）" if preview else ""
        lines.append(f"- {link(name, name)} · {version}{suffix}　`{day}`")
    if not shown:
        lines.append("暂时还没有公开发布的版本。")

    others = [link(name, name) for _, name in sorted(active, reverse=True) if name not in shown]
    if others:
        lines.extend(["", "**其他近期更新**　" + " · ".join(others[:3])])
    return "\n".join(lines)


def update(path=README):
    original = path.read_bytes().decode("utf-8")
    if (original.count(START) != 1 or original.count(END) != 1
            or original.index(START) > original.index(END)):
        raise ValueError("README 中必须有且仅有一对顺序正确的 RELEASES 标记")
    before, _, rest = original.partition(START)
    _, _, after = rest.partition(END)
    block = render(datetime.now(timezone.utc))
    newline = "\r\n" if "\r\n" in original else "\n"
    updated = before + newline.join([START, *block.splitlines(), END]) + after
    if updated != original:
        path.write_bytes(updated.encode("utf-8"))


if __name__ == "__main__":
    update()
