"""What moment it is — so she speaks for the hour and the day.

A person at home knows whether it is morning or the middle of the night,
that it is Friday, that Eid is tomorrow or that today is Republic Day, and
talks accordingly. This builds that awareness into one short paragraph that
is put in front of her on every turn.
"""

from __future__ import annotations

import datetime as dt

# (start hour, name, how it should colour what she says)
_PARTS = (
    (0, "the middle of the night", "He should be asleep. Be soft and low; wonder gently why he is still up. "
        "Never say good morning or talk about the day ahead as if it had begun."),
    (4, "early morning", "The day is just starting. A fresh, gentle good-morning tone."),
    (8, "morning", "Morning. Bright; ask about the day ahead."),
    (12, "afternoon", "Afternoon. Has he eaten? Mid-day energy; no good-morning."),
    (17, "evening", "Evening. The day is winding down; ask how it went."),
    (21, "night", "Night. Unhurried and close; think of rest and sleep, not of starting things."),
)

# Dates that are the same every year: (month, day) -> name.
_FIXED = {
    (1, 1): "New Year's Day", (1, 26): "Republic Day", (2, 14): "Valentine's Day",
    (8, 15): "Independence Day", (10, 2): "Gandhi Jayanti", (12, 25): "Christmas",
    (12, 31): "New Year's Eve",
}

# Islamic calendar: (month number, day) -> name.
_HIJRI = {
    (1, 1): "the Islamic New Year", (1, 10): "Ashura", (3, 12): "Eid Milad-un-Nabi",
    (7, 27): "Shab-e-Meraj", (8, 15): "Shab-e-Barat", (9, 27): "the 27th of Ramadan (Laylat al-Qadr is sought tonight)",
    (10, 1): "Eid ul-Fitr", (12, 9): "the Day of Arafah", (12, 10): "Eid al-Adha",
    (12, 11): "the second day of Eid al-Adha", (12, 12): "the third day of Eid al-Adha",
}


def part_of_day(now: dt.datetime) -> tuple[str, str]:
    name, mood = _PARTS[0][1], _PARTS[0][2]
    for start, n, m in _PARTS:
        if now.hour >= start:
            name, mood = n, m
    return name, mood


def occasions(day: dt.date, hijri: tuple[int, int] | None = None, extra=None) -> list[str]:
    """Names of what is special about `day`. `hijri` is (month, day) in the
    Islamic calendar; `extra` is the user's own list from config.yaml
    (occasions: [{date: "11-08" or "2026-11-08", name: "Diwali"}])."""
    found = []
    if (day.month, day.day) in _FIXED:
        found.append(_FIXED[(day.month, day.day)])
    if hijri:
        if hijri in _HIJRI:
            found.append(_HIJRI[hijri])
        elif hijri[0] == 9:
            found.append(f"Ramadan, the {hijri[1]}th roza")
    for item in extra or []:
        try:
            date, name = str(item["date"]), str(item["name"])
        except (KeyError, TypeError):
            continue
        if date in (f"{day:%m-%d}", f"{day:%Y-%m-%d}"):
            found.append(name)
    if day.weekday() == 4:
        found.append("Friday (Jumu'ah)")
    return found


def context(now: dt.datetime, settings=None, greeting: bool = True) -> str:
    """The paragraph about this moment for her system prompt. With `greeting`
    it also says how the hour should colour her words; in the middle of a
    conversation it only states the facts — told every turn that "he should
    be asleep", a small model says so in every single reply."""
    name, mood = part_of_day(now)
    if greeting:
        lines = [f"RIGHT NOW it is {name} ({now:%I:%M %p}, {now:%A}). {mood}"]
    else:
        lines = [f"RIGHT NOW it is {name} ({now:%I:%M %p}, {now:%A}). You have already greeted him and remarked on "
                 "the hour; do not bring up the time, his sleep or how late it is again unless he does."]
    extra = (settings.get("occasions") if settings else None) or []
    hijri_today = hijri_tomorrow = None
    if settings is None or settings.get("faith.enabled", True):
        try:
            from .tools import islamic

            info = islamic.day_info(now.date())
            hijri_today = (info["hijri_month_no"], info["hijri_day"])
            # The Islamic day begins at sunset, so "tomorrow" is simply the next day number.
            hijri_tomorrow = (hijri_today[0], hijri_today[1] + 1)
            lines.append(f"Islamic date: {info['hijri']}.")
        except Exception:
            pass
    today = occasions(now.date(), hijri_today, extra)
    tomorrow = [o for o in occasions(now.date() + dt.timedelta(days=1), hijri_tomorrow, extra) if "Friday" not in o]
    if today and greeting:
        lines.append("Today is " + " and ".join(today) + ": let it into how you greet him and what you say "
                     "(a wish, a dua, a plan for the day), once, naturally.")
    elif today:
        lines.append("Today is " + " and ".join(today) + " (you have already wished him).")
    if tomorrow:
        lines.append("Tomorrow is " + " and ".join(tomorrow) + ".")
    return " ".join(lines)
