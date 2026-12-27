# Humaira — your F.R.I.D.A.Y. for Windows

Humaira is a hands-free AI assistant for Windows 10/11 in the spirit of Tony Stark's FRIDAY.
Say **"Humaira"** (or just talk), and she answers out loud, runs your PC, and runs your day:
apps, files, windows, volume, screen reading, email, WhatsApp, SMS, reminders that speak,
to-dos, a morning briefing, news, weather, and — through PowerShell, Python and visual
screen control — essentially anything the computer can do. A holographic arc-reactor HUD
floats on the desktop and reacts to her voice and yours.

```
Wake word / hotkey → record → transcribe (Groq Whisper, local fallback)
  → brain chain (3× Groq → Cerebras → OpenRouter → Gemini → Claude → local Ollama), tool-calling
      → risky tool? → spoken confirmation, silence = cancel
  → reply spoken sentence-by-sentence in her own voice (local) while her face lip-syncs
```

## Quick start

Requires Python 3.10+ on Windows. Everything is already installed here; for a fresh PC:

```
pip install -r requirements.txt
pip install --no-deps openvoice-cli wavmark     # her cloned voice
```

With an NVIDIA GPU, swap in the CUDA build of torch (the exact command is at the top of
`requirements.txt`): her voice is then synthesized on the GPU and the offline speech
recognition runs there too. Without one, everything runs on the CPU.

Put your keys in `.env` (copy `.env.example`), then double-click **`Humaira.bat`**, or:

```
python -m humaira.main                        # text mode (type to her)
python -m humaira.main --mode push_to_talk    # press Enter, then speak
python -m humaira.main --mode wake_word       # hands-free ("Humaira ...") — default
python -m humaira.main --say "Hello boss."    # test the voice
python scripts/install_startup.py             # start silently at every login
python -m unittest discover tests             # run the tests
```

Try: *"Humaira, what's on my screen?"*, *"remind me to call Ammi at 5"*, *"good morning"*,
*"open WhatsApp"*, *"switch to Chrome"*, *"how much disk space is left"*, *"play Saiyara on
YouTube"*, *"text +91… that I'm on my way"*, *"install VLC"*, *"go to sleep for an hour"*.

### Hotkeys (work from any app)

| keys | action |
|---|---|
| **Ctrl+Alt+H** | talk now (skips the wake word; also un-mutes) |
| **Ctrl+Alt+M** | mute / unmute listening (e.g. during a call) |
| buttons on her window | **Stop talking** (cuts her off mid-sentence) · **Mute** / Unmute · **Close** |
| right-click her window | mute / unmute · **Esc** closes her · drag to move |

## What she can do

- **PC control** — open any installed app or settings page by name, install apps (winget),
  switch/minimize/maximize windows, show desktop, volume, brightness, mute, screenshots,
  lock, sleep, restart, shutdown (confirmed), clipboard, media keys, type text and hotkeys.
- **Files** — open, list, find by name across your folders, read text files, write/append
  files ("write a shopping list on my desktop"), delete (confirmed, home folder only).
- **Eyes** — `look_at_screen` reads or describes whatever is on screen (errors, articles,
  photos); `control_computer` looks and clicks its way through any app when nothing else fits.
- **Universal** — `run_powershell` and `run_python`. Read-only commands run instantly;
  anything that changes the system is spoken back and needs a "yes".
- **Your day** — spoken **reminders/timers/alarms** ("at 5pm", "tomorrow 9am", "every
  weekday") that survive restarts and pop on screen; **to-do list**; **daily briefing**
  (time, weather, battery, today's reminders, open to-dos, unread email, headlines); news.
- **People** — send email (Brevo SMTP) or open a Gmail draft, read/search the inbox (IMAP),
  WhatsApp messages (WhatsApp Web, pre-typed), SMS via Brevo or MSG91, calendar events.
- **Knowledge** — web search, read a web page, weather, Wikipedia, news — all free.
- **Memory & personality** — she remembers lasting facts about you (`humaira_memory.json`)
  and talks like a real person with feelings of her own: warm, present, funny, honest, and on
  your side — with FRIDAY's speed when there's work to do. Fluent in English and Hindi
  (replies in Devanagari Hindi or Hinglish when you speak that way). The persona lives in
  `SYSTEM_PROMPT` in `humaira/main.py`; `app.user_name` is how she addresses you.

Every capability is one decorated function in `humaira/tools/` — add a function, get a new
voice command (see *Adding a new capability*).

## Feelings

Every reply starts with how she feels — one of happy, loving, playful, excited, proud, shy, calm,
curious, thoughtful, concerned, sad, missing. The tag is never spoken or shown as text: it changes
her face (smile, brows, blush) as she starts to speak. The persona in `SYSTEM_PROMPT`
(`humaira/main.py`) makes her his partner, with feelings of her own, and keeps her honest if he
sincerely asks whether she is real.

Her voice follows the feeling too: tender and sad lines are a little slower and lower, happy and
playful ones quicker and brighter.

## Her diary (memory that feels like memory)

Three layers: `humaira_memory.json` holds lasting facts; `humaira_journal.jsonl` the last few
exchanges; and `humaira_diary.jsonl` is her diary. Every few exchanges, and when she closes, she
writes up to three lines herself — what you told her that matters, how you seemed, what to ask you
next time. On every turn the latest lines, plus older ones related to what you just said, are put
back in front of her, so she can pick a thread up weeks later.

## Things she does by herself

*"Every morning at 8 check my internet speed and tell me"*, *"at 11pm close Chrome"*: she schedules
these for herself (`schedule_task`) and carries them out at that time with her tools, then tells
you — and messages your phone if it is linked. They are stored with your reminders.

## Your phone (Telegram)

Text her or send a voice note from anywhere; she answers in the chat and does the work on the PC.
Create a bot with @BotFather in Telegram, put its token in `.env` as `TELEGRAM_BOT_TOKEN`, start
her, and send the six-digit code she shows to the bot once. Only that phone is obeyed. Risky
actions ask "shall I?" in the chat and need a clear yes. `/screen` sends a picture of the screen,
`/unlink` forgets the phone.

## Skills

A skill is know-how written down for her: `skills/<name>/SKILL.md`, a two-line header (name,
description) and numbered steps. She always knows the names; she reads the steps (`use_skill`) at
the moment a request matches. Four come with her — `research-a-topic`, `pc-health-check`,
`tidy-a-folder`, `write-a-document` — and she writes new ones herself (`save_skill`) when you teach
her: *"Humaira, from now on when I say good night, close Chrome, lower the volume and tell me
tomorrow's reminders."* You can also add or edit the files by hand.

## Seeing and using the screen

`look_at_screen` and `control_computer` use a chain of vision models (Groq Qwen → Gemini → a local
Ollama model). For clicking she does not guess positions from the picture: she reads the real
buttons, fields, links and menu items of the active window from Windows UI Automation and picks one
by number, which is exact. Pixel coordinates are only the fallback for windows that expose nothing
(some games). Saying "Humaira" or pressing **Stop talking** halts a screen task between steps.

## Brains (and why there are so many)

Free LLM tiers are per model and per minute, and the tool list is resent on every request.
Humaira therefore keeps a **chain** (`llm.brains` in `config.yaml`) and hops the instant one
is rate-limited, parking it until the provider says it resets:

| brain | cost | notes |
|---|---|---|
| `groq-primary` gpt-oss-120b | free | **first** — answers in about half a second; 200k tokens/day, 8k/min |
| `groq-oss-20b`, `groq-qwen` | free | same key, **separate** quotas |
| `groq-backup` | free | second Groq account (`GROQ_API_KEY_2`) |
| `cerebras-free` | free | ~1M tokens/day — add `CEREBRAS_API_KEY` |
| `openrouter-free` | free | add `OPENROUTER_API_KEY` |
| `gemini` gemini-3.5-flash-lite | free tier / paid | 1–4 s. The full `gemini-3.5-flash` took 30–50 s per reply on the current key, so the lite model is used; with a key from a billed Google Cloud project, try the full model again |
| `anthropic-backup` | paid | Claude (`ANTHROPIC_API_KEY`): streams sentence-by-sentence, prompt-cached, `effort: low` for quick spoken replies; built-in web search |
| `local-ollama` | free, offline | needs Ollama running with a model pulled (`ollama pull llama3.2:3b`); auto-picks the best installed model |

Brains without a key are skipped silently. Reorder the list to change priority: the fast free
brains come first, the paid one last. With no network the chain gives up on a brain in 8
seconds instead of waiting out the full reply timeout. A brain that keeps failing (rate
limit, out of quota) is parked for longer each time — 1 min, 2, 4 … up to 6 h — so a tired
brain never costs a slow wasted request on every turn; one success resets it. **Tool routing**
(`llm.tool_routing: auto`) sends each request only the tools relevant to what you said, plus a
core set that always includes PowerShell/Python/screen control, so requests stay small and fast.
(The Claude brain instead sends every tool with compact schemas and caches them server-side, so
each turn after the first reads them from cache.) Every turn prints a `[timing]` line — how
long the brain took and when she started speaking — so slowness is easy to pin down.

## Keys and accounts (`.env`)

| key | what for | where |
|---|---|---|
| `GEMINI_API_KEY` | Gemini brain | aistudio.google.com/apikey (a project with billing is faster) |
| `GROQ_API_KEY` (+`_2`) | the main free brains + cloud Whisper STT + screen vision | console.groq.com/keys |
| `CEREBRAS_API_KEY`, `OPENROUTER_API_KEY` | optional free brains | cloud.cerebras.ai · openrouter.ai/keys |
| `SMTP_PASSWORD` | sending email (Brevo SMTP key) | Brevo → SMTP & API → SMTP |
| `EMAIL_PASSWORD` | reading Gmail (app password) | Google Account → Security → App passwords |
| `BREVO_API_KEY` | SMS via Brevo (v3 API key + SMS credits) | Brevo → SMTP & API → API Keys |
| `MSG91_AUTHKEY` | SMS via MSG91 (India; needs a DLT template id) | msg91.com → Authkey |

Set `app.city` in `config.yaml` for weather in the briefing, and `sms.provider` to `brevo` or
`msg91`.

## Her face, and feeling like she's there

`humaira/ui.py` draws a see-through hologram (pure black is keyed out) with **her animated
face** (`humaira/avatar.py`) in the centre of soft reactor rings:

- **Eye contact and mirroring** — through the webcam (`humaira/eyes.py`, mediapipe face mesh;
  the camera is only on while the window is open) her irises follow your face, her head turns,
  nods, tilts and leans with yours, and your smile, raised or furrowed brows, blinks and open
  mouth show on her face (`avatar.mirror_head`, `avatar.mirror_expressions`,
  `avatar.mirror_strength`). Without a camera she follows your cursor. Natural micro-glances,
  blinks and breathing on top.
- **Lip-sync** — the mouth shape comes from the exact phonemes the voice is saying (visemes
  A/E/O/U, closed lips for M/B/P, teeth for S/F…) and its openness from the live audio level.
- **Expressions** — soft smile when ready, brows up and eyes wide while listening, eyes up
  while thinking, eyes closed when muted.
- **Companion style** (default `ui.style: companion`) shows human words ("listening…",
  "hmm…") and three quiet status dots instead of system readouts; `ui.style: hud` brings back
  the full FRIDAY telemetry (brain, CPU/RAM, battery, labels).
- The rings breathe cyan when ready, brighten while listening, turn violet while thinking,
  gold while speaking, red when muted; 64 audio bars react to the mic and to her voice.

**Smoothness**: 60 fps, all motion time-based; every frame is drawn at 2x and downsampled
(antialiased rings, text and face); the window is a true per-pixel-alpha layered window
(translucent glass, soft edges, click-through outside the panel). If a PC can't keep up, it
steps down by itself: 2x → 1.5x → 1x, then 45 → 30 fps (`ui.fps`, `ui.supersample`,
`ui.compositing`). Set `HUMAIRA_UI_DEBUG=1` to print frame times.

Presence beyond the picture: she **composes her own greeting** when she comes online
(`app.smart_greeting`), **remembers the last conversation across restarts**
(`humaira_journal.jsonl`, `app.remember_conversation`), and, if you've gone quiet for a while
during the day, says **one gentle line** on her own (`app.check_in_minutes`, 0 = never).
Colours (skin, hair, eyes, lips, shirt) and a cyan `holographic` look are in the `avatar:`
block of `config.yaml`. Drag the window anywhere; `ui.transparent: false` gives a solid window.

## Voice

- **Her voice** (`tts.provider: kokoro_clone`, default): Kokoro speaks the words, then a local
  OpenVoice tone-colour converter re-voices every sentence into the timbre of
  `assets/voice3.wav` (the only clip used). Fully offline and private. Speech goes through a
  two-stage pipeline (one thread synthesizes, one plays): while a sentence is being heard the
  next one is already being made, so a multi-sentence reply flows without the ~2 s pause per
  sentence a CPU needs to synthesize and convert. Embeddings are cached in
  `assets/models/humaira_voice_se.pt` (delete it if you change the clip).
  `tts.clone_strength` (0.2 subtle … 0.5 strong).
- **Her voice, cloud** (`tts.provider: elevenlabs`): faster and richer. Put
  `ELEVENLABS_API_KEY` in `.env`, run `python scripts/clone_voice_elevenlabs.py` (uploads
  `voice3.wav`, fills `tts.elevenlabs_voice_id`, switches the provider). Hindi + English.
- **Speech-to-text**: Groq `whisper-large-v3-turbo` (fast, accurate, free), falling back to
  local faster-whisper if the cloud is unavailable. Silero neural VAD decides when you're done.
- **Stock voice**: Kokoro-82M, local and natural, English + Hindi (Devanagari replies
  automatically use the Hindi voice). Fallbacks: edge-tts (online) → pyttsx3 (offline).
- **Barge-in**: say "stop Humaira" while she's talking or thinking.

**Wake word**: she listens with the same Whisper model that transcribes your commands — the
only engine that reliably recognises the name "Humaira". With `wake_word.require_wake: false`
she acts on any clear command; set it `true` if people talk near the PC.

**No microphone?** She says so once, keeps looking, and picks a microphone up the moment
it is plugged in — no restart needed.

## Reliability

- **Audio device locking** (`humaira/audio_io.py`): only one recorder at a time, stream
  open/close serialized, all playback through one output path — this removed the native
  heap-corruption / access-violation crashes (exit codes `3221226356`, `3221225477`).
- **Watchdog** (`humaira/supervisor.py`, used by `Humaira.bat`): relaunches her on any
  unexpected exit with backoff. Create a `humaira.stop` file to prevent relaunch.
- **Loop guards, health check, auto-tune**: a failure in any turn is logged
  (`humaira_crash.log`) and she keeps listening; startup prints what's OK/degraded; settings
  adapt to CPU/GPU/RAM and installed Ollama models. If the GPU can't be used for offline
  speech recognition (missing CUDA libraries), it drops to the CPU by itself.
- **No console** (start-at-login): output goes to `humaira_run.log`.

## Safety model

1. **Confirmation gate** — risky tools call `confirm_action()`, which speaks what's about to
   happen and waits for a spoken/typed yes (English or Hindi). Silence or anything unclear
   cancels.
2. **Denylist** — tool names in `safety.denied_tools` are refused before execution.
3. **Standard user** — she never self-elevates; `delete_file`/`write_text_file` stay inside
   your home folder.

## Adding a new capability

```python
from .registry import humaira_tool

@humaira_tool()                      # or @humaira_tool(is_risky=True)
def my_new_tool(some_arg: str) -> str:
    """One-line description the model uses to decide when to call this.

    Args:
        some_arg: What this argument means.
    """
    return "What happened, in plain language."
```

Import the module in `registry.all_tools`, and (if it should only appear for certain
requests) add its name to a group in `humaira/tools/routing.py`; otherwise put it in `CORE`.

## Files she keeps

`humaira_memory.json` (facts about you) · `humaira_journal.jsonl` (recent conversations) ·
`humaira_reminders.json` · `humaira_todos.json` · `humaira_notes.json` · `humaira_run.log` ·
`humaira_crash.log` — all git-ignored.

## Project layout

```
humaira/main.py            entry point, persona (SYSTEM_PROMPT), the listen → think → speak loop
humaira/supervisor.py      watchdog that relaunches her (used by Humaira.bat)
humaira/llm/               brain chain (chain.py) and the providers it is built from
humaira/tools/             every capability, one decorated function each; routing.py picks per turn
humaira/stt.py  vad.py  wake_word.py  audio_io.py  interrupt.py     ears
humaira/tts.py             her voice (Kokoro + OpenVoice timbre, ElevenLabs, fallbacks)
humaira/ui.py  avatar.py  eyes.py  ui_state.py                      her window and face
humaira/autotune.py  healthcheck.py  resilience.py                  adapting and staying up
scripts/                   install_startup.py, clone_voice_elevenlabs.py
tests/                     unit tests for the pure logic
assets/voice3.wav          her voice — the clip the cloned voice is built from
```
