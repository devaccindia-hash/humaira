"""Conversation journal — so a restart doesn't wipe her short-term memory.

Every exchange is appended to humaira_journal.jsonl. At startup the last few
exchanges from the past day are loaded back into her context, so she can pick
up where you left off ("earlier you said you were tired — feeling better?").
Long-term facts live in memory.py; this is the recent-conversation layer.
"""

from __future__ import annotations

import datetime as dt
import json
import threading

from .config import PROJECT_ROOT

JOURNAL_FILE = PROJECT_ROOT / "humaira_journal.jsonl"
_lock = threading.Lock()
MAX_LINES = 4000  # keep the file small; older lines are dropped on rotation


def append(role: str, text: str) -> None:
    text = (text or "").strip()
    if not text or role not in ("user", "assistant"):
        return
    line = json.dumps({"t": dt.datetime.now().isoformat(timespec="seconds"), "role": role, "text": text[:2000]},
                      ensure_ascii=False)
    with _lock:
        try:
            with open(JOURNAL_FILE, "a", encoding="utf-8") as f:
                f.write(line + "\n")
        except OSError:
            return
    _maybe_rotate()


def _maybe_rotate() -> None:
    try:
        with _lock:
            lines = JOURNAL_FILE.read_text(encoding="utf-8").splitlines()
            if len(lines) > MAX_LINES:
                JOURNAL_FILE.write_text("\n".join(lines[-MAX_LINES // 2:]) + "\n", encoding="utf-8")
    except OSError:
        pass


def recent(hours: float = 24.0, max_turns: int = 6) -> list[dict]:
    """Last `max_turns` user/assistant exchanges within `hours`, oldest first,
    as chat messages ready to seed the conversation history."""
    if not JOURNAL_FILE.exists():
        return []
    cutoff = dt.datetime.now() - dt.timedelta(hours=hours)
    entries = []
    try:
        for line in JOURNAL_FILE.read_text(encoding="utf-8").splitlines()[-400:]:
            try:
                e = json.loads(line)
                if dt.datetime.fromisoformat(e["t"]) >= cutoff:
                    entries.append(e)
            except (ValueError, KeyError):
                continue
    except OSError:
        return []
    msgs = [{"role": e["role"], "content": e["text"]} for e in entries]
    # Trim to whole exchanges, most recent max_turns*2 messages, starting at a user turn.
    msgs = msgs[-(max_turns * 2):]
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    while msgs and msgs[-1]["role"] != "assistant":
        msgs.pop()
    return msgs


def last_time() -> dt.datetime | None:
    if not JOURNAL_FILE.exists():
        return None
    try:
        lines = JOURNAL_FILE.read_text(encoding="utf-8").splitlines()
        for line in reversed(lines[-50:]):
            e = json.loads(line)
            if e.get("role") == "user":
                return dt.datetime.fromisoformat(e["t"])
    except (OSError, ValueError, KeyError):
        pass
    return None
