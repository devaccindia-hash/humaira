"""Universal "do anything" tools.

These give Humaira open-ended control of the PC beyond the curated tools:
run any PowerShell command or Python snippet, drive the GUI (type text,
press hotkeys, media keys), and install software by name.

Read-only PowerShell (Get-*, Test-*, ipconfig, tasklist, ...) runs at once —
it can't change anything, so a confirmation would only slow her down. Anything
that can modify the system is confirmation-gated: Humaira speaks and prints the
exact command before running it, and silence cancels, because a misheard voice
command here could do real damage.
"""

from __future__ import annotations

import re
import subprocess

from .confirmation import confirm_action
from .registry import humaira_tool

# Trim tool output so a huge dump doesn't blow the model's context.
MAX_OUTPUT_CHARS = 6000

# First word of a pipeline segment that can only READ (prefix match for the
# cmdlet verbs, exact match for the classic commands).
_RO_PREFIXES = ("get-", "test-", "select-", "measure-", "format-", "sort-", "where-", "group-",
                "convertto-", "convertfrom-", "resolve-", "find-", "show-", "compare-", "out-string",
                "foreach-object", "write-output", "write-host", "echo", "split-path", "join-path")
_RO_EXACT = {"hostname", "whoami", "ipconfig", "systeminfo", "tasklist", "netstat", "ping", "nslookup",
             "tracert", "dir", "ls", "gci", "gps", "gsv", "gc", "cat", "type", "pwd", "gl", "date", "ver",
             "driverquery", "arp", "getmac", "route", "wmic", "winget", "python", "pip", "git", "%", "?",
             "select", "sort", "measure", "ft", "fl", "fw", "gm", "gcm", "tree", "where", "findstr", "more"}
# Anything here anywhere in the command => it's a write; confirm.
_DANGER = ("remove-", "set-", "new-", "stop-", "start-", "restart-", "invoke-", "iex", "rm ", "del ", "erase ",
           "rmdir", "rd ", "move-", "mv ", "copy-", "cp ", "rename-", "ren ", "clear-", "out-file", "add-",
           "disable-", "enable-", "install-", "uninstall-", "update-", "register-", "unregister-", "import-",
           "export-", "reg ", "netsh", "shutdown", "taskkill", "format ", "diskpart", "bcdedit", "schtasks",
           "sc ", "net stop", "net start", "net user", "call ", "delete", " set ", "-force", "-confirm",
           "$(", "`", "[system.io.file]::write", "downloadfile", "invoke-webrequest", "iwr", "curl ", "wget ",
           "start ", "&", ">", "kill", "push-", "pop-", "wait-", "send-", "write-", "tee-", "git push",
           "git commit", "git reset", "git checkout", "pip install", "pip uninstall", "python -c",
           "winget install", "winget uninstall", "winget upgrade", "wmic process call", "attrib ")


# .NET methods that only compute or format. Any other method call — e.g.
# (Get-Service x).Stop() or [IO.File]::WriteAllText(...) — can change the
# system without using a cmdlet, so it is treated as a write.
_SAFE_METHODS = {
    "tostring", "substring", "split", "trim", "trimstart", "trimend", "replace", "contains", "startswith",
    "endswith", "tolower", "toupper", "indexof", "padleft", "padright", "equals", "gettype", "join", "format",
    "isnullorempty", "isnullorwhitespace", "round", "floor", "ceiling", "abs", "max", "min", "pow", "sqrt",
    "truncate", "parse", "adddays", "addhours", "addminutes", "addseconds", "addmonths", "addyears",
    "tolocaltime", "touniversaltime", "toshortdatestring", "toshorttimestring", "getfolderpath",
    "fromseconds", "frommilliseconds", "getenvironmentvariable",
}
_METHOD_CALL = re.compile(r"(?:\.|::)\s*([a-z_]\w*)\s*\(")


def _pipeline_segments(command: str) -> list[str]:
    """Split on | and ; at the top level only, so a calculated property such as
    @{Name='GB'; Expression={[math]::Round($_.Free / 1GB)}} stays in one piece."""
    segments, depth, start = [], 0, 0
    for i, ch in enumerate(command):
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth = max(0, depth - 1)
        elif ch in "|;\n" and depth == 0:
            segments.append(command[start:i])
            start = i + 1
    segments.append(command[start:])
    return [seg.strip() for seg in segments if seg.strip()]


def is_read_only_command(command: str) -> bool:
    """True if every pipeline segment starts with a read-only command and no
    write-capable token appears anywhere. Conservative: when in doubt, False."""
    low = " " + " ".join((command or "").lower().split()) + " "
    if any(d in low for d in _DANGER):
        return False
    if any(name not in _SAFE_METHODS for name in _METHOD_CALL.findall(low)):
        return False
    segments = _pipeline_segments(low)
    if not segments:
        return False
    for seg in segments:
        # Peel harmless wrappers: [math]::round((Get-PSDrive C).Free / 1GB) -> get-psdrive ...
        seg = re.sub(r"^(\[[\w.]+\]::\w+\s*\(+\s*)+", "", seg).lstrip("( ")
        if not seg:
            return False
        head = seg.split()[0].strip("()")
        if head.startswith("$"):
            return False
        if not (head in _RO_EXACT or any(head.startswith(p) for p in _RO_PREFIXES)):
            return False
        if head == "winget" and not any(w in seg for w in ("winget list", "winget search", "winget show")):
            return False
        if head in ("python", "pip", "git") and not any(w in seg for w in ("--version", "-v ", "pip list", "pip show", "git status", "git log", "git diff", "git branch")):
            return False
    return True


def _trim(text: str) -> str:
    text = text or ""
    if len(text) > MAX_OUTPUT_CHARS:
        return text[:MAX_OUTPUT_CHARS] + f"\n...[truncated {len(text) - MAX_OUTPUT_CHARS} chars]"
    return text


@humaira_tool(is_risky=True)
def run_powershell(command: str, purpose: str = "") -> str:
    """Run any Windows PowerShell command — the universal tool for ANY task
    with no dedicated tool: files, services, processes, network, Wi-Fi,
    Bluetooth, registry, scheduled tasks, installed apps, printers, WMI/CIM,
    and more. Read-only commands (Get-*, ipconfig, tasklist...) run instantly;
    commands that change something ask the user to confirm first.

    Args:
        command: The PowerShell command(s) to execute.
        purpose: A short plain-language description of what this achieves,
            spoken to the user during confirmation (e.g. "free up disk space
            by emptying the recycle bin").
    """
    desc = purpose.strip().rstrip(".") or "do what you asked"
    if is_read_only_command(command):
        print(f"[powershell] read-only, running without confirmation: {command}")
    elif not confirm_action(f"run a PowerShell command to {desc[0].lower() + desc[1:]}. The command is: {command}"):
        return "Cancelled — the user did not confirm running the command."
    try:
        result = subprocess.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", command],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return "The command timed out after 120 seconds."
    out = _trim(result.stdout).strip()
    err = _trim(result.stderr).strip()
    if result.returncode == 0:
        return "Done." + (f"\nOutput:\n{out}" if out else "")
    return f"The command exited with code {result.returncode}." + (
        f"\nError:\n{err}" if err else ""
    ) + (f"\nOutput:\n{out}" if out else "")


@humaira_tool(is_risky=True)
def run_python(code: str, purpose: str = "") -> str:
    """Run an arbitrary Python snippet in a fresh subprocess. Use for tasks
    that are easier in Python than PowerShell (calculations, text/file
    processing, quick scripting). Requires user confirmation.

    Args:
        code: The Python source to execute. Print anything you want reported back.
        purpose: A short plain-language description spoken during confirmation.
    """
    desc = purpose.strip() or "run a Python script"
    if not confirm_action(f"{desc}. Running Python code."):
        return "Cancelled — the user did not confirm running the code."
    try:
        result = subprocess.run(
            ["python", "-c", code],
            capture_output=True,
            text=True,
            timeout=120,
        )
    except subprocess.TimeoutExpired:
        return "The script timed out after 120 seconds."
    out = _trim(result.stdout).strip()
    err = _trim(result.stderr).strip()
    if result.returncode == 0:
        return "Done." + (f"\nOutput:\n{out}" if out else " (no output)")
    return f"The script raised an error.\n{err}"


@humaira_tool(is_risky=True)
def install_app(name: str) -> str:
    """Install a program by name using winget (Windows Package Manager), e.g.
    "VLC", "7zip", "Discord", "Google Chrome". Confirms with the user first;
    may take a few minutes.

    Args:
        name: The app to install (a winget package name or id).
    """
    name = (name or "").strip()
    if not name:
        return "Which app should I install?"
    if not confirm_action(f"install {name} using winget"):
        return "Cancelled — nothing was installed."
    try:
        result = subprocess.run(
            ["winget", "install", "--name", name, "--accept-package-agreements",
             "--accept-source-agreements", "--silent", "--disable-interactivity"],
            capture_output=True, text=True, timeout=900,
        )
    except FileNotFoundError:
        return "winget isn't available on this PC (install 'App Installer' from the Microsoft Store)."
    except subprocess.TimeoutExpired:
        return f"Installing {name} is taking too long; check it manually."
    out = _trim((result.stdout or "") + (result.stderr or "")).strip()
    if result.returncode == 0:
        return f"Installed {name}." + (f"\n{out[-400:]}" if out else "")
    if "Multiple packages found" in out:
        return f"Several packages match '{name}':\n{out[-1500:]}\nTell me which one (name or id)."
    return f"winget couldn't install {name} (exit {result.returncode}).\n{out[-800:]}"


# -- GUI automation (for apps with no command line) --------------------------

@humaira_tool()
def type_text(text: str) -> str:
    """Type text into the currently focused window, as if from the keyboard.
    Works for Hindi/Unicode too.

    Args:
        text: The text to type.
    """
    import pyautogui

    if all(ord(ch) < 128 for ch in text):
        pyautogui.write(text, interval=0.01)
    else:
        # pyautogui.write can't type non-ASCII; paste it via the clipboard instead.
        import pyperclip

        old = None
        try:
            old = pyperclip.paste()
        except Exception:
            pass
        pyperclip.copy(text)
        pyautogui.hotkey("ctrl", "v")
        if old is not None:
            import threading

            threading.Timer(1.0, lambda: pyperclip.copy(old)).start()
    return f"Typed {len(text)} characters into the active window."


@humaira_tool()
def press_hotkey(keys: str) -> str:
    """Press a keyboard shortcut in the active window.

    Args:
        keys: Keys joined by '+', e.g. "ctrl+s", "alt+f4", "ctrl+shift+esc",
            "win+d". Single keys like "enter" or "escape" are also valid.
    """
    import pyautogui

    parts = [k.strip().lower() for k in keys.split("+") if k.strip()]
    if not parts:
        return "No keys given."
    if len(parts) == 1:
        pyautogui.press(parts[0])
    else:
        pyautogui.hotkey(*parts)
    return f"Pressed {keys}."


@humaira_tool()
def media_control(action: str) -> str:
    """Control media playback via the keyboard media keys (works with most
    players and browsers).

    Args:
        action: One of "play_pause", "next", "previous", "stop",
            "volume_up", "volume_down", "mute".
    """
    import pyautogui

    key_map = {
        "play_pause": "playpause",
        "next": "nexttrack",
        "previous": "prevtrack",
        "stop": "stop",
        "volume_up": "volumeup",
        "volume_down": "volumedown",
        "mute": "volumemute",
    }
    key = key_map.get(action.strip().lower())
    if not key:
        return f"Unknown media action '{action}'. Valid: {', '.join(key_map)}."
    pyautogui.press(key)
    return f"Media: {action}."
