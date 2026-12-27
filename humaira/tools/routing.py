"""Per-turn tool routing — send the model only the tools this request needs.

Why: the tool list is resent on EVERY request. With ~75 tools that's ~6,500
tokens per call, which (a) blows through Groq's free 8k tokens-per-minute the
moment a tool round happens, forcing a minute-long stall, and (b) costs real
money on paid brains. Routing keeps a CORE set that is always present (the
"do anything" tools included: run_powershell, run_python, control_computer)
and adds the other groups only when the user's words point at them. English,
Hindi (Devanagari) and Hinglish keywords are covered.

Set `llm.tool_routing: all` in config.yaml to always send everything.
"""

from __future__ import annotations

# Always available. Includes the universal escape hatches, so nothing is ever
# impossible — a missing specialised tool just means PowerShell does it.
# Kept SMALL on purpose: the free brains allow about 8,000 tokens a minute and
# every tool here is paid for on every request. Everything else arrives through
# the keyword groups below.
CORE = {
    "open_application", "open_website", "search_web", "run_powershell",
    "look_at_screen", "remember", "set_reminder", "play_on_youtube", "pause_listening", "use_skill",
}

# The local brain gets the SAME tools on every turn (llm.tool_routing: fixed).
# A local model keeps what it has already read in memory; if the tool list
# changed with every sentence it would have to re-read its whole prompt each
# time (measured: ~7 s to answer instead of ~1 s).
FIXED = CORE | {
    "youtube_control", "prayer_times", "get_weather", "get_news", "set_volume",
    "schedule_task", "list_reminders", "cancel_reminder", "add_todo", "list_todos", "internet_speed_test",
    "get_system_status", "focus_window", "close_application", "type_text", "press_hotkey",
    "write_text_file", "find_file", "control_computer", "save_skill", "whatsapp_message", "send_email",
}   # kept to about thirty: every tool here costs the local model part of its small memory

# group -> (keywords, tools). Keyword match is a plain substring test on the
# lower-cased last two user messages.
GROUPS: dict[str, tuple[tuple[str, ...], tuple[str, ...]]] = {
    "email": (
        ("email", "mail", "inbox", "gmail", "unread", "ईमेल", "मेल", "bhej", "भेज"),
        ("send_email", "compose_email", "check_email", "read_latest_email", "search_email"),
    ),
    "skills": (
        ("skill", "learn", "teach", "from now on", "next time", "whenever i", "always do", "what can you do",
         "सीख", "सिखा", "अगली बार", "हमेशा", "आगे से"),
        ("use_skill", "list_skills", "save_skill"),
    ),
    "faith": (
        ("namaz", "namaaz", "salah", "salat", "prayer", "azan", "adhan", "fajr", "zuhr", "dhuhr", "asr", "maghrib",
         "isha", "jumma", "juma", "sehri", "suhoor", "iftar", "roza", "ramadan", "ramzan", "eid", "hijri", "islamic",
         "नमाज़", "नमाज", "अज़ान", "अजान", "फज्र", "ज़ुहर", "असर", "मग़रिब", "मगरिब", "ईशा", "इशा", "जुमा", "सहरी",
         "इफ्तार", "रोज़ा", "रमज़ान", "ईद"),
        ("prayer_times",),
    ),
    "web": (
        ("website", "site", "chrome", "browser", "google", "youtube", ".com", "tab", "link", "online",
         "वेबसाइट", "क्रोम", "ब्राउज़र", "गूगल", "यूट्यूब", "टैब"),
        ("open_in_chrome", "open_website", "play_on_youtube", "search_web", "read_webpage"),
    ),
    "time": (
        ("time", "date", "day", "clock", "today", "समय", "टाइम", "तारीख", "बजे", "कितने बज"),
        ("get_current_time",),
    ),
    "code": (
        ("python", "script", "code", "calculate", "compute", "convert", "program", "कोड", "स्क्रिप्ट", "हिसाब"),
        ("run_python",),
    ),
    "calendar": (
        ("calendar", "meeting", "event", "appointment", "interview", "schedule", "invite", "मीटिंग", "कैलेंडर"),
        ("create_calendar_event",),
    ),
    "mouse": (
        ("click", "mouse", "drag", "scroll", "cursor", "select", "double", "right-click", "क्लिक", "स्क्रॉल"),
        ("click", "double_click", "move_mouse", "scroll", "drag", "get_screen_info"),
    ),
    "keyboard": (
        ("type", "press", "hotkey", "keyboard", "enter", "ctrl", "alt+", "paste", "copy", "undo", "clipboard",
         "dictate", "write this", "टाइप", "पेस्ट", "कॉपी"),
        ("type_text", "press_hotkey", "get_clipboard", "set_clipboard", "get_screen_info"),
    ),
    "media": (
        ("play", "pause", "song", "music", "video", "youtube", "volume", "mute", "next", "previous", "skip",
         "track", "louder", "quieter", "spotify", "gaana", "full screen", "fullscreen", "forward", "rewind", "quality",
         "1080", "720", "subtitle", "caption", "autoplay", "theatre", "theater", "speed", "गाना", "बजाओ", "आवाज़",
         "आवाज", "वॉल्यूम", "म्यूट", "फुल स्क्रीन", "आगे", "पीछे", "क्वालिटी", "सबटाइटल", "ऑटोप्ले", "यूट्यूब"),
        ("play_on_youtube", "youtube_control", "media_control", "set_volume", "get_volume", "set_mute"),
    ),
    "screen": (
        ("screen", "screenshot", "see", "look", "read", "this", "here", "error", "what does", "what is on",
         "showing", "स्क्रीन", "देख", "पढ़", "ये क्या", "यह क्या"),
        ("look_at_screen", "take_screenshot", "control_computer", "get_screen_info", "focus_window"),
    ),
    "gui": (
        ("fill", "form", "book", "order", "login", "log in", "sign in", "checkout", "quality", "subtitle",
         "menu", "button", "setting", "option", "tab", "toggle", "enable", "disable", "फॉर्म", "बटन"),
        ("control_computer", "get_screen_info", "click", "type_text", "press_hotkey", "scroll"),
    ),
    "files": (
        ("file", "folder", "document", "download", "desktop", "pdf", "photo", "picture", "image", "video",
         "open", "find", "where", "delete", "rename", "move", "copy", "save", "text", "notes", "txt",
         "script", "create", "make", "write", "फाइल", "फ़ाइल", "फोल्डर", "डाउनलोड", "डिलीट", "बनाओ", "लिखो"),
        ("open_path", "list_files", "find_file", "delete_file", "read_text_file", "write_text_file"),
    ),
    "windows": (
        ("window", "switch", "minimize", "maximize", "focus", "bring", "close", "desktop", "show me",
         "running", "open apps", "quit", "kill", "बंद", "विंडो", "खोलो", "खोल"),
        ("focus_window", "list_open_windows", "window_action", "minimize_all_windows", "close_application"),
    ),
    "apps": (
        ("open", "launch", "start", "run", "install", "uninstall", "app", "program", "software", "chrome",
         "notepad", "word", "excel", "whatsapp", "spotify", "vs code", "खोलो", "चालू", "इंस्टॉल", "ऐप"),
        ("open_application", "list_installed_apps", "install_app", "close_application"),
    ),
    "power": (
        ("shutdown", "shut down", "restart", "reboot", "sleep", "lock", "turn off", "power", "log off",
         "hibernate", "बंद करो", "रीस्टार्ट", "लॉक", "सो जाओ"),
        ("shutdown_pc", "restart_pc", "sleep_pc", "lock_pc", "cancel_shutdown"),
    ),
    "display": (
        ("brightness", "dim", "bright", "dark", "screen light", "ब्राइटनेस", "चमक", "रोशनी"),
        ("set_brightness",),
    ),
    "system": (
        ("cpu", "memory", "ram", "disk", "space", "battery", "status", "performance", "slow", "process",
         "service", "ip", "network", "wifi", "internet", "bluetooth", "driver", "update", "temperature",
         "speed", "बैटरी", "स्पीड", "नेटवर्क", "वाईफाई", "इंटरनेट", "नेट"),
        ("get_system_status", "get_battery", "list_installed_apps", "internet_speed_test"),
    ),
    "notes": (
        ("note", "jot", "write down", "todo", "to-do", "to do", "task", "list", "done", "finished",
         "complete", "remove", "नोट", "टास्क", "काम", "लिस्ट", "हो गया"),
        ("save_note", "read_notes", "clear_notes", "add_todo", "list_todos", "complete_todo", "remove_todo"),
    ),
    "knowledge": (
        ("who", "what", "when", "where", "why", "how", "wikipedia", "define", "meaning", "news", "headline",
         "weather", "temperature", "rain", "forecast", "search", "google", "look up", "latest", "price",
         "summarize", "summary", "article", "website", "link", "http", "कौन", "क्या", "कब", "कहाँ", "क्यों",
         "कैसे", "मौसम", "खबर", "समाचार", "सर्च", "बारिश"),
        ("wikipedia_summary", "get_news", "get_weather", "search_web", "read_webpage"),
    ),
    "messaging": (
        ("sms", "text", "whatsapp", "message", "msg", "tell", "inform", "phone", "telegram", "मैसेज", "संदेश",
         "व्हाट्सएप", "बताओ", "फोन", "टेलीग्राम"),
        ("send_sms", "whatsapp_message", "send_email", "send_to_phone"),
    ),
    "memory": (
        ("remember", "forget", "recall", "my name", "i am", "i'm", "i like", "i prefer", "i live", "my ",
         "याद", "भूल", "मेरा", "मेरी", "मुझे"),
        ("remember", "recall_memories", "forget"),
    ),
    "reminders": (
        ("remind", "reminder", "timer", "alarm", "wake me", "minute", "hour", "o'clock", "tomorrow",
         "tonight", "morning", "evening", "cancel", "daily", "every", "at ", "pm", "am", "schedule", "automatically",
         "by yourself", "रोज़", "रोज", "हर ", "अपने आप", "बजे", "याद दिला",
         "अलार्म", "टाइमर", "कल", "सुबह", "शाम", "रात"),
        ("set_reminder", "list_reminders", "cancel_reminder", "schedule_task"),
    ),
    "day": (
        ("morning", "briefing", "my day", "today", "plan", "agenda", "evening", "good night", "update me",
         "सुबह", "आज", "दिन", "प्लान"),
        ("daily_briefing", "get_news", "get_weather", "list_reminders", "list_todos", "check_email"),
    ),
    "listen": (
        ("quiet", "silence", "stop listening", "mute", "unmute", "pause", "go to sleep", "wake up", "resume",
         "listen", "चुप", "सुनो", "रुको", "शांत"),
        ("pause_listening", "resume_listening"),
    ),
}


def _recent_user_text(messages: list[dict], n: int = 2) -> str:
    texts = [m.get("content", "") for m in messages if m.get("role") == "user" and isinstance(m.get("content"), str)]
    return " ".join(texts[-n:]).lower()


def select(tools: list, messages: list[dict]) -> list:
    """Return the subset of `tools` to send for this turn."""
    try:
        from ..config import get_settings

        mode = (get_settings().get("llm.tool_routing") or "auto").lower()
    except Exception:
        mode = "auto"
    if mode == "all" or not messages:
        return tools
    if mode == "fixed":
        return [t for t in tools if t.to_dict()["name"] in FIXED]

    text = _recent_user_text(messages)
    wanted = set(CORE)
    for keywords, names in GROUPS.values():
        if any(k in text for k in keywords):
            wanted.update(names)

    by_name = {}
    for t in tools:
        try:
            by_name[t.to_dict()["name"]] = t
        except Exception:
            by_name[getattr(t, "name", str(t))] = t
    chosen = [t for name, t in by_name.items() if name in wanted]
    return chosen or tools
