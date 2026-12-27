"""Loads .env secrets and config.yaml settings into a single Settings object."""

from __future__ import annotations

from pathlib import Path

import yaml
from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent


class Settings:
    """Read-only dotted-path access over the config.yaml dict.

    Example: settings.get("llm.model", "claude-sonnet-5")
    """

    def __init__(self, data: dict):
        self._data = data or {}

    def get(self, path: str, default=None):
        node = self._data
        for key in path.split("."):
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node

    def set(self, path: str, value) -> None:
        """Override a setting in memory (used by hardware auto-tuning). Creates
        intermediate dicts as needed. Does not write back to config.yaml."""
        keys = path.split(".")
        node = self._data
        for key in keys[:-1]:
            nxt = node.get(key)
            if not isinstance(nxt, dict):
                nxt = {}
                node[key] = nxt
            node = nxt
        node[keys[-1]] = value


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        load_dotenv(PROJECT_ROOT / ".env")
        config_path = PROJECT_ROOT / "config.yaml"
        with open(config_path, encoding="utf-8") as f:
            _settings = Settings(yaml.safe_load(f))
    return _settings
