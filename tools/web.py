"""SearXNG search and HTTP page extraction."""

import json
import re
from html.parser import HTMLParser
from urllib.parse import urlparse

import httpx

from .runtime import MAX_TOOL_RESULT_LENGTH, debug

SEARXNG_URL = "http://127.0.0.1:8080"
HTTP = httpx.Client(timeout=30, follow_redirects=True)


def web_search(query: str) -> str:
    try:
        response = HTTP.get(
            f"{SEARXNG_URL}/search",
            params={"q": query, "format": "json"},
        )
        response.raise_for_status()
        results = [
            {
                "title": item.get("title", ""),
                "url": item.get("url", ""),
                "content": str(item.get("content", ""))[:480],
            }
            for item in response.json().get("results", [])
        ]
        while results and len(json.dumps(results)) > 8500:
            results.pop()
        return json.dumps(results, ensure_ascii=False)
    except Exception as exc:
        error = f"SearXNG search failed: {type(exc).__name__}: {exc}"
        debug(f"[Tool error] {error}")
        return error


class TextExtractor(HTMLParser):
    SKIP_TAGS = {"script", "style", "noscript", "svg", "nav", "footer", "header"}
    BLOCK_TAGS = {
        "p",
        "div",
        "article",
        "section",
        "main",
        "br",
        "h1",
        "h2",
        "h3",
        "h4",
        "li",
        "tr",
    }

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self.skip_stack: list[str] = []

    def handle_starttag(self, tag, attrs):
        if self.skip_stack:
            self.skip_stack.append(tag)
        elif tag in self.SKIP_TAGS:
            self.skip_stack.append(tag)
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if self.skip_stack:
            if tag in self.skip_stack:
                index = len(self.skip_stack) - 1 - self.skip_stack[::-1].index(tag)
                self.skip_stack = self.skip_stack[:index]
        elif tag in self.BLOCK_TAGS:
            self.parts.append("\n")

    def handle_data(self, data):
        if not self.skip_stack:
            value = data.strip()
            if value:
                self.parts.append(value)

    def get_text(self):
        value = " ".join(self.parts)
        value = re.sub(r"[ \t]+", " ", value)
        value = re.sub(r" *\n *", "\n", value)
        value = re.sub(r"\n{3,}", "\n\n", value)
        return value.strip()


def web_fetch(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        return "Error: Invalid URL."
    try:
        response = HTTP.get(
            url,
            headers={"User-Agent": "Mozilla/5.0 (compatible; Jarvis/1.0)"},
        )
        response.raise_for_status()
        content_type = response.headers.get("content-type", "")
        if "html" not in content_type.lower():
            return (
                f"URL: {url}\nContent type: {content_type}\n\n"
                f"{response.text[:MAX_TOOL_RESULT_LENGTH]}"
            )
        parser = TextExtractor()
        parser.feed(response.text)
        content = parser.get_text()
        if not content:
            return f"No readable text extracted from {url}"
        return f"URL: {url}\n\n{content[:MAX_TOOL_RESULT_LENGTH]}"
    except httpx.HTTPStatusError as exc:
        return (
            f"HTTP error fetching {url}: "
            f"{exc.response.status_code} {exc.response.reason_phrase}"
        )
    except httpx.RequestError as exc:
        return f"Network error fetching {url}: {exc}"
    except Exception as exc:
        return f"Error fetching {url}: {type(exc).__name__}: {exc}"


def close():
    HTTP.close()
