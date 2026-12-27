"""Let Humaira LOOK at the screen and answer questions about it — read an
error message, summarize an article, say what's in a chart — using the vision
models (cloud first, then the backup, then a local one). Read-only: it never clicks."""

from __future__ import annotations

import base64
import io

from ..config import get_settings
from .registry import humaira_tool


def _screenshot_jpeg(scale: float = 1.0, quality: int = 80) -> str:
    import mss
    from PIL import Image

    with mss.mss() as sct:
        raw = sct.grab(sct.monitors[1])
        img = Image.frombytes("RGB", raw.size, raw.rgb)
    if scale < 1.0:
        img = img.resize((max(1, int(img.size[0] * scale)), max(1, int(img.size[1] * scale))))
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return base64.b64encode(buf.getvalue()).decode()


@humaira_tool()
def look_at_screen(question: str = "Describe what is on the screen right now.") -> str:
    """Take a screenshot and answer a question about what's on screen: read an
    error, summarize the page, describe an image, check what a window shows.
    Does not click anything.

    Args:
        question: What to find out, e.g. "read the error message" or "what
            does this email say".
    """
    from .. import vision

    def build(scale: float) -> list[dict]:
        return [
            {"role": "system", "content": "You are looking at a screenshot of the user's Windows PC. "
             "Answer their question about what is on screen precisely and concisely, in plain text. "
             "If asked to read text, transcribe it accurately."},
            {"role": "user", "content": [
                {"type": "text", "text": question},
                {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{_screenshot_jpeg(scale)}"}},
            ]},
        ]

    candidates = vision.eyes(get_settings())
    if not candidates:
        return "Screen reading needs a vision model: set GROQ_API_KEY in .env, or install Ollama for a local one."
    text, _, error = vision.see(candidates, build, 500)
    if error is not None:
        return f"I couldn't look at the screen ({type(error).__name__}: {str(error)[:160]})."
    return text.strip()
