"""Get posting text: from a file Jordy pasted (default) or from one URL he gave, only if robots.txt allows it."""

from __future__ import annotations

import re
from html.parser import HTMLParser
from pathlib import Path
from urllib import robotparser
from urllib.parse import urlparse

import httpx

USER_AGENT = "job-scout-agent/0.1 (personal job search; single page on request)"


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head"}

    def __init__(self):
        super().__init__()
        self.parts, self.skip = [], 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in ("p", "br", "li", "h1", "h2", "h3", "div", "tr"):
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1

    def handle_data(self, data):
        if not self.skip:
            self.parts.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    return re.sub(r"\n\s*\n+", "\n\n", re.sub(r"[ \t]+", " ", "".join(p.parts))).strip()


class NotAllowed(Exception):
    pass


def allowed(url: str, client: httpx.Client) -> bool:
    parts = urlparse(url)
    robots_url = f"{parts.scheme}://{parts.netloc}/robots.txt"
    try:
        r = client.get(robots_url, timeout=15)
    except httpx.HTTPError:
        return False                       # cannot check -> do not fetch
    if r.status_code == 404:
        return True                        # no robots.txt = no restriction
    if r.status_code >= 400:
        return False
    rp = robotparser.RobotFileParser()
    rp.parse(r.text.splitlines())
    return rp.can_fetch(USER_AGENT, url)


def fetch_url(url: str, client: httpx.Client | None = None) -> str:
    client = client or httpx.Client(headers={"User-Agent": USER_AGENT}, follow_redirects=True, timeout=30)
    if not allowed(url, client):
        raise NotAllowed(f"robots.txt does not allow fetching {url}; paste the posting text into inbox/ instead")
    r = client.get(url)
    r.raise_for_status()
    return html_to_text(r.text)


def read_inbox_file(path: Path) -> tuple[str, str, str]:
    """inbox file format: optional header lines 'Link: ...' and 'Sumber: ...', then the posting text."""
    text = path.read_text(encoding="utf-8")
    link = re.search(r"^Link:\s*(\S+)", text, re.M | re.I)
    source = re.search(r"^Sumber:\s*(.+)$", text, re.M | re.I)
    return text, (link.group(1) if link else ""), (source.group(1).strip() if source else "Lainnya")
