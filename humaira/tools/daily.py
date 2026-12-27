"""Day-to-day life tools: a morning/evening briefing and news headlines."""

from __future__ import annotations

import datetime as dt

from .registry import humaira_tool


def _weather_line(city: str) -> str:
    from .knowledge import get_weather

    return get_weather.call({"location": city})


def _news(query: str, count: int) -> list[str]:
    from ddgs import DDGS

    with DDGS(timeout=8) as d:
        items = list(d.news(query or "top news today", max_results=count))
    out = []
    for it in items:
        title = (it.get("title") or "").strip()
        src = (it.get("source") or "").strip()
        if title:
            out.append(f"{title}" + (f" ({src})" if src else ""))
    return out


@humaira_tool()
def get_news(topic: str = "", count: int = 5) -> str:
    """Latest news headlines (free, no key). Give a topic for specific news.

    Args:
        topic: e.g. "technology", "cricket", "India", or empty for top news.
        count: How many headlines (1-10).
    """
    try:
        count = max(1, min(10, int(count)))
    except (TypeError, ValueError):
        count = 5
    try:
        lines = _news(topic, count)
    except Exception as e:
        return f"I couldn't fetch the news right now: {e}"
    if not lines:
        return "No headlines found."
    return "Headlines:\n" + "\n".join(f"- {l}" for l in lines)


@humaira_tool()
def daily_briefing(include_news: bool = True) -> str:
    """A spoken-style summary of the user's day: date and time, weather in
    their city, battery, today's reminders, open to-dos, unread email count,
    and a few headlines. Use when the user says good morning, asks what's on
    today, or wants a briefing. Summarize it warmly; don't read it verbatim.

    Args:
        include_news: Include top headlines (slightly slower).
    """
    from ..config import get_settings
    from . import reminders, todo

    settings = get_settings()
    now = dt.datetime.now()
    parts = [f"Now: {now.strftime('%A, %d %B %Y, %I:%M %p').replace(' 0', ' ')}"]

    city = (settings.get("app.city") or "").strip()
    if city:
        try:
            parts.append(_weather_line(city))
        except Exception as e:
            parts.append(f"Weather unavailable ({e}).")
    else:
        parts.append("Weather: no home city set (app.city in config.yaml).")

    try:
        import psutil

        b = psutil.sensors_battery()
        if b is not None:
            parts.append(f"Battery {b.percent:.0f}% ({'charging' if b.power_plugged else 'on battery'}).")
    except Exception:
        pass

    try:
        due = reminders.due_today()
        pending = [r for r in due if r["when_dt"] >= now]
        if pending:
            parts.append("Reminders today: " + "; ".join(
                f"{r['message']} at {r['when_dt'].strftime('%I:%M %p').lstrip('0')}" for r in pending))
        else:
            parts.append("No more reminders today.")
    except Exception:
        pass

    try:
        items = todo.open_items()
        if items:
            shown = items[:5]
            more = f" (+{len(items) - 5} more)" if len(items) > 5 else ""
            parts.append("Open to-dos: " + "; ".join(t["text"] for t in shown) + more)
        else:
            parts.append("To-do list is clear.")
    except Exception:
        pass

    import os

    if os.environ.get(settings.get("email.password_env", "EMAIL_PASSWORD"), ""):
        try:
            from .email_read import check_email

            unread = check_email.call({"count": 3, "unread_only": True})
            parts.append(unread if len(unread) < 400 else unread[:400] + "…")
        except Exception as e:
            parts.append(f"Email check failed ({e}).")

    if include_news:
        try:
            heads = _news("", 3)
            if heads:
                parts.append("Headlines: " + " | ".join(heads))
        except Exception:
            pass

    return "\n".join(parts)
