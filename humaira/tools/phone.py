"""Reach him on his phone (Telegram), when it is linked."""

from __future__ import annotations

from .registry import humaira_tool


@humaira_tool()
def send_to_phone(message: str) -> str:
    """Send him a message on his phone through Telegram. Use it when he asks
    you to send or forward something to his phone, or when a scheduled task
    finishes and he may not be at the PC.

    Args:
        message: The text to send.
    """
    from .. import telegram_bridge

    if telegram_bridge.send_to_owner(message):
        return "Sent to his phone."
    return ("His phone is not linked. It needs a Telegram bot token in .env (TELEGRAM_BOT_TOKEN) "
            "and the six-digit code sent once from his phone.")
