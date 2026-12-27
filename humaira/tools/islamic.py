"""Namaz times and the Islamic date — and a gentle word when a prayer comes in.

Times come from the free Aladhan service for the city in app.city (if that is
empty, the city is guessed once from the internet connection). The method and
Asr school are set under `faith:` in config.yaml; the defaults suit South
Asia (University of Islamic Sciences, Karachi; Hanafi Asr).
"""

from __future__ import annotations

import datetime as dt
import threading
import time
from typing import Callable, Optional

from ..config import get_settings
from .registry import humaira_tool

PRAYERS = ("Fajr", "Dhuhr", "Asr", "Maghrib", "Isha")
_cache: dict = {}            # date -> {"timings": {...}, "hijri": str, "place": str}
_lock = threading.Lock()
_place: Optional[tuple[str, str]] = None


def _where() -> tuple[str, str]:
    """(city, country) to ask for."""
    global _place
    s = get_settings()
    city = (s.get("app.city") or "").strip()
    if city:
        return city, (s.get("faith.country") or "India")
    if _place is None:
        import httpx

        try:
            data = httpx.get("http://ip-api.com/json/?fields=city,country", timeout=6).json()
            _place = (data.get("city") or "Delhi", data.get("country") or "India")
        except Exception:
            _place = ("Delhi", "India")
    return _place


def day_info(day: Optional[dt.date] = None) -> dict:
    """Prayer times and Hijri date for `day` (today by default). Raises on failure."""
    import httpx

    day = day or dt.date.today()
    with _lock:
        if day in _cache:
            return _cache[day]
    s = get_settings()
    city, country = _where()
    resp = httpx.get(f"https://api.aladhan.com/v1/timingsByCity/{day:%d-%m-%Y}",
                     params={"city": city, "country": country, "method": int(s.get("faith.method", 1) or 1),
                             "school": int(s.get("faith.asr_school", 1) or 0)}, timeout=10)
    data = resp.json()["data"]
    hijri = data["date"]["hijri"]
    info = {"timings": {k: v[:5] for k, v in data["timings"].items()},
            "hijri": f"{int(hijri['day'])} {hijri['month']['en']} {hijri['year']} AH",
            "hijri_month": hijri["month"]["en"], "hijri_month_no": int(hijri["month"]["number"]),
            "hijri_day": int(hijri["day"]), "place": city}
    with _lock:
        _cache.clear()          # only the current day is worth keeping
        _cache[day] = info
    return info


def _clock(hhmm: str) -> str:
    return dt.datetime.strptime(hhmm, "%H:%M").strftime("%I:%M %p").lstrip("0")


def prompt_line() -> str:
    """One line for her system prompt: today's Islamic date (and Friday)."""
    try:
        info = day_info()
    except Exception:
        return ""
    line = f"\nToday in the Islamic calendar: {info['hijri']}."
    if dt.date.today().weekday() == 4:
        line += " It is Friday (Jumu'ah)."
    return line


@humaira_tool()
def prayer_times(day: str = "today") -> str:
    """Namaz (salah) times for today or tomorrow in his city — Fajr, sunrise,
    Dhuhr, Asr, Maghrib, Isha — with the Islamic (Hijri) date and which prayer
    is next. Use it for any question about namaz, azan, sehri, iftar or the
    Islamic date.

    Args:
        day: "today" or "tomorrow".
    """
    when = dt.date.today() + dt.timedelta(days=1 if "tomorrow" in (day or "").lower() else 0)
    try:
        info = day_info(when)
    except Exception as e:
        return f"I couldn't get the namaz times just now ({type(e).__name__})."
    t = info["timings"]
    parts = [f"Fajr {_clock(t['Fajr'])}", f"sunrise {_clock(t['Sunrise'])}", f"Dhuhr {_clock(t['Dhuhr'])}",
             f"Asr {_clock(t['Asr'])}", f"Maghrib {_clock(t['Maghrib'])}", f"Isha {_clock(t['Isha'])}"]
    out = f"Namaz times in {info['place']} for {'tomorrow' if when != dt.date.today() else 'today'} ({info['hijri']}): " + ", ".join(parts) + "."
    if when == dt.date.today():
        now = dt.datetime.now().strftime("%H:%M")
        nxt = next((p for p in PRAYERS if t[p] > now), None)
        out += f" Next is {nxt} at {_clock(t[nxt])}." if nxt else " All of today's prayers have come in; Fajr is next, tomorrow."
        out += f" Sehri ends at Fajr and iftar is at Maghrib ({_clock(t['Maghrib'])})." if info["hijri_month"].lower().startswith("rama") else ""
    return out


_LINES = {
    "Fajr": "Mister ji, Fajr का वक़्त हो गया है। उठ जाइए, नमाज़ पढ़ लीजिए।",
    "Dhuhr": "Mister ji, Zuhr का वक़्त हो गया है।",
    "Asr": "Asr का वक़्त हो गया है, Mister ji। दो मिनट निकाल लीजिए।",
    "Maghrib": "Mister ji, Maghrib की अज़ान का वक़्त हो गया है।",
    "Isha": "Isha का वक़्त हो गया है, Mister ji। नमाज़ पढ़ लीजिए, फिर आराम कीजिएगा।",
}


def start_prayer_calls(speak: Optional[Callable[[str], None]]) -> None:
    """Tell him, gently and once, when each prayer time comes in
    (faith.prayer_calls in config.yaml). Fajr only if faith.wake_for_fajr."""
    s = get_settings()
    if speak is None or not s.get("faith.enabled", True) or not s.get("faith.prayer_calls", True):
        return

    def _loop():
        from .. import ui_state

        told: set = set()
        while ui_state.is_running():
            try:
                today = dt.date.today()
                t = day_info(today)["timings"]
                now = dt.datetime.now().strftime("%H:%M")
                for prayer in PRAYERS:
                    key = (today, prayer)
                    if t[prayer] == now and key not in told:
                        told.add(key)
                        if prayer == "Fajr" and not s.get("faith.wake_for_fajr", False):
                            continue
                        if not ui_state.is_paused():
                            print(f"[namaz] {prayer} time")
                            ui_state.set_caption(_LINES[prayer])
                            speak(_LINES[prayer])
            except Exception:
                pass
            time.sleep(20)

    threading.Thread(target=_loop, daemon=True, name="namaz").start()
