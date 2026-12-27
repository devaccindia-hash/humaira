"""Free internet knowledge tools (no API keys): live weather and Wikipedia."""

from __future__ import annotations

import json
import urllib.parse
import urllib.request

from .registry import humaira_tool


def _get(url: str, timeout: int = 6) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": "Humaira/1.0 (personal assistant)"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", "replace")


_WMO = {
    0: "clear sky", 1: "mainly clear", 2: "partly cloudy", 3: "overcast", 45: "fog", 48: "icy fog",
    51: "light drizzle", 53: "drizzle", 55: "heavy drizzle", 61: "light rain", 63: "rain",
    65: "heavy rain", 66: "freezing rain", 67: "heavy freezing rain", 71: "light snow", 73: "snow",
    75: "heavy snow", 77: "snow grains", 80: "rain showers", 81: "heavy showers",
    82: "violent showers", 85: "snow showers", 86: "heavy snow showers", 95: "thunderstorm",
    96: "thunderstorm with hail", 99: "severe thunderstorm with hail",
}


def _weather_wttr(location: str) -> str:
    raw = _get(f"https://wttr.in/{urllib.parse.quote(location)}?format=j1")
    cur = json.loads(raw)["current_condition"][0]
    desc = cur["weatherDesc"][0]["value"]
    return (
        f"Weather in {location}: {cur['temp_C']}°C (feels like {cur['FeelsLikeC']}°C), "
        f"{desc}, humidity {cur['humidity']}%, wind {cur['windspeedKmph']} km/h."
    )


def _weather_open_meteo(location: str) -> str:
    """Fallback: Open-Meteo (free, no key, very reliable) — geocode, then current + today."""
    geo = json.loads(_get(
        "https://geocoding-api.open-meteo.com/v1/search?count=1&language=en&name="
        + urllib.parse.quote(location)))
    hits = geo.get("results") or []
    if not hits:
        raise ValueError(f"unknown place '{location}'")
    g = hits[0]
    data = json.loads(_get(
        "https://api.open-meteo.com/v1/forecast?"
        f"latitude={g['latitude']}&longitude={g['longitude']}"
        "&current=temperature_2m,apparent_temperature,relative_humidity_2m,wind_speed_10m,weather_code"
        "&daily=temperature_2m_max,temperature_2m_min,precipitation_probability_max&forecast_days=1&timezone=auto"))
    c, d = data["current"], data.get("daily", {})
    desc = _WMO.get(int(c.get("weather_code", -1)), "")
    place = g.get("name", location) + (f", {g['country']}" if g.get("country") else "")
    out = (f"Weather in {place}: {c['temperature_2m']:.0f}°C (feels like {c['apparent_temperature']:.0f}°C)"
           f"{', ' + desc if desc else ''}, humidity {c['relative_humidity_2m']}%, wind {c['wind_speed_10m']:.0f} km/h.")
    if d.get("temperature_2m_max"):
        out += (f" Today: high {d['temperature_2m_max'][0]:.0f}°C, low {d['temperature_2m_min'][0]:.0f}°C"
                f", rain chance {d.get('precipitation_probability_max', [0])[0]}%.")
    return out


@humaira_tool()
def get_weather(location: str = "") -> str:
    """Get the current weather (and today's high/low) for a place — free, no key.

    Args:
        location: City or place name, e.g. "Lucknow" or "London". Empty = the
            user's home city from config.
    """
    if not (location or "").strip():
        from ..config import get_settings

        location = (get_settings().get("app.city") or "").strip()
        if not location:
            return "Which city? (Set app.city in config.yaml so I know your home town.)"
    errors = []
    for fn in (_weather_open_meteo, _weather_wttr):
        try:
            return fn(location)
        except Exception as e:
            errors.append(f"{fn.__name__}: {e}")
    return f"I couldn't get the weather for {location} right now ({'; '.join(errors)})."


@humaira_tool()
def wikipedia_summary(topic: str) -> str:
    """Look up a short factual summary of a topic from Wikipedia (free).

    Args:
        topic: What to look up, e.g. "Albert Einstein" or "black hole".
    """
    try:
        slug = urllib.parse.quote(topic.strip().replace(" ", "_"))
        data = json.loads(_get(f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"))
        extract = data.get("extract")
        return extract if extract else f"I couldn't find a Wikipedia summary for '{topic}'."
    except Exception as e:
        return f"I couldn't look up '{topic}': {e}"
