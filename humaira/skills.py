"""Skills — packaged know-how Humaira loads when a task calls for it.

A skill is a folder under skills/ holding a SKILL.md: a short header (name and
a one-line description) followed by step-by-step instructions written for her.
Only the names and descriptions are in her head all the time; the instructions
are read at the moment they are needed (the `use_skill` tool), so she can own
many skills without every request growing. She can also write new ones herself
(`save_skill`) when the user teaches her how something should be done.

    skills/research-a-topic/SKILL.md
    ---
    name: research-a-topic
    description: Look something up properly and give a short spoken summary.
    ---
    1. ...
"""

from __future__ import annotations

import re

from .config import PROJECT_ROOT

SKILLS_DIR = PROJECT_ROOT / "skills"
_HEADER = re.compile(r"\A---\s*\n(.*?)\n---\s*\n?(.*)\Z", re.DOTALL)
_NAME = re.compile(r"[^a-z0-9]+")


def slug(name: str) -> str:
    return _NAME.sub("-", (name or "").lower()).strip("-")[:48]


def _parse(text: str) -> tuple[dict, str]:
    m = _HEADER.match(text)
    if not m:
        return {}, text.strip()
    meta = {}
    for line in m.group(1).splitlines():
        key, sep, value = line.partition(":")
        if sep:
            meta[key.strip().lower()] = value.strip()
    return meta, m.group(2).strip()


def list_skills() -> list[dict]:
    """[{name, description}] for every skill on disk, sorted by name."""
    found = []
    if SKILLS_DIR.is_dir():
        for path in sorted(SKILLS_DIR.glob("*/SKILL.md")):
            try:
                meta, _ = _parse(path.read_text(encoding="utf-8"))
            except OSError:
                continue
            found.append({"name": meta.get("name") or path.parent.name,
                          "description": meta.get("description", "")})
    return found


def read_skill(name: str) -> str | None:
    """The instructions of a skill, or None if there is no such skill."""
    wanted = slug(name)
    for path in SKILLS_DIR.glob("*/SKILL.md") if SKILLS_DIR.is_dir() else []:
        meta, body = _parse(path.read_text(encoding="utf-8"))
        if wanted in (slug(meta.get("name", "")), slug(path.parent.name)):
            return body
    return None


def write_skill(name: str, description: str, instructions: str) -> str:
    """Create or replace a skill; returns its name."""
    name = slug(name)
    if not name:
        raise ValueError("a skill needs a name")
    folder = SKILLS_DIR / name
    folder.mkdir(parents=True, exist_ok=True)
    description = " ".join((description or "").split())
    (folder / "SKILL.md").write_text(
        f"---\nname: {name}\ndescription: {description}\n---\n\n{instructions.strip()}\n", encoding="utf-8")
    return name


def prompt_section() -> str:
    """The part of the system prompt that tells her which skills she has."""
    skills = list_skills()
    if not skills:
        return ""
    lines = "\n".join(f"- {s['name']}: {s['description']}" for s in skills)
    return ("\n\nSkills you have (know-how you wrote down or were given). When a request matches one, "
            "call `use_skill` with its name FIRST and follow what it says:\n" + lines)
