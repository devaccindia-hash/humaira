"""Tools for opening, listing, and deleting files and folders."""

from __future__ import annotations

import os
from pathlib import Path

from .confirmation import confirm_action
from .registry import humaira_tool

# Spoken shortcuts for common user folders.
KNOWN_FOLDERS = {
    "desktop": Path.home() / "Desktop",
    "documents": Path.home() / "Documents",
    "downloads": Path.home() / "Downloads",
    "pictures": Path.home() / "Pictures",
    "music": Path.home() / "Music",
    "videos": Path.home() / "Videos",
    "home": Path.home(),
}


def _resolve(path: str) -> Path:
    lowered = path.strip().lower()
    if lowered in KNOWN_FOLDERS:
        return KNOWN_FOLDERS[lowered]
    return Path(os.path.expandvars(os.path.expanduser(path.strip())))


@humaira_tool()
def open_path(path: str) -> str:
    """Open a file or folder with its default application (folders open in
    File Explorer).

    Args:
        path: Absolute path, or a common folder name like "downloads",
            "documents", "desktop".
    """
    target = _resolve(path)
    if not target.exists():
        return f"The path {target} does not exist."
    os.startfile(str(target))
    return f"Opened {target}."


@humaira_tool()
def list_files(folder: str, limit: int = 25) -> str:
    """List the contents of a folder.

    Args:
        folder: Absolute path, or a common folder name like "downloads".
        limit: Maximum number of entries to return.
    """
    target = _resolve(folder)
    if not target.is_dir():
        return f"{target} is not a folder."
    entries = sorted(target.iterdir(), key=lambda p: p.name.lower())
    lines = [f"{'[DIR] ' if e.is_dir() else ''}{e.name}" for e in entries[:limit]]
    more = f"\n...and {len(entries) - limit} more" if len(entries) > limit else ""
    return f"Contents of {target}:\n" + "\n".join(lines) + more


@humaira_tool(is_risky=True)
def delete_file(path: str) -> str:
    """Delete a single file. Destructive — requires user confirmation.
    Only files inside the user's home directory can be deleted.

    Args:
        path: Absolute path to the file to delete.
    """
    target = _resolve(path).resolve()

    # Hard boundary: never delete outside the user's own folders.
    if not target.is_relative_to(Path.home()):
        return f"Refused: {target} is outside your home directory, so I won't delete it."
    if not target.is_file():
        return f"{target} is not a file (folders are not deleted by this tool)."

    if not confirm_action(f"permanently delete the file {target}"):
        return "Cancelled — the user did not confirm the deletion."

    target.unlink()
    return f"Deleted {target}."


# Folders that are never worth searching (huge, or not the user's own files).
_SKIP_DIRS = {"node_modules", ".git", "__pycache__", "appdata", ".venv", "venv",
              "site-packages", ".cache", "$recycle.bin", "windows", "program files"}


@humaira_tool()
def find_file(name: str, folder: str = "", limit: int = 12) -> str:
    """Find files or folders by (part of) their name in the user's folders
    (Desktop, Documents, Downloads, Pictures, Videos, Music) — e.g. "resume",
    "invoice pdf", "*.xlsx". Returns matching paths, newest first.

    Args:
        name: Part of the file name, or a wildcard pattern like "*.pdf".
        folder: Optional folder to search instead (path or "downloads").
        limit: Maximum results.
    """
    import fnmatch
    import time

    pattern = name.strip().lower()
    if not pattern:
        return "Tell me part of the file name to look for."
    words = [w for w in pattern.replace("*", " ").split() if w] if "*" not in pattern else []
    roots = [_resolve(folder)] if folder else [
        KNOWN_FOLDERS[k] for k in ("desktop", "documents", "downloads", "pictures", "videos", "music")
    ]
    hits: list[Path] = []
    deadline = time.time() + 12.0
    for root in roots:
        if not root.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in _SKIP_DIRS and not d.startswith(".")]
            for entry in filenames + dirnames:
                low = entry.lower()
                ok = fnmatch.fnmatch(low, pattern) if "*" in pattern else all(w in low for w in words)
                if ok:
                    hits.append(Path(dirpath) / entry)
            if time.time() > deadline or len(hits) > 200:
                break
        if time.time() > deadline:
            break
    if not hits:
        return f"No files matching '{name}' in your folders."
    try:
        hits.sort(key=lambda p: p.stat().st_mtime, reverse=True)
    except OSError:
        pass
    limit = max(1, min(30, int(limit)))
    lines = [str(h) for h in hits[:limit]]
    more = f"\n...and {len(hits) - limit} more" if len(hits) > limit else ""
    return f"Found {len(hits)} match(es):\n" + "\n".join(lines) + more


_TEXT_EXT = {".txt", ".md", ".py", ".json", ".csv", ".log", ".yaml", ".yml", ".ini", ".cfg",
             ".xml", ".html", ".htm", ".js", ".ts", ".bat", ".ps1", ".sh", ".toml", ".env", ""}


def _resolve_write_target(path: str) -> Path:
    """A bare file name goes to the Desktop; folder shortcuts are honoured."""
    p = Path(os.path.expandvars(os.path.expanduser(path.strip())))
    if not p.is_absolute() and p.parent == Path("."):
        return KNOWN_FOLDERS["desktop"] / p.name
    if not p.is_absolute():
        parts = p.parts
        if parts and parts[0].lower() in KNOWN_FOLDERS:
            return KNOWN_FOLDERS[parts[0].lower()].joinpath(*parts[1:])
        return Path.home() / p
    return p


@humaira_tool()
def read_text_file(path: str, max_chars: int = 4000) -> str:
    """Read the contents of a text-like file (txt, md, py, json, csv, log,
    html, ...). For anything else, use open_path or look_at_screen.

    Args:
        path: Absolute path, or "desktop/notes.txt" style, or a bare name on the Desktop.
        max_chars: Cap on how much to return.
    """
    target = _resolve_write_target(path)
    if not target.is_file():
        found = find_file.call({"name": Path(path).name, "limit": 3})
        return f"{target} doesn't exist. {found}"
    if target.suffix.lower() not in _TEXT_EXT and target.stat().st_size > 2_000_000:
        return f"{target.name} doesn't look like a text file."
    try:
        text = target.read_text(encoding="utf-8", errors="replace")
    except Exception as e:
        return f"Couldn't read {target}: {e}"
    max_chars = max(200, min(20000, int(max_chars)))
    if len(text) > max_chars:
        text = text[:max_chars] + f"\n...[{len(text) - max_chars} more characters]"
    return f"Contents of {target}:\n{text}"


@humaira_tool(is_risky=True)
def write_text_file(path: str, content: str, append: bool = False) -> str:
    """Create or update a text file with the given content (notes, scripts,
    lists, drafts). Creating a NEW file needs no confirmation; overwriting an
    existing one asks first.

    Args:
        path: Where to write — absolute path, "documents/todo.txt", or a bare
            name (goes on the Desktop).
        content: The full text to write.
        append: If True, add to the end of the file instead of replacing it.
    """
    target = _resolve_write_target(path)
    if not target.resolve().is_relative_to(Path.home()):
        return f"Refused: {target} is outside your home folder."
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists() and not append:
            if not confirm_action(f"overwrite the existing file {target.name}"):
                return "Cancelled — the file was left unchanged."
        with open(target, "a" if append else "w", encoding="utf-8") as f:
            f.write(content if content.endswith("\n") else content + "\n")
    except Exception as e:
        return f"Couldn't write {target}: {e}"
    return f"{'Appended to' if append else 'Wrote'} {target} ({len(content)} characters)."
