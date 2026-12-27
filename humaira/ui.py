"""Humaira's on-screen presence — a translucent holographic window.

Smoothness is the point of this renderer:
  * 60 fps target, all motion time-based (frame drops never change speed);
  * everything is drawn at 2× and downsampled, so rings, arcs, text and her
    face are antialiased (no jagged edges);
  * a real per-pixel-alpha layered window (UpdateLayeredWindow): soft glass
    panel, glow that fades out, smooth rounded corners, clicks pass through
    the transparent parts. Falls back to a colour-keyed window if the OS
    refuses;
  * adaptive quality: if a machine can't keep up, supersampling drops to 1×
    and then the frame rate steps down, instead of stuttering.

Two looks (ui.style): companion (her face, human words, quiet dots — default)
and hud (full F.R.I.D.A.Y. readout with brain/CPU/RAM telemetry).

Controls: drag to move, right-click to mute/unmute, Esc to close.
Runs on the MAIN thread; the assistant runs on a background thread and updates
humaira.ui_state.
"""

from __future__ import annotations

import math
import os
import time

import numpy as np

from . import ui_state

# --- palette ------------------------------------------------------------------
_PANEL = (7, 11, 18)
_PANEL_EDGE = (36, 84, 128)
_TEXT = (168, 214, 240)
_TEXT_DIM = (96, 132, 160)
_GREEN = (0, 230, 130)
_AMBER = (255, 190, 60)
_RED = (255, 70, 70)

# state -> (primary, deep, ring speed multiplier)
_STYLE = {
    "idle":      ((70, 200, 255),  (12, 48, 96),   1.0),
    "listening": ((120, 240, 255), (16, 84, 128),  1.6),
    "thinking":  ((190, 120, 255), (56, 20, 110),  3.2),
    "speaking":  ((255, 200, 80),  (120, 60, 12),  2.0),
    "paused":    ((255, 90, 90),   (80, 18, 18),   0.4),
}
_LABEL_HUD = {"idle": "READY", "listening": "LISTENING", "thinking": "PROCESSING",
              "speaking": "SPEAKING", "paused": "MUTED"}
_LABEL_SOFT = {"idle": "", "listening": "listening…", "thinking": "hmm…",
               "speaking": "", "paused": "resting — muted"}


def _brightness(state: str, t: float, level: float) -> float:
    if state == "speaking":
        return 0.70 + 0.30 * level + 0.08 * math.sin(t * 7.0)
    if state == "listening":
        return 0.80 + 0.20 * level + 0.06 * math.sin(t * 3.0)
    if state == "thinking":
        return 0.78 + 0.18 * math.sin(t * 5.0)
    if state == "paused":
        return 0.45 + 0.08 * math.sin(t * 1.5)
    return 0.62 + 0.14 * math.sin(t * 1.3)  # idle breathe


def _ease_out(x: float) -> float:
    x = max(0.0, min(1.0, x))
    return 1 - (1 - x) ** 3


# --- the reactor core (numpy, computed small and upscaled: it's a soft glow) ---

class ArcCore:
    def __init__(self, diameter: int):
        self.d = max(16, diameter)
        lin = np.linspace(-1.0, 1.0, self.d)
        self.X, self.Y = np.meshgrid(lin, lin, indexing="ij")
        self.R = np.sqrt(self.X**2 + self.Y**2)
        self.A = np.arctan2(self.Y, self.X)
        self.mask = self.R <= 1.0
        self.glow = np.clip(1.0 - self.R, 0.0, 1.0) ** 1.7
        self.core = np.exp(-(self.R / 0.22) ** 2)
        self.ringmask = np.exp(-((self.R - 0.62) / 0.05) ** 2)

    def surface(self, t: float, prim, deep, bright: float, level: float, halo: bool):
        import pygame

        R, A = self.R, self.A
        ripple = 0.5 + 0.5 * np.sin(R * 14.0 - t * 4.0)
        swirl = 0.5 + 0.5 * np.sin(A * 3.0 + R * 6.0 + t * 1.6)
        v = np.clip(0.55 * ripple + 0.45 * swirl, 0.0, 1.0)
        p, d = np.array(prim, float), np.array(deep, float)
        col = d[None, None, :] + (p - d)[None, None, :] * v[..., None]
        bright = bright * (0.55 if halo else 1.0)
        col *= (self.glow * bright)[..., None]
        if not halo:
            hot = (self.core * (0.9 + 0.5 * level) + self.ringmask * 0.6) * bright
            col += 255.0 * hot[..., None] * 0.55
        col[~self.mask] = 0
        return pygame.surfarray.make_surface(np.clip(col, 0, 255).astype(np.uint8))


# --- win32: layered (per-pixel alpha) window --------------------------------------

def _win32():
    import ctypes
    import ctypes.wintypes  # noqa: F401

    return ctypes


class _Layered:
    """Pushes an RGBA frame to the window with UpdateLayeredWindow. Everything
    with alpha 0 is see-through AND click-through."""

    def __init__(self, hwnd: int, w: int, h: int):
        import ctypes
        from ctypes import wintypes as wt

        self.ctypes = ctypes
        self.hwnd, self.w, self.h = hwnd, w, h
        user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
        self.user32, self.gdi32 = user32, gdi32
        for fn, res, args in (
            (user32.GetDC, ctypes.c_void_p, [ctypes.c_void_p]),
            (user32.ReleaseDC, ctypes.c_int, [ctypes.c_void_p, ctypes.c_void_p]),
            (gdi32.CreateCompatibleDC, ctypes.c_void_p, [ctypes.c_void_p]),
            (gdi32.SelectObject, ctypes.c_void_p, [ctypes.c_void_p, ctypes.c_void_p]),
            (gdi32.DeleteObject, ctypes.c_int, [ctypes.c_void_p]),
            (gdi32.DeleteDC, ctypes.c_int, [ctypes.c_void_p]),
            (user32.GetWindowLongW, ctypes.c_long, [ctypes.c_void_p, ctypes.c_int]),
            (user32.SetWindowLongW, ctypes.c_long, [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]),
        ):
            fn.restype, fn.argtypes = res, args

        class BITMAPINFOHEADER(ctypes.Structure):
            _fields_ = [("biSize", wt.DWORD), ("biWidth", wt.LONG), ("biHeight", wt.LONG),
                        ("biPlanes", wt.WORD), ("biBitCount", wt.WORD), ("biCompression", wt.DWORD),
                        ("biSizeImage", wt.DWORD), ("biXPelsPerMeter", wt.LONG), ("biYPelsPerMeter", wt.LONG),
                        ("biClrUsed", wt.DWORD), ("biClrImportant", wt.DWORD)]

        class BITMAPINFO(ctypes.Structure):
            _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wt.DWORD * 3)]

        class BLENDFUNCTION(ctypes.Structure):
            _fields_ = [("BlendOp", ctypes.c_ubyte), ("BlendFlags", ctypes.c_ubyte),
                        ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte)]

        gdi32.CreateDIBSection.restype = ctypes.c_void_p
        gdi32.CreateDIBSection.argtypes = [ctypes.c_void_p, ctypes.POINTER(BITMAPINFO), wt.UINT,
                                           ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p, wt.DWORD]
        user32.UpdateLayeredWindow.restype = wt.BOOL
        user32.UpdateLayeredWindow.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(wt.POINT),
                                               ctypes.POINTER(wt.SIZE), ctypes.c_void_p, ctypes.POINTER(wt.POINT),
                                               wt.COLORREF, ctypes.POINTER(BLENDFUNCTION), wt.DWORD]
        GWL_EXSTYLE, WS_EX_LAYERED = -20, 0x80000
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_LAYERED)

        bmi = BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h          # top-down
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0      # BI_RGB
        self.screen_dc = user32.GetDC(None)
        self.mem_dc = gdi32.CreateCompatibleDC(self.screen_dc)
        self.bits = ctypes.c_void_p()
        self.bitmap = gdi32.CreateDIBSection(self.screen_dc, ctypes.byref(bmi), 0, ctypes.byref(self.bits), None, 0)
        if not self.bitmap or not self.bits:
            raise OSError("CreateDIBSection failed")
        self.old = gdi32.SelectObject(self.mem_dc, self.bitmap)
        self.size = wt.SIZE(w, h)
        self.src = wt.POINT(0, 0)
        self.blend = BLENDFUNCTION(0, 0, 255, 1)   # AC_SRC_OVER, AC_SRC_ALPHA
        self.ULW_ALPHA = 2

    def present(self, frame) -> None:
        """frame: pygame SRCALPHA surface of exactly (w, h)."""
        import pygame

        # premul_alpha is SIMD-accelerated in pygame (>= 2.1.3); a numpy
        # premultiply costs ~15 ms per frame, this costs well under 1 ms.
        pm = frame.premul_alpha() if hasattr(frame, "premul_alpha") else frame
        raw = pygame.image.tobytes(pm, "BGRA")
        self.ctypes.memmove(self.bits, raw, len(raw))
        ok = self.user32.UpdateLayeredWindow(self.hwnd, self.screen_dc, None, self.ctypes.byref(self.size),
                                             self.mem_dc, self.ctypes.byref(self.src), 0,
                                             self.ctypes.byref(self.blend), self.ULW_ALPHA)
        if not ok:
            raise OSError("UpdateLayeredWindow failed")

    def close(self) -> None:
        try:
            self.gdi32.SelectObject(self.mem_dc, self.old)
            self.gdi32.DeleteObject(self.bitmap)
            self.gdi32.DeleteDC(self.mem_dc)
            self.user32.ReleaseDC(None, self.screen_dc)
        except Exception:
            pass


def _set_always_on_top(hwnd) -> None:
    try:
        _win32().windll.user32.SetWindowPos(hwnd, -1, 0, 0, 0, 0, 0x0001 | 0x0002)
    except Exception:
        pass


def _make_colorkey(hwnd) -> bool:
    """Fallback: key out pure black (hard edges, but works everywhere)."""
    try:
        ctypes = _win32()
        user32 = ctypes.windll.user32
        style = user32.GetWindowLongW(hwnd, -20)
        user32.SetWindowLongW(hwnd, -20, style | 0x80000)
        return bool(user32.SetLayeredWindowAttributes(hwnd, 0x000000, 0, 0x1))
    except Exception:
        return False


def _move_window(hwnd, x: int, y: int) -> None:
    try:
        _win32().windll.user32.SetWindowPos(hwnd, 0, int(x), int(y), 0, 0, 0x0001 | 0x0004)
    except Exception:
        pass


def _cursor_pos():
    ctypes = _win32()
    pt = ctypes.wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _window_rect(hwnd):
    ctypes = _win32()
    rect = ctypes.wintypes.RECT()
    ctypes.windll.user32.GetWindowRect(hwnd, ctypes.byref(rect))
    return rect.left, rect.top


def _screen_size():
    try:
        u = _win32().windll.user32
        return u.GetSystemMetrics(0), u.GetSystemMetrics(1)
    except Exception:
        return 1920, 1080


# --- drawing helpers -------------------------------------------------------------

def _pol(cx, cy, r, deg):
    a = math.radians(deg)
    return (cx + r * math.cos(a), cy + r * math.sin(a))


def _arc(pygame, surf, color, cx, cy, r, start_deg, span_deg, width):
    """A thick arc as ONE filled polygon (outer edge + inner edge back)."""
    steps = max(6, int(span_deg / 3))
    ro, ri = r + width / 2.0, max(1.0, r - width / 2.0)
    pts = [_pol(cx, cy, ro, start_deg + span_deg * i / steps) for i in range(steps + 1)]
    pts += [_pol(cx, cy, ri, start_deg + span_deg * (steps - i) / steps) for i in range(steps + 1)]
    pygame.draw.polygon(surf, color, pts)


def _dim(color, f):
    return tuple(max(1, min(255, int(c * f))) for c in color)


def _wrap(text: str, font, max_w: int, max_lines: int = 3) -> list[str]:
    words = text.split()
    lines, cur = [], ""
    for w in words:
        trial = (cur + " " + w).strip()
        if font.size(trial)[0] <= max_w:
            cur = trial
        else:
            if cur:
                lines.append(cur)
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        lines[-1] = lines[-1][: max(0, len(lines[-1]) - 1)] + "…"
    return lines


def _dot(pygame, surf, center, color, S, active=False):
    x, y = int(center[0]), int(center[1])
    pygame.draw.circle(surf, _dim(color, 0.35), (x, y), int((8 if active else 6) * S))
    pygame.draw.circle(surf, color, (x, y), int(3 * S))


def button_rects(W: int, H: int) -> dict[str, tuple[int, int, int, int]]:
    """The buttons along the bottom of her window, in window pixels: stop (cut
    her off mid-sentence), mute (stop listening), full (full screen and back),
    hide (minimise to the taskbar) and close."""
    names = ("stop", "mute", "full", "hide", "close")
    bw, bh, gap = 72, 26, 6
    x0 = (W - (len(names) * bw + (len(names) - 1) * gap)) // 2
    y = H - 74
    return {name: (x0 + i * (bw + gap), y, bw, bh) for i, name in enumerate(names)}


def button_at(W: int, H: int, pos) -> str | None:
    for name, (x, y, w, h) in button_rects(W, H).items():
        if x <= pos[0] < x + w and y <= pos[1] < y + h:
            return name
    return None


def press_button(name: str) -> str:
    """Act on a button. Returns what the window itself must do next: "close",
    "full" (toggle full screen), "hide" (minimise) or "" (nothing)."""
    if name in ("close", "full", "hide"):
        return name
    if name == "mute":
        ui_state.toggle_pause()
    elif name == "stop" and ui_state.snapshot()["state"] in ("thinking", "speaking"):
        from . import audio_io, interrupt

        interrupt.request_cancel()   # the turn in progress ends at once...
        audio_io.stop_playback()     # ...and her voice is cut mid-word
    return ""


class _Telemetry:
    def __init__(self):
        self.cpu = self.ram = 0.0
        self.batt = None
        self._next = 0.0

    def tick(self):
        if time.time() < self._next:
            return
        self._next = time.time() + 2.0
        try:
            import psutil

            self.cpu = psutil.cpu_percent(interval=None)
            self.ram = psutil.virtual_memory().percent
            b = psutil.sensors_battery()
            self.batt = (b.percent, b.power_plugged) if b else None
        except Exception:
            pass


# --- the renderer ------------------------------------------------------------------

class _Renderer:
    """Draws one frame at scale S into an RGBA surface of (W*S, H*S)."""

    def __init__(self, pygame, settings, W, H, S, soft, avatar_on):
        self.pg = pygame
        self.W, self.H, self.S = W, H, S
        self.soft = soft
        size = W
        self.cx, self.cy = int(W * S / 2), int(W * 0.475 * S)   # low enough that the rings clear her name
        self.core_d = int(size * (0.46 if avatar_on else 0.36) * S)
        self.r_core = self.core_d // 2
        self.r1, self.r2, self.r3 = self.r_core + int(12 * S), self.r_core + int(26 * S), self.r_core + int(36 * S)
        self.r_bars = self.r3 + int(8 * S)
        f = pygame.font.SysFont
        self.font_lbl = f("Consolas", int(12 * S))
        self.font_tiny = f("Consolas", int(10 * S))
        self.font_cap = f("Nirmala UI, Segoe UI", int((15 if soft else 14) * S))
        self.font_title = f("Segoe UI Semibold", int(17 * S))
        self.font_soft = f("Nirmala UI, Segoe UI", int(16 * S))
        self.font_name = f("Segoe UI Semibold", int(13 * S))
        self.core = ArcCore(96)   # the glow is a blur anyway: compute small, upscale smoothly
        self.frame = pygame.Surface((int(W * S), int(H * S)), pygame.SRCALPHA)
        self._text_cache: dict = {}
        self._glass1 = None
        self.avatar = None
        if avatar_on:
            from .avatar import make_avatar

            self.avatar = make_avatar(self.r_core - int(2 * S), settings)
        rng = np.random.default_rng(7)
        self.bar_phase = rng.uniform(0, 6.28, 64)
        self.bar_speed = rng.uniform(4.0, 9.0, 64)
        self.telemetry = _Telemetry()
        self._glass = None
        self.fullscreen = False   # only changes the label of the Full/Window button

    def _glass_panel(self):
        """Cached translucent panel with a soft outer glow."""
        if self._glass is not None:
            return self._glass
        pg, S = self.pg, self.S
        W, H = self.frame.get_size()
        g = pg.Surface((W, H), pg.SRCALPHA)
        # outer glow: a few expanding rounded rects with falling alpha
        for i in range(6, 0, -1):
            pad = int(6 * S) - i * int(1.2 * S)
            rect = pg.Rect(pad, pad, W - 2 * pad, H - 2 * pad)
            pg.draw.rect(g, (40, 120, 200, 4 + i * 3), rect, border_radius=int(24 * S))
        panel = pg.Rect(int(6 * S), int(6 * S), W - int(12 * S), H - int(12 * S))
        pg.draw.rect(g, (*_PANEL, 222), panel, border_radius=int(22 * S))
        for gy in range(panel.top + int(12 * S), panel.bottom, int(24 * S)):
            pg.draw.line(g, (14, 22, 34, 255), (panel.left + int(8 * S), gy), (panel.right - int(8 * S), gy), max(1, int(S)))
        self._glass = g
        return g

    def _text(self, font, text, color):
        key = (id(font), text, color)
        surf = self._text_cache.get(key)
        if surf is None:
            if len(self._text_cache) > 256:
                self._text_cache.clear()
            surf = self._text_cache[key] = font.render(text, True, color)
        return surf

    def glass(self):
        """The translucent panel at output size, antialiased (downsampled once)."""
        if self._glass1 is None:
            g = self._glass_panel()
            self._glass1 = self.pg.transform.smoothscale(g, (self.W, self.H)) if self.S != 1 else g.copy()
        return self._glass1

    def draw(self, t, dt, snap, state, level, gaze_target, boot, angle, typed_caption):
        """Draw the dynamic layer (everything but the glass) at S× into self.frame."""
        pg, S = self.pg, self.S
        fr = self.frame
        fr.fill((0, 0, 0, 0))
        W, H = fr.get_size()
        cx, cy = self.cx, self.cy
        soft = self.soft
        prim, deep, _ = _STYLE.get(state, _STYLE["idle"])
        bright = _brightness(state, t, level)
        self.telemetry.tick()

        panel = pg.Rect(int(6 * S), int(6 * S), W - int(12 * S), H - int(12 * S))
        pg.draw.rect(fr, (*_dim(_PANEL_EDGE, 0.6 + 0.4 * boot), 255), panel, width=max(1, int(S)), border_radius=int(22 * S))
        # scan sweep
        sweep_y = panel.top + int((t * 40 * S) % panel.height)
        pg.draw.line(fr, (*_dim(prim, 0.18), 255), (panel.left + int(10 * S), sweep_y), (panel.right - int(10 * S), sweep_y), max(1, int(S)))
        # corner brackets
        L = int(16 * S)
        for (x, y, sx, sy) in ((panel.left + int(8 * S), panel.top + int(8 * S), 1, 1), (panel.right - int(8 * S), panel.top + int(8 * S), -1, 1),
                               (panel.left + int(8 * S), panel.bottom - int(8 * S), 1, -1), (panel.right - int(8 * S), panel.bottom - int(8 * S), -1, -1)):
            pg.draw.line(fr, (*prim, 255), (x, y), (x + sx * L, y), int(2 * S))
            pg.draw.line(fr, (*prim, 255), (x, y), (x, y + sy * L), int(2 * S))

        # header
        name = self._text(self.font_name, "Humaira" if soft else "H U M A I R A", prim)
        fr.blit(name, (cx - name.get_width() // 2, panel.top + int(10 * S)))
        clock_txt = self._text(self.font_tiny, time.strftime("%H:%M"), _TEXT_DIM)
        fr.blit(clock_txt, (panel.right - int(12 * S) - clock_txt.get_width(), panel.top + int(12 * S)))
        if not soft:
            ver = self._text(self.font_tiny, "F.R.I.D.A.Y. class", _TEXT_DIM)
            fr.blit(ver, (panel.left + int(12 * S), panel.top + int(12 * S)))

        # audio bars
        for i in range(64):
            a = 360.0 * i / 64 - 90 + angle * 0.15
            wobble = 0.5 + 0.5 * math.sin(t * self.bar_speed[i] + self.bar_phase[i])
            amp = level * (0.35 + 0.65 * wobble) if state in ("listening", "speaking") else 0.06 * wobble
            ln = (3 + 13 * amp) * boot * S
            pg.draw.line(fr, (*_dim(prim, 0.35 + 0.65 * amp), 255), _pol(cx, cy, self.r_bars, a), _pol(cx, cy, self.r_bars + ln, a), int(2 * S))

        # rings
        rb = boot
        r1, r2, r3 = self.r1, self.r2, self.r3
        lw = max(1, int(S))
        pg.draw.circle(fr, (*_dim(prim, 0.28), 255), (cx, cy), int(r1 * rb), lw)
        for i in range(72):
            a = i * 5 + angle * 0.5
            long = i % 6 == 0
            pg.draw.line(fr, (*_dim(prim, 0.75 if long else 0.45), 255),
                         _pol(cx, cy, (r1 - (5 if long else 2) * S) * rb, a),
                         _pol(cx, cy, (r1 + (4 if long else 2) * S) * rb, a), int((2 if long else 1) * S))
        pg.draw.circle(fr, (*_dim(prim, 0.22), 255), (cx, cy), int(r2 * rb), lw)
        for k in range(3):
            _arc(pg, fr, (*prim, 255), cx, cy, r2 * rb, -angle * 1.2 + k * 120, 70, 3 * S)
        pg.draw.circle(fr, (*_dim(prim, 0.30), 255), (cx, cy), int(r3 * rb), lw)
        for k in range(2):
            _arc(pg, fr, (*prim, 255), cx, cy, r3 * rb, angle * 2.4 + k * 180, 28, 2 * S)
            _arc(pg, fr, (*_dim(prim, 0.5), 255), cx, cy, r3 * rb, angle * 2.4 + k * 180 + 34, 10, 2 * S)
        if state == "thinking":
            for k in range(3):
                sx, sy = _pol(cx, cy, r2 * rb, angle * 3.0 + k * 120)
                pg.draw.circle(fr, (255, 255, 255, 255), (int(sx), int(sy)), int(3 * S))
                pg.draw.circle(fr, (*_dim(prim, 0.6), 255), (int(sx), int(sy)), int(6 * S), max(1, int(S)))
        if state == "paused" and self.avatar is None:
            pg.draw.line(fr, (*_RED, 255), _pol(cx, cy, self.r_core * 0.7, 135), _pol(cx, cy, self.r_core * 0.7, -45), int(4 * S))

        # centre: glow (+ her face)
        glow = self.core.surface(t, prim, deep, bright, level, halo=self.avatar is not None)
        sz = max(2, int(self.core_d * boot))
        glow = pg.transform.smoothscale(glow, (sz, sz))
        fr.blit(glow, (cx - sz // 2, cy - sz // 2), special_flags=pg.BLEND_RGB_ADD)
        if self.avatar is not None:
            face = ui_state.get_face()
            if face and time.time() - face.get("t", 0) > 1.0:
                face = None   # stale: the tracker lost you
            self.avatar.update(dt, t, state, level, ui_state.current_viseme(), gaze_target, face)
            port = self.avatar.render(pg, t, state)
            tilt = self.avatar.tilt(t, state)
            zoom = self.avatar.scale() * max(0.02, boot)
            port = pg.transform.rotozoom(port, tilt, zoom) if abs(zoom - 1.0) > 0.01 else pg.transform.rotate(port, tilt)
            bob = getattr(self.avatar, "bob", None)
            lift = int(bob(t, state) * self.avatar.R) if bob else 0
            fr.blit(port, (cx - port.get_width() // 2, cy - port.get_height() // 2 + lift))

        # state label
        now = time.time()
        if soft:
            label = "" if t < 0.8 else ("here with you" if t < 2.4 else _LABEL_SOFT.get(state, ""))
            if state == "paused" and snap["paused_until"] not in (0.0, float("inf")):
                label = f"resting — back in {max(0, int((snap['paused_until'] - now) // 60))} min"
            ty = cy + self.r_bars + int(16 * S)
            if label:
                title = self._text(self.font_soft, label, _dim(prim, 0.95))
                fr.blit(title, (cx - title.get_width() // 2, ty))
            pg.draw.line(fr, (*_dim(prim, 0.3), 255), (panel.left + int(28 * S), ty + int(26 * S)), (panel.right - int(28 * S), ty + int(26 * S)), max(1, int(S)))
            body_y = ty + int(32 * S)
        else:
            label = "SYSTEMS ONLINE" if t < 2.2 else _LABEL_HUD.get(state, "READY")
            if state == "paused" and snap["paused_until"] not in (0.0, float("inf")):
                label = f"MUTED  {max(0, int((snap['paused_until'] - now) // 60))}m"
            title = self._text(self.font_title, label, prim)
            ty = cy + self.r_bars + int(30 * S)
            fr.blit(title, (cx - title.get_width() // 2, ty))
            pg.draw.line(fr, (*_dim(prim, 0.5), 255), (panel.left + int(24 * S), ty + int(11 * S)), (cx - title.get_width() // 2 - int(10 * S), ty + int(11 * S)), max(1, int(S)))
            pg.draw.line(fr, (*_dim(prim, 0.5), 255), (cx + title.get_width() // 2 + int(10 * S), ty + int(11 * S)), (panel.right - int(24 * S), ty + int(11 * S)), max(1, int(S)))
            body_y = ty + int(30 * S)

        # status / telemetry
        api_col = _GREEN if snap["api_ok"] else _RED
        mic_col = (_RED if state == "paused" else (_GREEN if snap["mic_ok"] else _RED))
        voice_col = _AMBER if state == "speaking" else (_GREEN if snap["tts_ok"] else _RED)
        tm = self.telemetry
        if soft:
            by = panel.bottom - int(16 * S)
            for i, (col, txt, active) in enumerate(((mic_col, "mic", state == "listening"),
                                                    (api_col, "online" if snap["api_ok"] else "offline", False),
                                                    (voice_col, "voice", state == "speaking"))):
                x = panel.left + int(30 * S) + i * int(100 * S)
                _dot(pg, fr, (x, by), col, S, active)
                fr.blit(self._text(self.font_tiny, txt, _TEXT_DIM), (x + int(10 * S), by - int(6 * S)))
            caption_y = body_y
        else:
            sy = body_y
            lx, rx = panel.left + int(18 * S), cx + int(10 * S)
            _dot(pg, fr, (lx, sy + int(6 * S)), mic_col, S, state == "listening")
            fr.blit(self._text(self.font_lbl, "MIC", _TEXT), (lx + int(12 * S), sy))
            _dot(pg, fr, (lx, sy + int(24 * S)), api_col, S)
            fr.blit(self._text(self.font_lbl, "API", _TEXT), (lx + int(12 * S), sy + int(18 * S)))
            _dot(pg, fr, (lx, sy + int(42 * S)), voice_col, S, state == "speaking")
            fr.blit(self._text(self.font_lbl, "VOICE", _TEXT), (lx + int(12 * S), sy + int(36 * S)))
            brain = (snap["brain"] or "—")[:16]
            fr.blit(self._text(self.font_lbl, f"BRAIN {brain}", _TEXT), (rx, sy))
            fr.blit(self._text(self.font_lbl, f"CPU {tm.cpu:3.0f}%  RAM {tm.ram:3.0f}%", _TEXT), (rx, sy + int(18 * S)))
            pw = f"PWR {tm.batt[0]:3.0f}% {'AC' if tm.batt[1] else 'BAT'}" if tm.batt else "PWR  AC"
            fr.blit(self._text(self.font_lbl, pw, _TEXT), (rx, sy + int(36 * S)))
            for j, val in enumerate((tm.cpu, tm.ram)):
                bx, byy = rx, sy + int((58 + j * 7) * S)
                pg.draw.rect(fr, (18, 32, 48, 255), (bx, byy, int(110 * S), int(4 * S)))
                pg.draw.rect(fr, (*_dim(prim, 0.9), 255), (bx, byy, int(110 * S * min(1.0, val / 100)), int(4 * S)))
            caption_y = sy + int(78 * S)

        # caption
        text = typed_caption
        if text:
            if soft and text.startswith("Humaira: "):
                text = text[len("Humaira: "):]
            elif soft and text.startswith("You: "):
                text = "you: " + text[len("You: "):]
            cy2 = caption_y
            if not soft:
                pg.draw.line(fr, (*_dim(prim, 0.35), 255), (panel.left + int(18 * S), cy2 - int(6 * S)), (panel.right - int(18 * S), cy2 - int(6 * S)), max(1, int(S)))
            for line in _wrap(text, self.font_cap, W - int(44 * S), max_lines=4 if soft else 2):
                fr.blit(self._text(self.font_cap, line, (160, 210, 240)), (int(22 * S), cy2))
                cy2 += int(20 * S)
        # buttons: stop talking · mute · close
        busy = state in ("thinking", "speaking")
        for bname, (bx, by_, bw, bh) in button_rects(self.W, self.H).items():
            rect = pg.Rect(int(bx * S), int(by_ * S), int(bw * S), int(bh * S))
            if bname == "stop":
                label, col, lit = "Stop", (_AMBER if busy else _TEXT_DIM), busy
            elif bname == "mute":
                label, col, lit = ("Unmute", _RED, True) if state == "paused" else ("Mute", _TEXT, False)
            elif bname == "full":
                label, col, lit = ("Window" if self.fullscreen else "Full"), _TEXT, self.fullscreen
            elif bname == "hide":
                label, col, lit = "Hide", _TEXT, False
            else:
                label, col, lit = "Close", _TEXT, False
            pg.draw.rect(fr, (*_dim(col, 0.22 if lit else 0.10), 255), rect, border_radius=int(8 * S))
            pg.draw.rect(fr, (*_dim(col, 0.9 if lit else 0.55), 255), rect, width=max(1, int(S)), border_radius=int(8 * S))
            txt = self._text(self.font_lbl, label, col)
            fr.blit(txt, (rect.centerx - txt.get_width() // 2, rect.centery - txt.get_height() // 2))
        if t < 8.0:
            hint = self._text(self.font_tiny, "Ctrl+Alt+H talk · Ctrl+Alt+M mute · F11 full screen", _TEXT_DIM)
            fr.blit(hint, (cx - hint.get_width() // 2, panel.bottom - int((34 if soft else 18) * S)))
        return fr


# --- main loop -------------------------------------------------------------------

def run(settings) -> None:
    import pygame

    style = (settings.get("ui.style") or "companion").lower()
    soft = style != "hud"
    avatar_on = bool(settings.get("avatar.enabled", True))
    size = int(settings.get("ui.size", 420))
    W, H = size, int(size * 1.36)
    cx, cy = W // 2, int(size * 0.475)
    fps = int(settings.get("ui.fps", 60))
    ss_cfg = str(settings.get("ui.supersample", "auto")).lower()
    S = {"1": 1, "1.5": 1.5, "2": 2}.get(ss_cfg, 2)
    compositing = (settings.get("ui.compositing") or "layered").lower()
    debug = bool(os.environ.get("HUMAIRA_UI_DEBUG"))
    snapshot_path = os.environ.get("HUMAIRA_HUD_SNAPSHOT") or None
    snap_every = float(os.environ.get("HUMAIRA_HUD_SNAPSHOT_EVERY") or 0)
    snap_next, snap_n = 2.0, 0

    os.environ.setdefault("SDL_VIDEO_WINDOW_POS", "60,60")
    print("[ui] starting the HUD...", flush=True)
    pygame.display.init()   # not pygame.init(): that would also grab SDL audio
    pygame.font.init()
    screen = pygame.display.set_mode((W, H), pygame.NOFRAME)
    pygame.display.set_caption("Humaira")
    try:
        hwnd = pygame.display.get_wm_info()["window"]
    except Exception:
        hwnd = None
    layered = None
    if hwnd:
        _set_always_on_top(hwnd)
        if compositing == "layered":
            try:
                layered = _Layered(hwnd, W, H)
            except Exception as e:
                print(f"[ui] layered window unavailable ({e}); using colour-key transparency.")
                layered = None
        if layered is None and compositing != "solid":
            _make_colorkey(hwnd)
    print(f"[ui] HUD window up ({W}x{H}, {'layered alpha' if layered else 'colour-key'}, "
          f"{S}x supersampling, {fps} fps target)", flush=True)

    renderer = _Renderer(pygame, settings, W, H, S, soft, avatar_on)
    if avatar_on and renderer.avatar is not None:
        try:
            from . import eyes

            eyes.start(settings)
        except Exception as e:
            print(f"[ui] eye tracking unavailable ({e})")
    clock = pygame.time.Clock()
    start = time.time()
    screen_w, screen_h = _screen_size()

    dragging = False
    drag_cursor0 = (0, 0)
    drag_win0 = (0, 0)
    level = 0.0
    shown_caption, caption_t0 = "", 0.0
    angle = 0.0
    last_t = start
    win_pos = _window_rect(hwnd) if hwnd else (60, 60)
    last_pos_check = 0.0
    # adaptive quality
    ema = 1.0 / fps
    slow_since = None
    fast_since = None
    # quality ladder, best first: (supersample, fps)
    full = [(2, 60), (1.5, 60), (2, 45), (1.5, 45), (1, 60), (1, 45), (1, 30)]
    ladder = [(ss, f) for ss, f in full if f <= fps and (ss_cfg == "auto" or ss <= S)] or [(S, fps)]
    level_i = 0
    S, fps = ladder[0]
    renderer = _Renderer(pygame, settings, W, H, S, soft, avatar_on)
    try:  # give the render thread a little priority over background model work
        import ctypes

        ctypes.windll.kernel32.SetThreadPriority(ctypes.windll.kernel32.GetCurrentThread(), 1)
    except Exception:
        pass
    stats_n, stats_sum, stats_next = 0, 0.0, start + 5.0

    # Full screen: the same panel drawn larger, centred on a dark backdrop that
    # covers the whole screen. `zoom` is how much larger; `ox, oy` where it sits.
    zoom, ox, oy = 1.0, 0, 0
    fullscreen = False
    windowed_pos = win_pos
    windowed_quality = (S, fps)

    def set_fullscreen(on: bool):
        nonlocal fullscreen, zoom, ox, oy, screen, layered, renderer, S, fps, hwnd, windowed_pos, windowed_quality, win_pos
        if on == fullscreen:
            return
        if on:
            windowed_pos = _window_rect(hwnd) if hwnd else windowed_pos
            windowed_quality = (S, fps)
            zoom = max(1.0, min((screen_h - 40) / H, (screen_w - 40) / W))
            size_px, pos = (screen_w, screen_h), (0, 0)
            ox, oy = (screen_w - int(W * zoom)) // 2, (screen_h - int(H * zoom)) // 2
            S = zoom          # draw at exactly the size shown: sharp, and no bigger than 2x was
        else:
            zoom, ox, oy = 1.0, 0, 0
            size_px, pos = (W, H), windowed_pos
            S, fps = windowed_quality
        fullscreen = on
        screen = pygame.display.set_mode(size_px, pygame.NOFRAME)
        try:
            hwnd = pygame.display.get_wm_info()["window"]
        except Exception:
            pass
        if hwnd:
            _move_window(hwnd, pos[0], pos[1])
            _set_always_on_top(hwnd)
            if layered is not None:
                layered.close()
                try:
                    layered = _Layered(hwnd, size_px[0], size_px[1])
                except Exception:
                    layered = None
                    _make_colorkey(hwnd)
        win_pos = pos
        renderer = _Renderer(pygame, settings, W, H, S, soft, avatar_on)
        renderer.fullscreen = on

    def to_panel(pos):
        """Mouse position in the window -> position on her (unzoomed) panel."""
        return (pos[0] - ox) / zoom, (pos[1] - oy) / zoom

    if settings.get("ui.fullscreen", False) or os.environ.get("HUMAIRA_UI_FULLSCREEN"):
        set_fullscreen(True)

    running = True
    while running and ui_state.is_running():
        for event in pygame.event.get():
            if event.type == pygame.QUIT:
                running = False
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_F11:
                set_fullscreen(not fullscreen)
            elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
                if fullscreen:
                    set_fullscreen(False)   # Esc leaves full screen first
                else:
                    running = False
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
                ui_state.toggle_pause()
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and button_at(W, H, to_panel(event.pos)):
                action = press_button(button_at(W, H, to_panel(event.pos)))
                if action == "close":
                    running = False
                elif action == "full":
                    set_fullscreen(not fullscreen)
                elif action == "hide":
                    if fullscreen:
                        set_fullscreen(False)
                    pygame.display.iconify()   # she keeps listening; click her on the taskbar to bring her back
            elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and hwnd and not fullscreen:
                dragging = True
                drag_cursor0 = _cursor_pos()
                drag_win0 = _window_rect(hwnd)
            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                dragging = False
            elif event.type == pygame.MOUSEMOTION and dragging and hwnd:
                cur = _cursor_pos()
                _move_window(hwnd, drag_win0[0] + (cur[0] - drag_cursor0[0]),
                             drag_win0[1] + (cur[1] - drag_cursor0[1]))

        frame_start = time.perf_counter()
        now = time.time()
        dt = min(0.1, now - last_t)
        last_t = now
        t = now - start
        boot = _ease_out(t / 1.6)
        snap = ui_state.snapshot()
        state = "paused" if snap["paused"] else snap["state"]
        _, _, speed = _STYLE.get(state, _STYLE["idle"])
        level = max(snap["level"], level * math.exp(-dt * 9.0))   # time-based decay
        angle += dt * 18.0 * speed

        # gaze: webcam face, else the cursor
        gaze = None
        if renderer.avatar is not None:
            gaze, _src = ui_state.get_gaze()
            if gaze is None:
                try:
                    if now - last_pos_check > 0.5 and hwnd:
                        win_pos = _window_rect(hwnd)
                        last_pos_check = now
                    mx, my = _cursor_pos()
                    gx = (mx - (win_pos[0] + ox + cx * zoom)) / (screen_w * 0.45)
                    gy = (my - (win_pos[1] + oy + cy * zoom)) / (screen_h * 0.45)
                    gaze = (max(-1.0, min(1.0, gx)), max(-1.0, min(1.0, gy)))
                except Exception:
                    gaze = (0.0, 0.0)

        # typewriter caption, time-based (90 chars/s)
        cap = snap["caption"]
        if cap != shown_caption:
            shown_caption, caption_t0 = cap, now
        if not shown_caption:
            typed = ""
        elif snap.get("caption_secs", 0) > 0:      # her speech: written out as she says it
            body = len(shown_caption) - len("Humaira: ")
            typed = shown_caption[: len("Humaira: ") + int(body * min(1.0, (now - caption_t0) / snap["caption_secs"])) + 1]
        else:
            typed = shown_caption[: int((now - caption_t0) * 90) + 1]

        big = renderer.draw(t, dt, snap, state, level, gaze, boot, angle, typed)
        if fullscreen:
            panel = renderer._glass_panel().copy()   # already at the size shown
            panel.blit(big, (0, 0))
            frame = pygame.Surface((screen_w, screen_h), pygame.SRCALPHA)
            frame.fill((6, 9, 16, 238))              # dark backdrop over the desktop
            frame.blit(panel, (ox, oy))
        else:
            frame = renderer.glass().copy()
            frame.blit(pygame.transform.smoothscale(big, (W, H)) if S != 1 else big, (0, 0))

        if layered is not None:
            try:
                layered.present(frame)
            except Exception as e:
                print(f"[ui] layered presentation failed ({e}); switching to colour-key.")
                layered.close()
                layered = None
                _make_colorkey(hwnd)
        if layered is None:
            screen.fill((0, 0, 0))
            screen.blit(frame, (0, 0))
            pygame.display.flip()

        if snap_every > 0 and t >= snap_next:
            try:
                pygame.image.save(frame, f"{snapshot_path or 'hud'}_{snap_n:02d}.png")
            except Exception:
                pass
            snap_n, snap_next = snap_n + 1, snap_next + snap_every
        if snapshot_path and t > 4.0 and snap_every <= 0:
            try:
                pygame.image.save(frame, snapshot_path)
                print(f"[ui] HUD snapshot saved to {snapshot_path}", flush=True)
            except Exception as e:
                print(f"[ui] snapshot failed: {e}", flush=True)
            snapshot_path = None

        # adaptive quality with hysteresis, along a ladder that prefers
        # antialiasing at 60 fps and only steps down while the machine is busy
        # (e.g. while her voice is being generated); it climbs back when free.
        work = time.perf_counter() - frame_start
        ema = ema * 0.9 + work * 0.1
        stats_n, stats_sum = stats_n + 1, stats_sum + work
        budget = 1.0 / fps
        if fullscreen:
            pass   # quality is fixed while full screen
        elif ema > budget * 0.85:
            slow_since = slow_since or now
            fast_since = None
            if now - slow_since > 4.0 and level_i < len(ladder) - 1:
                level_i += 1
                S, fps = ladder[level_i]
                renderer = _Renderer(pygame, settings, W, H, S, soft, avatar_on)
                print(f"[ui] busy — {S}x @ {fps} fps for now")
                ema = min(ema, 1.0 / fps * 0.7)
                slow_since = None
        else:
            slow_since = None
            up = ladder[level_i - 1] if level_i > 0 else None
            if up is not None and ema < (1.0 / up[1]) * 0.7 * (S / up[0]) ** 2:
                fast_since = fast_since or now
                if now - fast_since > 12.0:
                    level_i -= 1
                    S, fps = ladder[level_i]
                    renderer = _Renderer(pygame, settings, W, H, S, soft, avatar_on)
                    print(f"[ui] free again — {S}x @ {fps} fps")
                    fast_since = None
            else:
                fast_since = None
        if debug and now >= stats_next:
            print(f"[ui] avg frame work {1000 * stats_sum / max(1, stats_n):.1f} ms, target {fps} fps, {S}x")
            stats_n, stats_sum, stats_next = 0, 0.0, now + 5.0
        clock.tick(fps)

    ui_state.request_stop()
    if layered is not None:
        layered.close()
    try:
        from . import eyes

        eyes.stop()
    except Exception:
        pass
    try:
        pygame.quit()
    except Exception:
        pass
