"""Quick system status: CPU, memory, disk, battery, internet speed."""

from __future__ import annotations

from .registry import humaira_tool


@humaira_tool()
def get_system_status() -> str:
    """Report current CPU, memory, and disk usage."""
    import psutil

    cpu = psutil.cpu_percent(interval=0.4)
    mem = psutil.virtual_memory()
    disk = psutil.disk_usage("C:\\")
    gb = 1024 ** 3
    return (
        f"CPU at {cpu:.0f}%. Memory {mem.percent:.0f}% used "
        f"({mem.used // gb} of {mem.total // gb} GB). "
        f"Disk C: {disk.percent:.0f}% used, {disk.free // gb} GB free."
    )


@humaira_tool()
def get_battery() -> str:
    """Report battery percentage and whether it's charging."""
    import psutil

    battery = psutil.sensors_battery()
    if battery is None:
        return "No battery detected — this looks like a desktop or the sensor is unavailable."
    state = "charging" if battery.power_plugged else "on battery"
    extra = ""
    if not battery.power_plugged and battery.secsleft and battery.secsleft > 0:
        extra = f", about {battery.secsleft // 60} minutes left"
    return f"Battery at {battery.percent:.0f}% ({state}{extra})."


def _mbps(byte_count: int, seconds: float) -> float:
    return byte_count * 8 / max(seconds, 1e-6) / 1e6


@humaira_tool()
def internet_speed_test() -> str:
    """Measure the internet connection right now: download and upload speed in
    Mbps and the ping. Use this whenever the user asks how fast their internet
    is or to check/test the speed. Takes about ten seconds."""
    import time

    import httpx

    base = "https://speed.cloudflare.com"
    try:
        with httpx.Client(timeout=httpx.Timeout(20.0, connect=6.0), headers={"User-Agent": "speed-check"}) as client:
            pings = []
            for _ in range(4):
                t = time.perf_counter()
                client.get(f"{base}/__down", params={"bytes": 0})
                pings.append((time.perf_counter() - t) * 1000)

            # Download for about 6 seconds (the server caps one request at 50 MB).
            got, t0 = 0, time.perf_counter()
            while time.perf_counter() - t0 < 6.0:
                with client.stream("GET", f"{base}/__down", params={"bytes": 50_000_000}) as resp:
                    resp.raise_for_status()
                    for chunk in resp.iter_bytes(256 * 1024):
                        got += len(chunk)
                        if time.perf_counter() - t0 > 6.0:
                            break
            down = _mbps(got, time.perf_counter() - t0)

            # Upload a payload sized to finish in a few seconds on a slow line.
            size = 2_000_000 if down < 10 else 10_000_000
            t0 = time.perf_counter()
            client.post(f"{base}/__up", content=bytes(size))
            up = _mbps(size, time.perf_counter() - t0)
    except Exception as e:
        return f"I couldn't measure the speed ({type(e).__name__}); the internet may be down or very slow."
    return (f"Download about {down:.0f} Mbps, upload about {up:.0f} Mbps, "
            f"ping {min(pings[1:]):.0f} milliseconds.")
