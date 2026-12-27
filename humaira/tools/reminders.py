"""Reminders, timers and alarms — spoken aloud, shown on screen, and PERSISTENT.

Reminders are saved to humaira_reminders.json, so they survive restarts and
crashes. A scheduler thread checks every second; when one is due Humaira
chimes, SAYS the reminder out loud, and pops a small window. Reminders that
came due while she was off are announced the next time she starts (if they're
less than a few hours old).

Times: relative ("in 20 minutes") or absolute ("at 5pm", "tomorrow 9:00",
"2026-10-01 14:30"). Optional repeat: daily / weekdays / weekly.
"""

from __future__ import annotations

import ctypes
import datetime as dt
import json
import re
import threading
from typing import Callable, Optional

from ..config import PROJECT_ROOT
from .registry import humaira_tool

REMINDERS_FILE = PROJECT_ROOT / "humaira_reminders.json"
MISSED_GRACE = dt.timedelta(hours=6)  # announce missed reminders up to this old

_lock = threading.RLock()
_speak: Optional[Callable[[str], None]] = None
_run_task: Optional[Callable[[str], None]] = None   # carries out a scheduled task (the assistant)
_started = False


# ------------------------------------------------------------------ storage --

def _load() -> list[dict]:
    if REMINDERS_FILE.exists():
        try:
            data = json.loads(REMINDERS_FILE.read_text(encoding="utf-8"))
            return data if isinstance(data, list) else []
        except (json.JSONDecodeError, OSError):
            pass
    return []


def _save(items: list[dict]) -> None:
    REMINDERS_FILE.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")


def _next_id(items: list[dict]) -> int:
    return (max((r.get("id", 0) for r in items), default=0) + 1)


# ------------------------------------------------------------- time parsing --

_TIME_RE = re.compile(
    r"^(?P<h>\d{1,2})(?::(?P<m>\d{2}))?\s*(?P<ampm>am|pm|a\.m\.|p\.m\.)?$", re.IGNORECASE
)


def _parse_clock(text: str) -> tuple[int, int] | None:
    m = _TIME_RE.match(text.strip())
    if not m:
        return None
    h = int(m.group("h"))
    mi = int(m.group("m") or 0)
    ampm = (m.group("ampm") or "").lower().replace(".", "")
    if ampm == "pm" and h < 12:
        h += 12
    if ampm == "am" and h == 12:
        h = 0
    if not (0 <= h <= 23 and 0 <= mi <= 59):
        return None
    return h, mi


def parse_when(at: str = "", minutes: float = 0, now: dt.datetime | None = None) -> dt.datetime:
    """Turn a spoken time into a datetime. Raises ValueError if unparseable."""
    now = now or dt.datetime.now()
    at = (at or "").strip().lower()
    if not at:
        if float(minutes) <= 0:
            raise ValueError("give either minutes or an 'at' time")
        return now + dt.timedelta(minutes=float(minutes))

    # "in 20 minutes" / "in 2 hours" / "in 1 hour 30 minutes"
    m = re.match(r"^in\s+(.+)$", at)
    if m:
        total = 0.0
        for num, unit in re.findall(r"(\d+(?:\.\d+)?)\s*(h|hr|hour|hours|m|min|mins|minute|minutes|s|sec|secs|second|seconds)", m.group(1)):
            n = float(num)
            total += n * 60 if unit.startswith("h") else n if unit.startswith("m") else n / 60
        if total <= 0:
            raise ValueError(f"couldn't understand '{at}'")
        return now + dt.timedelta(minutes=total)

    # Full date + time: 2026-10-01 14:30
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %I:%M %p", "%Y-%m-%d %I%p", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(at, fmt)
        except ValueError:
            pass

    # Day word + time: "tomorrow 9:00", "today 5pm", "monday 10am"
    day_offset = 0
    rest = at
    days = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]
    words = at.split(None, 1)
    if words and words[0] in ("today", "tonight"):
        rest = words[1] if len(words) > 1 else ("21:00" if words[0] == "tonight" else "")
    elif words and words[0] == "tomorrow":
        day_offset, rest = 1, (words[1] if len(words) > 1 else "09:00")
    elif words and words[0] in days:
        day_offset = (days.index(words[0]) - now.weekday()) % 7 or 7
        rest = words[1] if len(words) > 1 else "09:00"
    rest = re.sub(r"^(at|@)\s*", "", rest.strip())
    rest = rest.replace("noon", "12:00").replace("midnight", "00:00")

    clock = _parse_clock(rest)
    if clock is None:
        raise ValueError(f"couldn't understand the time '{at}'")
    when = (now + dt.timedelta(days=day_offset)).replace(
        hour=clock[0], minute=clock[1], second=0, microsecond=0
    )
    bare_hour = not re.search(r"am|pm|a\.m|p\.m|:", rest) and 1 <= clock[0] <= 11
    if bare_hour and day_offset == 0:
        # No am/pm given: "at 3" almost never means 3 AM. Hours 1-6 lean PM;
        # 7-11 lean AM; whichever comes next after now wins, else tomorrow.
        prefer_pm = clock[0] <= 6
        options = [when, when + dt.timedelta(hours=12)]
        future = [o for o in options if o > now]
        if future:
            if len(future) == 2:
                when = future[1] if prefer_pm else future[0]
            else:
                when = future[0]
        else:
            when = (when + dt.timedelta(hours=12 if prefer_pm else 0)) + dt.timedelta(days=1)
    elif day_offset == 0 and when <= now:
        when += dt.timedelta(days=1)
    return when


def _advance(when: dt.datetime, repeat: str) -> dt.datetime | None:
    if repeat == "daily":
        return when + dt.timedelta(days=1)
    if repeat == "weekly":
        return when + dt.timedelta(days=7)
    if repeat == "weekdays":
        nxt = when + dt.timedelta(days=1)
        while nxt.weekday() >= 5:
            nxt += dt.timedelta(days=1)
        return nxt
    return None


def _fmt(when: dt.datetime, now: dt.datetime | None = None) -> str:
    now = now or dt.datetime.now()
    t = when.strftime("%I:%M %p").lstrip("0")
    if when.date() == now.date():
        return f"today at {t}"
    if when.date() == (now + dt.timedelta(days=1)).date():
        return f"tomorrow at {t}"
    return when.strftime("%A %d %B") + f" at {t}"


# ------------------------------------------------------------------- firing --

def set_speaker(fn: Optional[Callable[[str], None]]) -> None:
    """main.py injects the assistant's voice so reminders are spoken aloud."""
    global _speak
    _speak = fn


def set_task_runner(fn: Optional[Callable[[str], None]]) -> None:
    """main.py injects how a scheduled task is carried out (a normal turn)."""
    global _run_task
    _run_task = fn


def _popup(message: str) -> None:
    def _show():
        try:
            # MB_ICONINFORMATION | MB_SETFOREGROUND | MB_TOPMOST
            ctypes.windll.user32.MessageBoxW(0, message, "Humaira Reminder", 0x40 | 0x10000 | 0x40000)
        except Exception:
            pass

    threading.Thread(target=_show, daemon=True).start()


def _fire(rem: dict, missed: bool = False) -> None:
    from .. import sounds, ui_state

    message = rem.get("message", "")
    if rem.get("kind") == "task":
        # Not something to tell him — something she does. A task that came due
        # while she was off is skipped: it would no longer be the right moment.
        print(f"\n[task] {'skipped (I was off): ' if missed else ''}{message}\n")
        if not missed and _run_task is not None:
            threading.Thread(target=_run_task, args=(message,), daemon=True, name="scheduled-task").start()
        return
    print(f"\n[reminder] {'MISSED: ' if missed else ''}{message}\n")
    ui_state.set_caption(f"Reminder: {message}")
    try:
        sounds.play_reminder_chime()
    except Exception:
        pass
    _popup(("Missed while I was off: " if missed else "") + message)
    if _speak is not None:
        try:
            prefix = "While I was off, you had a reminder: " if missed else "Reminder: "
            _speak(prefix + message)
        except Exception:
            pass


def _check_due(now: dt.datetime) -> None:
    with _lock:
        items = _load()
        changed = False
        keep = []
        for r in items:
            try:
                when = dt.datetime.fromisoformat(r["when"])
            except (KeyError, ValueError):
                changed = True
                continue
            if when <= now:
                _fire(r, missed=(now - when) > dt.timedelta(minutes=2))
                nxt = _advance(when, r.get("repeat", ""))
                if nxt is not None:
                    while nxt <= now:
                        nxt = _advance(nxt, r["repeat"])
                    r["when"] = nxt.isoformat(timespec="minutes")
                    keep.append(r)
                changed = True
            else:
                keep.append(r)
        if changed:
            _save(keep)


def _drop_stale(now: dt.datetime) -> int:
    """At startup: reminders overdue by more than the grace period are dropped
    silently (announcing a reminder from days ago is just noise)."""
    with _lock:
        items = _load()
        keep, dropped = [], 0
        for r in items:
            try:
                when = dt.datetime.fromisoformat(r["when"])
            except (KeyError, ValueError):
                continue
            if when < now - MISSED_GRACE and not r.get("repeat"):
                dropped += 1
                continue
            if r.get("repeat") and when < now - MISSED_GRACE:
                while when < now:
                    when = _advance(when, r["repeat"])
                r["when"] = when.isoformat(timespec="minutes")
            keep.append(r)
        if dropped or len(keep) != len(items):
            _save(keep)
        return dropped


def start_scheduler() -> None:
    """Start the background checker (idempotent)."""
    global _started
    if _started:
        return
    _started = True
    _drop_stale(dt.datetime.now())

    def _loop():
        import time

        while True:
            try:
                _check_due(dt.datetime.now())
            except Exception as e:
                from .. import resilience

                resilience.log_error("reminders.scheduler", e)
            time.sleep(1.0)

    threading.Thread(target=_loop, daemon=True, name="reminders").start()


def due_today() -> list[dict]:
    now = dt.datetime.now()
    out = []
    for r in _load():
        try:
            when = dt.datetime.fromisoformat(r["when"])
        except (KeyError, ValueError):
            continue
        if when.date() == now.date():
            out.append({**r, "when_dt": when})
    return sorted(out, key=lambda r: r["when_dt"])


# -------------------------------------------------------------------- tools --

@humaira_tool()
def set_reminder(message: str, minutes: float = 0, at: str = "", repeat: str = "") -> str:
    """Set a reminder, timer or alarm. Humaira chimes, SAYS it aloud and pops
    it on screen when due. Reminders persist across restarts.

    Args:
        message: What to remind the user about, e.g. "call mom".
        minutes: Minutes from now (e.g. 20, or 0.5 for 30 seconds). Use this
            for timers. Leave 0 when giving 'at'.
        at: An absolute time instead of minutes: "17:00", "5pm", "5:30 pm",
            "tomorrow 9am", "monday 10:00", "2026-10-01 14:30", "in 2 hours".
        repeat: "" (once), "daily", "weekdays" or "weekly".
    """
    try:
        minutes = float(minutes or 0)
    except (TypeError, ValueError):
        minutes = 0.0
    repeat = (repeat or "").strip().lower()
    if repeat not in ("", "daily", "weekdays", "weekly"):
        return "Repeat must be daily, weekdays, weekly, or empty."
    try:
        when = parse_when(at, minutes)
    except ValueError as e:
        return f"I couldn't work out when: {e}. Try '5pm', 'tomorrow 9am' or a number of minutes."

    with _lock:
        items = _load()
        rid = _next_id(items)
        items.append({
            "id": rid,
            "message": message.strip(),
            "when": when.isoformat(timespec="minutes"),
            "repeat": repeat,
            "created": dt.datetime.now().isoformat(timespec="minutes"),
        })
        _save(items)

    delta = when - dt.datetime.now()
    if not at and minutes > 0:
        secs = int(delta.total_seconds())
        how = f"{secs // 60} minute(s)" if secs >= 60 else f"{secs} seconds"
        return f"Okay, I'll remind you to '{message}' in {how} (reminder #{rid})."
    rep = f", repeating {repeat}" if repeat else ""
    return f"Okay, I'll remind you to '{message}' {_fmt(when)}{rep} (reminder #{rid})."


@humaira_tool()
def schedule_task(instruction: str, at: str = "", minutes: float = 0, repeat: str = "") -> str:
    """Schedule something for YOU to do by yourself later, or regularly — not a
    reminder for him. At that time you carry out the instruction with your
    tools and tell him the result. Use it for "every morning at 8 give me the
    news and weather", "check my internet speed every day at 6pm", "at 11pm
    close Chrome and lower the volume".

    Args:
        instruction: What to do, written as an instruction to yourself.
        at: When: "8am", "tomorrow 9am", "23:00", "in 2 hours".
        minutes: Or a number of minutes from now.
        repeat: "" (once), "daily", "weekdays" or "weekly".
    """
    try:
        minutes = float(minutes or 0)
    except (TypeError, ValueError):
        minutes = 0.0
    repeat = (repeat or "").strip().lower()
    if repeat not in ("", "daily", "weekdays", "weekly"):
        return "Repeat must be daily, weekdays, weekly, or empty."
    try:
        when = parse_when(at, minutes)
    except ValueError as e:
        return f"I couldn't work out when: {e}. Try '8am', 'tomorrow 9am' or a number of minutes."
    with _lock:
        items = _load()
        rid = _next_id(items)
        items.append({"id": rid, "kind": "task", "message": instruction.strip(),
                      "when": when.isoformat(timespec="minutes"), "repeat": repeat,
                      "created": dt.datetime.now().isoformat(timespec="minutes")})
        _save(items)
    rep = f", {repeat}" if repeat else ""
    return f"Scheduled: I will do that {_fmt(when)}{rep} (#{rid}). Cancel it with cancel_reminder."


@humaira_tool()
def list_reminders() -> str:
    """List all pending reminders, timers, alarms and scheduled tasks with their times."""
    items = _load()
    if not items:
        return "You have no reminders set."
    now = dt.datetime.now()
    lines = []
    for r in sorted(items, key=lambda r: r.get("when", "")):
        try:
            when = dt.datetime.fromisoformat(r["when"])
            lines.append(f"#{r['id']}: {'[I do this myself] ' if r.get('kind') == 'task' else ''}"
                         f"{r['message']} — {_fmt(when, now)}"
                         + (f" ({r['repeat']})" if r.get("repeat") else ""))
        except (KeyError, ValueError):
            continue
    return "Your reminders:\n" + "\n".join(lines)


@humaira_tool()
def cancel_reminder(which: str) -> str:
    """Cancel a reminder by its number or by words from its message.

    Args:
        which: The reminder number (e.g. "3") or part of its text (e.g. "call
            mom"), or "all" to cancel every reminder.
    """
    which = (which or "").strip().lower()
    with _lock:
        items = _load()
        if not items:
            return "There are no reminders to cancel."
        if which == "all":
            _save([])
            return f"Cancelled all {len(items)} reminder(s)."
        if which.lstrip("#").isdigit():
            rid = int(which.lstrip("#"))
            hit = [r for r in items if r.get("id") == rid]
        else:
            hit = [r for r in items if which in r.get("message", "").lower()]
        if not hit:
            return f"I couldn't find a reminder matching '{which}'."
        if len(hit) > 1:
            return ("Several reminders match: " +
                    "; ".join(f"#{r['id']} {r['message']}" for r in hit) +
                    ". Which number should I cancel?")
        _save([r for r in items if r is not hit[0]])
    return f"Cancelled reminder #{hit[0]['id']}: {hit[0]['message']}."
