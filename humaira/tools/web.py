"""Web search that works with any LLM backend (DuckDuckGo, no API key).

Anthropic has a built-in server-side web search, but Groq/OpenAI/Ollama don't,
so this tool gives Humaira current-information lookups regardless of provider.
"""

from __future__ import annotations

from .registry import humaira_tool


@humaira_tool()
def search_web(query: str) -> str:
    """Search the web for current information (news, facts, prices, weather,
    anything past the model's knowledge). Returns result snippets to summarize
    for the user.

    Args:
        query: What to search for.
    """
    try:
        from ddgs import DDGS
    except ImportError:
        return "Web search is unavailable (the 'ddgs' package is not installed)."

    try:
        with DDGS(timeout=8) as ddgs:
            results = list(ddgs.text(query, max_results=5))
    except Exception as e:
        return f"The web search failed or timed out: {e}"

    if not results:
        return f"No results found for '{query}'."

    lines = []
    for i, r in enumerate(results, start=1):
        title = r.get("title", "").strip()
        body = r.get("body", "").strip()
        href = r.get("href", "").strip()
        lines.append(f"{i}. {title}\n   {body}\n   {href}")
    return f"Web results for '{query}':\n" + "\n".join(lines)


@humaira_tool()
def read_webpage(url: str, max_chars: int = 6000) -> str:
    """Fetch a web page and return its readable text (to summarize an
    article, read a recipe, check a product page...). For pages that need a
    login, use look_at_screen on the open browser instead.

    Args:
        url: The page address.
        max_chars: Cap on how much text to return.
    """
    import html
    import re
    import urllib.request

    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Humaira/1.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read(3_000_000)
            charset = resp.headers.get_content_charset() or "utf-8"
        page = raw.decode(charset, "replace")
    except Exception as e:
        return f"Couldn't fetch {url}: {e}"
    title = re.search(r"<title[^>]*>(.*?)</title>", page, re.I | re.S)
    title = html.unescape(title.group(1)).strip() if title else url
    page = re.sub(r"<(script|style|noscript|svg|nav|footer|header|aside)[^>]*>.*?</\1>", " ", page, flags=re.I | re.S)
    page = re.sub(r"<br\s*/?>|</p>|</div>|</li>|</h\d>|</tr>", "\n", page, flags=re.I)
    text = re.sub(r"<[^>]+>", " ", page)
    text = html.unescape(text)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text).strip()
    max_chars = max(500, min(20000, int(max_chars)))
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n...[{len(text) - max_chars} more characters]"
    return f"{title}\n{url}\n\n{text}"
