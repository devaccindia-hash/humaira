"""Tool registry: every capability is a plain function decorated with @humaira_tool.

The decorator wraps the function with the Anthropic SDK's @beta_tool (which
auto-generates the JSON schema from the signature and docstring) and records
metadata used by the safety layer. Adding a new capability = adding one
decorated function to a module under humaira/tools/.
"""

from __future__ import annotations

import functools

from anthropic import beta_tool

from ..config import get_settings

# name -> {"is_risky": bool, "tool": <beta_tool-wrapped callable>}
TOOL_METADATA: dict[str, dict] = {}


def humaira_tool(is_risky: bool = False):
    def decorator(fn):
        @functools.wraps(fn)
        def guarded(*args, **kwargs):
            denied = get_settings().get("safety.denied_tools") or []
            if fn.__name__ in denied:
                return (
                    f"The action '{fn.__name__}' is disabled by the safety "
                    "denylist and cannot be executed."
                )
            return fn(*args, **kwargs)

        wrapped = beta_tool(guarded)
        TOOL_METADATA[fn.__name__] = {"is_risky": is_risky, "tool": wrapped}
        return wrapped

    return decorator


def all_tools() -> list:
    """Import every tool module (so decorators run) and return the tool list."""
    from . import (  # noqa: F401  (registration side effect)
        apps,
        browser,
        computer,
        daily,
        email_read,
        files,
        islamic,
        knowledge,
        listening,
        memory_tools,
        mouse,
        phone,
        power_tools,
        productivity,
        reminders,
        screen,
        skills_tools,
        sms,
        system_control,
        system_info,
        todo,
        utilities,
        web,
        windows,
    )

    return [meta["tool"] for meta in TOOL_METADATA.values()]
