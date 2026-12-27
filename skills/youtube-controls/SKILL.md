---
name: youtube-controls
description: Control a YouTube video that is already playing - full screen, pause, forward, rewind, quality, subtitles, autoplay, theatre mode, speed.
---

Use the `youtube_control` tool. It presses YouTube's own buttons, so it is instant and exact.
Never use `control_computer` for a YouTube video.

1. Pick the action: fullscreen, exit_fullscreen, theater, pause, play, mute, unmute, forward, rewind, next,
   previous, captions_on, captions_off, autoplay_on, autoplay_off, quality, speed, restart.
2. Give the value when it needs one: seconds for forward/rewind ("30"), the quality ("1080p", "720p", "Auto"),
   or the speed ("1.5", "Normal").
3. Several things asked at once ("full screen and 1080p") means one call for each.
4. Tell him what the tool said in a few words. If it says something is not available, tell him that honestly.
5. To play a different song or video, use `play_on_youtube` instead.
