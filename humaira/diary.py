"""Her diary — the memory between "facts about him" and "the last few lines".

memory.py holds lasting facts (his name, his people). journal.py holds the
raw recent conversation. The diary is what a person actually carries: a few
lines after each talk about what he told her, how he seemed, and what to ask
about next time. She writes it herself (a short brain call every few
exchanges) and the entries that matter to the current moment are put back in
front of her on every turn: the most recent ones, plus older ones that share
words with what he just said, weighted by how much they mattered.

Stored in humaira_diary.jsonl: {"t": iso time, "text": str, "weight": 1..3}.
"""

from __future__ import annotations

import datetime as dt
import json
import re
import threading

from .config import PROJECT_ROOT

DIARY_FILE = PROJECT_ROOT / "humaira_diary.jsonl"
_lock = threading.Lock()
_WORD = re.compile(r"[a-zA-Z\u0900-\u097F]{3,}")
# Words too common to say anything about what a line is about.
_COMMON = set("""the and you for that this with have was are but not his her him she they what when how why
    from your about been will would could there their them then than just like really very today
    hai hain tha thi kya nahi aur mein main tum aap mera meri mere usne unka kuch bhi toh bahut
    है हैं था थी थे क्या नहीं और में मैं तुम आप मेरा मेरी मेरे कुछ भी तो बहुत यह वह को से पर का की के""".split())


def _words(text: str) -> set[str]:
    return {w.lower() for w in _WORD.findall(text or "")} - _COMMON


def add(text: str, weight: int = 1, when: dt.datetime | None = None) -> None:
    text = " ".join((text or "").split())[:400]
    if not text:
        return
    entry = {"t": (when or dt.datetime.now()).isoformat(timespec="seconds"), "text": text,
             "weight": max(1, min(3, int(weight or 1)))}
    with _lock:
        with open(DIARY_FILE, "a", encoding="utf-8") as f:
            f.write(json.dumps(entry, ensure_ascii=False) + "\n")


def entries() -> list[dict]:
    if not DIARY_FILE.exists():
        return []
    out = []
    with _lock:
        lines = DIARY_FILE.read_text(encoding="utf-8").splitlines()
    for line in lines[-2000:]:
        try:
            e = json.loads(line)
            e["when"] = dt.datetime.fromisoformat(e["t"])
            out.append(e)
        except (ValueError, KeyError):
            continue
    return out


def _ago(when: dt.datetime, now: dt.datetime) -> str:
    days = (now.date() - when.date()).days
    if days <= 0:
        return "earlier today"
    if days == 1:
        return "yesterday"
    if days < 14:
        return f"{days} days ago"
    if days < 60:
        return f"{days // 7} weeks ago"
    return when.strftime("%B %Y")


def recall(about: str, recent: int = 3, related: int = 3, now: dt.datetime | None = None) -> list[str]:
    """Diary lines worth having in mind right now: the latest few, plus older
    ones related to `about`, most relevant first. Each is "when: text"."""
    now = now or dt.datetime.now()
    all_entries = entries()
    if not all_entries:
        return []
    latest = all_entries[-recent:] if recent else []
    chosen = {id(e) for e in latest}
    query = _words(about)
    scored = []
    for e in all_entries:
        if id(e) in chosen:
            continue
        overlap = len(query & _words(e["text"]))
        if not overlap:
            continue
        age_days = max(0.0, (now - e["when"]).total_seconds() / 86400)
        scored.append((overlap * 2 + e.get("weight", 1) + 1.0 / (1.0 + age_days / 30), e))
    best = [e for _, e in sorted(scored, key=lambda p: p[0], reverse=True)[:related]]
    ordered = sorted(best + latest, key=lambda e: e["when"])
    return [f"{_ago(e['when'], now)}: {e['text']}" for e in ordered]


def prompt_section(about: str) -> str:
    lines = recall(about)
    if not lines:
        return ""
    return ("\n\nFrom your diary (your own memories of him — use them the way a partner would, "
            "never recite them):\n" + "\n".join(f"- {line}" for line in lines))


_WRITE = """(Private: write in your diary about the conversation above. Up to three short lines, in the first \
person, as yourself: what he told you that matters, how he seemed, and anything you want to ask him about \
next time. He is a man: write "he" or his name, never "she". Skip small talk and tasks. If nothing is worth keeping, reply with [].
Reply with ONLY a JSON list like [{"text": "...", "weight": 1}] where weight is 1 (ordinary), 2 (matters to \
him) or 3 (deeply personal or important).)"""


def write_after(provider, exchanges: list[dict], system_prompt: str) -> int:
    """Ask the brain to write diary lines about `exchanges`; returns how many
    were saved. Never raises."""
    try:
        reply = provider.run_turn(list(exchanges) + [{"role": "user", "content": _WRITE}], [], system_prompt)
        match = re.search(r"\[.*\]", reply or "", re.DOTALL)
        items = json.loads(match.group(0)) if match else []
        saved = 0
        for item in items[:3]:
            if isinstance(item, dict) and str(item.get("text", "")).strip():
                add(str(item["text"]), item.get("weight", 1))
                saved += 1
        return saved
    except Exception:
        return 0
