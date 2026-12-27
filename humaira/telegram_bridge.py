"""Talk to Humaira from your phone, through Telegram.

Text her, or send a voice note, from anywhere: she answers in the chat and
does the work on this PC. Set TELEGRAM_BOT_TOKEN in .env (create a bot with
@BotFather in Telegram — free, two minutes) and start her.

Only ONE person can use the bot. The first time, she shows and says a
six-digit code at the PC; sending that code from your phone links your
Telegram account, and messages from anyone else are refused from then on.
Risky actions still ask first — the question arrives in the chat and only a
clear "yes" goes ahead.

Commands: /screen sends a picture of the screen; /unlink forgets the phone.
"""

from __future__ import annotations

import io
import json
import os
import queue
import secrets
import threading
import time

from .config import PROJECT_ROOT

LINK_FILE = PROJECT_ROOT / "humaira_telegram.json"
CONFIRM_WAIT_SECONDS = 90


class TelegramBridge:
    def __init__(self, assistant, stt=None, token: str | None = None, api=None):
        self.assistant = assistant
        self.stt = stt
        self.token = token or os.environ.get("TELEGRAM_BOT_TOKEN", "")
        self._api = api or self._http_api          # replaceable in tests
        self.owner = self._load_owner()
        self.code = "" if self.owner else f"{secrets.randbelow(900000) + 100000}"
        self._busy = threading.Lock()
        self._answers: queue.Queue = queue.Queue()  # replies to a pending yes/no
        self._waiting = False
        self._offset = 0

    # -- Telegram API ----------------------------------------------------------

    def _http_api(self, method: str, files=None, http_timeout: float = 40.0, **params):
        import httpx

        url = f"https://api.telegram.org/bot{self.token}/{method}"
        if files:
            resp = httpx.post(url, data=params, files=files, timeout=http_timeout)
        else:
            resp = httpx.post(url, json=params, timeout=http_timeout)
        data = resp.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method}: {data.get('description', resp.status_code)}")
        return data["result"]

    def send(self, text: str, chat_id=None) -> None:
        chat_id = chat_id or self.owner
        text = (text or "").strip()
        if not chat_id or not text:
            return
        for i in range(0, len(text), 3900):
            try:
                self._api("sendMessage", chat_id=chat_id, text=text[i:i + 3900])
            except Exception as e:
                print(f"[telegram] could not send: {e}")
                return

    def send_screenshot(self) -> None:
        import mss
        from PIL import Image

        with mss.mss() as sct:
            raw = sct.grab(sct.monitors[1])
            img = Image.frombytes("RGB", raw.size, raw.rgb)
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=80)
        self._api("sendPhoto", chat_id=self.owner, files={"photo": ("screen.jpg", buf.getvalue(), "image/jpeg")})

    # -- linking ---------------------------------------------------------------

    @staticmethod
    def _load_owner():
        try:
            return json.loads(LINK_FILE.read_text(encoding="utf-8")).get("owner")
        except (OSError, ValueError):
            return None

    def _save_owner(self, owner) -> None:
        self.owner = owner
        if owner is None:
            try:
                LINK_FILE.unlink()
            except OSError:
                pass
            self.code = f"{secrets.randbelow(900000) + 100000}"
        else:
            LINK_FILE.write_text(json.dumps({"owner": owner}), encoding="utf-8")
            self.code = ""

    # -- incoming --------------------------------------------------------------

    def handle_update(self, update: dict) -> None:
        msg = update.get("message") or {}
        chat_id = (msg.get("chat") or {}).get("id")
        if chat_id is None:
            return
        text = (msg.get("text") or "").strip()

        if self.owner is None:
            if text and text == self.code:
                self._save_owner(chat_id)
                print("[telegram] phone linked.")
                self.send("Linked. It's me, Humaira — you can talk to me from here now.")
            else:
                self.send("This is a private assistant. Send the six-digit code shown on the PC to link.", chat_id)
            return
        if chat_id != self.owner:
            self.send("This assistant belongs to someone else.", chat_id)
            return

        if text == "/unlink":
            self.send("Unlinked. Start me again at the PC to link a phone.")
            self._save_owner(None)
            return
        if text == "/screen":
            try:
                self.send_screenshot()
            except Exception as e:
                self.send(f"I couldn't take the picture: {e}")
            return
        if text == "/start":
            self.send("I'm here. Text me or send a voice note.")
            return

        if not text and (msg.get("voice") or msg.get("audio")):
            text = self._hear(msg.get("voice") or msg.get("audio"))
            if not text:
                self.send("I couldn't make out that voice note — say it once more?")
                return
        if not text:
            return
        if self._waiting:                 # this is the answer to "shall I?"
            self._answers.put(text)
            return
        threading.Thread(target=self._answer, args=(text,), daemon=True, name="telegram-turn").start()

    def _hear(self, voice: dict) -> str:
        """Transcribe a Telegram voice note."""
        if self.stt is None:
            return ""
        try:
            import httpx
            import librosa
            import soundfile as sf

            path = self._api("getFile", file_id=voice["file_id"])["file_path"]
            raw = httpx.get(f"https://api.telegram.org/file/bot{self.token}/{path}", timeout=60).content
            audio, sr = sf.read(io.BytesIO(raw), dtype="float32")
            if audio.ndim > 1:
                audio = audio.mean(axis=1)
            if sr != 16000:
                audio = librosa.resample(audio, orig_sr=sr, target_sr=16000)
            return self.stt.transcribe(audio).strip()
        except Exception as e:
            print(f"[telegram] voice note failed: {e}")
            return ""

    def _ask(self) -> str:
        """Wait for his yes/no in the chat (used for risky actions)."""
        self._waiting = True
        try:
            return self._answers.get(timeout=CONFIRM_WAIT_SECONDS)
        except queue.Empty:
            return ""
        finally:
            self._waiting = False

    def _answer(self, text: str) -> None:
        from .tools import confirmation

        if not self._busy.acquire(blocking=False):
            self.send("One moment — I'm still on the last thing you asked.")
            return
        try:
            try:
                self._api("sendChatAction", chat_id=self.owner, action="typing")
            except Exception:
                pass
            with confirmation.through(self.send, self._ask):
                reply = self.assistant.handle(text, speak=False, source="phone")
            self.send(reply or "Done.")
        except Exception as e:
            from . import resilience

            resilience.log_error("telegram.answer", e)
            self.send("Something went wrong on my side — try once more?")
        finally:
            self._busy.release()

    # -- the loop --------------------------------------------------------------

    def announce_code(self) -> None:
        if self.owner is None and self.code:
            from . import ui_state

            line = f"To link your phone, send {' '.join(self.code)} to me in Telegram."
            print(f"[telegram] {line}")
            ui_state.set_caption(line)

    def run_forever(self) -> None:
        from . import ui_state

        self.announce_code()
        while ui_state.is_running():
            try:
                updates = self._api("getUpdates", offset=self._offset, timeout=25)   # long poll
                for u in updates:
                    self._offset = max(self._offset, u["update_id"] + 1)
                    try:
                        self.handle_update(u)
                    except Exception as e:
                        from . import resilience

                        resilience.log_error("telegram.update", e)
            except Exception as e:
                print(f"[telegram] connection problem ({type(e).__name__}); retrying.")
                time.sleep(10)

    def start(self) -> threading.Thread:
        t = threading.Thread(target=self.run_forever, daemon=True, name="telegram")
        t.start()
        return t


_bridge: TelegramBridge | None = None


def start(assistant, stt=None) -> TelegramBridge | None:
    """Start the bridge if a bot token is configured."""
    global _bridge
    if not os.environ.get("TELEGRAM_BOT_TOKEN"):
        return None
    _bridge = TelegramBridge(assistant, stt)
    _bridge.start()
    print("[telegram] bridge running" + ("" if _bridge.owner else " — waiting for your phone to link"))
    return _bridge


def send_to_owner(text: str) -> bool:
    if _bridge is None or _bridge.owner is None:
        return False
    _bridge.send(text)
    return True
