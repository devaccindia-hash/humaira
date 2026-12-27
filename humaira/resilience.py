"""Self-healing utilities — Humaira must never stop, at any cost.

Two layers of defense live here:
  * log_error()  — record any failure to humaira_crash.log without crashing.
  * LoopGuard    — wraps a forever-loop so a single bad iteration can never end
                   it; it logs, backs off briefly, and continues. A burst of
                   fast failures backs off progressively so it never busy-spins.

Process-level crashes (OOM, a segfaulting C-extension) that Python can't catch
are handled one level up by supervisor.py, which relaunches the whole app.
"""

from __future__ import annotations

import datetime
import time
import traceback

from .config import PROJECT_ROOT

CRASH_LOG = PROJECT_ROOT / "humaira_crash.log"


def log_error(where: str, exc: BaseException) -> None:
    """Append a timestamped traceback to the crash log. Never raises."""
    try:
        stamp = datetime.datetime.now().isoformat(timespec="seconds")
        tb = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
        with open(CRASH_LOG, "a", encoding="utf-8") as f:
            f.write(f"\n===== {stamp}  [{where}] =====\n{tb}")
    except Exception:
        pass  # logging must never be the thing that crashes us


class LoopGuard:
    """Keeps a `while True` loop alive forever. Call ok() after a good pass and
    failed(exc) in the except branch; failed() logs, backs off, and returns so
    the loop simply continues."""

    def __init__(self, where: str, speak=None, max_delay: float = 10.0):
        self.where = where
        self.speak = speak
        self.max_delay = max_delay
        self._delay = 0.5
        self._consecutive = 0

    def ok(self) -> None:
        self._consecutive = 0
        self._delay = 0.5

    def failed(self, exc: BaseException) -> None:
        self._consecutive += 1
        log_error(self.where, exc)
        delay = min(self._delay, self.max_delay)
        print(f"[resilience] {self.where}: recovered from {type(exc).__name__} "
              f"({exc}); continuing in {delay:.1f}s")
        # Reassure the user once per failure burst, but never let TTS crash us.
        if self._consecutive == 1 and self.speak is not None:
            try:
                self.speak("I hit a snag, but I'm still here. Recovering now.")
            except Exception:
                pass
        time.sleep(delay)
        self._delay = min(self._delay * 2, self.max_delay)
