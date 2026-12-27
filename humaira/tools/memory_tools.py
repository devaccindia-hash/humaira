"""Tools that let Humaira build and use long-term memory of the user."""

from __future__ import annotations

from .. import memory
from .registry import humaira_tool


@humaira_tool()
def remember(fact: str) -> str:
    """Save an important, lasting fact about the user to long-term memory so
    you recall it in future conversations. Use this whenever the user shares
    something about themselves — their name, preferences, goals, work, people
    they mention, routines, or anything they'd expect you to remember.

    Args:
        fact: A concise fact to remember, e.g. "His brother's name is Imran" or
            "The user prefers short answers and is learning Python."
    """
    if memory.add_fact(fact):
        return f"Saved to memory: {fact}"
    return "I already had that in memory."


@humaira_tool()
def recall_memories() -> str:
    """List everything you currently remember about the user."""
    facts = memory.get_facts()
    if not facts:
        return "I don't have any long-term memories saved about the user yet."
    return "Here is what I remember about the user:\n" + "\n".join(f"- {f}" for f in facts)


@humaira_tool()
def forget(topic: str) -> str:
    """Remove remembered facts that mention a given topic.

    Args:
        topic: A word or phrase; any memory containing it is deleted.
    """
    n = memory.forget(topic)
    return f"Removed {n} memory(ies) mentioning '{topic}'." if n else f"Nothing about '{topic}' to forget."
