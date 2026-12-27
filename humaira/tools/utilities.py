"""Everyday utilities: clipboard access and quick notes."""

from __future__ import annotations

import datetime
import json
import subprocess

from ..config import PROJECT_ROOT
from .registry import humaira_tool

NOTES_FILE = PROJECT_ROOT / "humaira_notes.json"


@humaira_tool()
def get_clipboard() -> str:
    """Read the current text on the Windows clipboard."""
    result = subprocess.run(
        ["powershell", "-NoProfile", "-Command", "Get-Clipboard"],
        capture_output=True,
        text=True,
        timeout=10,
    )
    text = (result.stdout or "").strip()
    return f"The clipboard says: {text}" if text else "The clipboard is empty."


@humaira_tool()
def set_clipboard(text: str) -> str:
    """Copy text to the Windows clipboard.

    Args:
        text: The text to copy.
    """
    subprocess.run("clip", input=text, text=True, shell=True, timeout=10)
    return "Copied to the clipboard."


def _load_notes() -> list:
    if NOTES_FILE.exists():
        try:
            return json.loads(NOTES_FILE.read_text(encoding="utf-8"))
        except (json.JSONDecodeError, OSError):
            return []
    return []


@humaira_tool()
def save_note(text: str) -> str:
    """Save a quick note for later.

    Args:
        text: The note to remember.
    """
    notes = _load_notes()
    notes.append({"text": text, "time": datetime.datetime.now().isoformat(timespec="minutes")})
    NOTES_FILE.write_text(json.dumps(notes, ensure_ascii=False, indent=2), encoding="utf-8")
    return f"Noted: {text}"


@humaira_tool()
def read_notes() -> str:
    """Read back the saved notes."""
    notes = _load_notes()
    if not notes:
        return "You don't have any notes saved yet."
    return "Your notes:\n" + "\n".join(f"- {n['text']}" for n in notes[-15:])


@humaira_tool(is_risky=True)
def clear_notes() -> str:
    """Delete all saved notes. Requires confirmation."""
    from .confirmation import confirm_action

    if not confirm_action("delete all your saved notes"):
        return "Cancelled — your notes are kept."
    try:
        NOTES_FILE.unlink()
    except OSError:
        pass
    return "All notes cleared."
