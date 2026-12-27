"""Process watchdog — Humaira never stays down.

Runs `python -m humaira.main` as a child process and relaunches it whenever it
exits UNEXPECTEDLY (crash, out-of-memory, a segfaulting native library, or the
OS killing it) — the failures Python itself cannot catch. Uses exponential
backoff so a hard, instant-crash loop can't spin the CPU.

It stops (does NOT relaunch) only when:
  * the child exits cleanly with code 0 — i.e. the user asked Humaira to quit; or
  * a stop sentinel file (humaira.stop) is present.

Run this instead of main.py for a truly always-on assistant:
    python -m humaira.supervisor            # or Humaira.bat
"""

from __future__ import annotations

import subprocess
import sys
import time

from .config import PROJECT_ROOT
from .resilience import CRASH_LOG, log_error

STOP_FILE = PROJECT_ROOT / "humaira.stop"

_MIN_DELAY = 2.0
_MAX_DELAY = 30.0
# If the child survived at least this long, treat the next crash as fresh
# (reset backoff) rather than part of a tight crash loop.
_HEALTHY_SECONDS = 60.0


def run() -> int:
    args = sys.argv[1:]
    delay = _MIN_DELAY
    print("[supervisor] Humaira watchdog started — she will auto-restart if she ever stops.")

    while True:
        if STOP_FILE.exists():
            try:
                STOP_FILE.unlink()
            except OSError:
                pass
            print("[supervisor] stop file found — not restarting.")
            return 0

        started = time.time()
        try:
            proc = subprocess.run([sys.executable, "-m", "humaira.main", *args])
            code = proc.returncode
        except KeyboardInterrupt:
            print("\n[supervisor] interrupted — stopping.")
            return 0
        except Exception as e:  # couldn't even launch — log and retry
            log_error("supervisor.launch", e)
            code = -1

        ran = time.time() - started

        if code == 0:
            print("[supervisor] Humaira exited cleanly. Goodbye.")
            return 0

        # Unexpected exit -> restart with backoff.
        if ran >= _HEALTHY_SECONDS:
            delay = _MIN_DELAY  # it was healthy for a while; this is a fresh crash
        try:
            with open(CRASH_LOG, "a", encoding="utf-8") as f:
                f.write(f"\n===== {time.strftime('%Y-%m-%dT%H:%M:%S')}  [supervisor] "
                        f"child exited code={code} after {ran:.0f}s — restarting in {delay:.0f}s =====\n")
        except Exception:
            pass
        print(f"[supervisor] Humaira stopped unexpectedly (exit {code} after {ran:.0f}s). "
              f"Restarting in {delay:.0f}s… (create 'humaira.stop' to prevent this)")
        try:
            time.sleep(delay)
        except KeyboardInterrupt:
            print("\n[supervisor] interrupted — stopping.")
            return 0
        delay = min(delay * 2, _MAX_DELAY)


if __name__ == "__main__":
    sys.exit(run())
