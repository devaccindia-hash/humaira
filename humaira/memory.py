"""Long-term memory — lets Humaira remember the user across sessions.

Stored as a small JSON file in the project folder. Facts are loaded into her
system prompt at the start of every session, so she begins each conversation
already knowing you.
"""

from __future__ import annotations

import datetime
import json

from .config import PROJECT_ROOT

MEMORY_FILE = PROJECT_ROOT / "humaira_memory.json"


def load() -> dict:
    if MEMORY_FILE.exists():
        try:
            return json.loads(MEMORY_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            pass
    return {"facts": []}


def _save(data: dict) -> None:
    MEMORY_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def add_fact(fact: str) -> bool:
    fact = fact.strip()
    if not fact:
        return False
    data = load()
    existing = [f["text"] for f in data["facts"]]
    if fact in existing:
        return False
    data["facts"].append(
        {"text": fact, "added": datetime.datetime.now().isoformat(timespec="seconds")}
    )
    _save(data)
    return True


def get_facts() -> list[str]:
    return [f["text"] for f in load().get("facts", [])]


def forget(substring: str) -> int:
    data = load()
    sub = substring.strip().lower()
    if not sub:
        return 0
    before = len(data["facts"])
    data["facts"] = [f for f in data["facts"] if sub not in f["text"].lower()]
    _save(data)
    return before - len(data["facts"])
