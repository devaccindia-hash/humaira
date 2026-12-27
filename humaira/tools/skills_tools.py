"""Tools for Humaira's skills: load one, list them, and learn a new one."""

from __future__ import annotations

from .. import skills
from .registry import humaira_tool


@humaira_tool()
def use_skill(name: str) -> str:
    """Load one of your skills: returns its step-by-step instructions, which you
    then follow with your other tools. Call this before doing a task that one
    of your listed skills covers.

    Args:
        name: The skill's name, exactly as listed.
    """
    body = skills.read_skill(name)
    if body is None:
        have = ", ".join(s["name"] for s in skills.list_skills()) or "none yet"
        return f"There is no skill called '{name}'. Skills you have: {have}."
    return f"Skill '{skills.slug(name)}' — follow these steps:\n\n{body}"


@humaira_tool()
def list_skills() -> str:
    """List the skills you have, with what each one is for."""
    found = skills.list_skills()
    if not found:
        return "You have no skills yet."
    return "\n".join(f"{s['name']}: {s['description']}" for s in found)


@humaira_tool()
def save_skill(name: str, description: str, instructions: str) -> str:
    """Learn a new skill, or improve one you have: write down HOW to do a kind
    of task so you can do it the same way next time. Use it when the user
    teaches you a procedure ("when I say X, do A then B"), or after you worked
    out a multi-step job that is likely to come up again.

    Args:
        name: Short name, e.g. "morning-routine".
        description: One line saying when to use it.
        instructions: Numbered steps written for yourself, naming the tools to
            use and what to say at the end.
    """
    try:
        saved = skills.write_skill(name, description, instructions)
    except ValueError as e:
        return f"I couldn't save that skill: {e}"
    return f"Learned. The skill '{saved}' is saved and I will use it from now on."
