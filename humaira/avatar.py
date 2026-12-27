"""Humaira's face — a procedurally drawn animated girl for the HUD.

No image assets: everything is drawn with pygame primitives each frame, so it
scales to any HUD size and any PC. She

  * keeps eye contact — irises follow a gaze target (your face via the webcam,
    or your mouse cursor as a fallback), with natural micro-saccades;
  * blinks, breathes, sways and tilts her head a little;
  * changes expression with her state (soft smile when ready, brows up and
    eyes wide while listening, eyes up while thinking, closed eyes when muted);
  * lip-syncs: mouth shape comes from a viseme timeline derived from the exact
    phonemes the voice is speaking (see tts.py), and mouth openness follows
    the live audio level.

Visemes: rest, A, E, O, U, M (lips closed), F (teeth on lip), L, S (teeth).
"""

from __future__ import annotations

import math
import random

# ---------------------------------------------------------------- visemes ---

# IPA (as produced by Kokoro/misaki) -> viseme
_VISEME_OF = {}
for ch in "aɑɐæʌAɚɝ":
    _VISEME_OF[ch] = "A"
for ch in "eɛɪiIEyː":
    _VISEME_OF[ch] = "E"
for ch in "oɔOɒ":
    _VISEME_OF[ch] = "O"
for ch in "uʊwWQ":
    _VISEME_OF[ch] = "U"
for ch in "mbpᵊ":
    _VISEME_OF[ch] = "M"
for ch in "fv":
    _VISEME_OF[ch] = "F"
for ch in "lɫ":
    _VISEME_OF[ch] = "L"
for ch in "szʃʒtdnθðʧʤɹrkgɡhjŋɾʰʲʔxɣqcɲɳʈɖʂ":
    _VISEME_OF[ch] = "S"
for ch in "əɜ":
    _VISEME_OF[ch] = "E"

# viseme -> (openness 0..1, width factor, roundness 0..1, show_teeth)
_SHAPE = {
    "rest": (0.04, 1.00, 0.0, False),
    "A":    (0.95, 0.92, 0.1, False),
    "E":    (0.45, 1.18, 0.0, True),
    "O":    (0.75, 0.62, 1.0, False),
    "U":    (0.35, 0.50, 1.0, False),
    "M":    (0.00, 0.95, 0.0, False),
    "F":    (0.15, 1.02, 0.0, True),
    "L":    (0.55, 0.85, 0.2, False),
    "S":    (0.25, 1.06, 0.0, True),
}


def phonemes_to_timeline(phonemes: str, duration: float) -> list[tuple[float, str]]:
    """Spread the phoneme string over `duration` seconds and return
    [(start_offset, viseme), ...]. Vowels get more time than consonants."""
    units: list[tuple[str, float]] = []
    for ch in phonemes or "":
        if ch in "ˈˌ":          # stress marks carry no time
            continue
        v = _VISEME_OF.get(ch)
        if v is None:
            v = "rest" if ch in " ,.;:!?—-\n\"'()" else "S"
        weight = 1.6 if v in ("A", "E", "O", "U", "L") else 0.5 if v == "rest" else 1.0
        units.append((v, weight))
    if not units:
        return [(0.0, "A")]
    total = sum(w for _, w in units)
    scale = max(0.05, duration * 0.94) / total  # end a touch early so lips close on time
    out, t = [], 0.0
    for v, w in units:
        out.append((t, v))
        t += w * scale
    return out


# ---------------------------------------------------------------- drawing ----

# feeling -> (how far the upper eyelids come down 0..1, eyebrow tilt: + = inner ends up (worried, tender),
#             - = inner ends down (stern), head tilt in degrees, how lively her head moves 0..2)
EXPRESSIONS = {
    "happy": (0.10, 0.0, 2.0, 1.2), "loving": (0.24, 0.35, 4.0, 0.7), "playful": (0.04, -0.15, -5.0, 1.8),
    "excited": (0.00, 0.10, 0.0, 2.0), "proud": (0.10, -0.10, 2.0, 1.0), "shy": (0.30, 0.30, 7.0, 0.5),
    "calm": (0.14, 0.0, 0.0, 0.5), "curious": (0.00, 0.20, 6.0, 1.0), "thoughtful": (0.16, -0.20, -4.0, 0.4),
    "concerned": (0.06, 0.80, 3.0, 0.6), "sad": (0.32, 1.00, -3.0, 0.3), "missing": (0.28, 0.80, 4.0, 0.3),
}

# feeling -> (smile change, brow change, blush strength). Brows: + raised, - drawn together.
FEELINGS = {
    "happy": (0.35, 0.15, 1.3), "loving": (0.40, 0.10, 2.4), "playful": (0.30, 0.35, 1.5),
    "excited": (0.45, 0.60, 1.6), "proud": (0.30, 0.20, 1.3), "shy": (0.20, -0.05, 2.8),
    "calm": (0.10, 0.00, 1.0), "curious": (0.05, 0.50, 1.0), "thoughtful": (0.00, -0.15, 1.0),
    "concerned": (-0.25, -0.50, 0.8), "sad": (-0.40, -0.25, 0.6), "missing": (-0.15, -0.20, 1.2),
}


def ui_state_feeling() -> str:
    from . import ui_state

    return ui_state.get_feeling()


def _lerp(a, b, f):
    return a + (b - a) * f


def _soft_circle(pygame, surf, center, radius, rgba):
    """A properly alpha-blended filled circle (gfxdraw writes RGBA raw)."""
    r = max(1, int(radius))
    tmp = pygame.Surface((r * 2 + 2, r * 2 + 2), pygame.SRCALPHA)
    pygame.draw.circle(tmp, rgba, (r + 1, r + 1), r)
    surf.blit(tmp, (int(center[0]) - r - 1, int(center[1]) - r - 1))


def _col(c, tint=None, k=1.0):
    if tint is None:
        return tuple(max(0, min(255, int(x * k))) for x in c)
    return tuple(max(0, min(255, int((x * 0.35 + t * 0.65) * k))) for x, t in zip(c, tint))


class Avatar:
    def __init__(self, radius: int, settings=None):
        g = (settings.get if settings else (lambda k, d=None: d))
        self.R = int(radius)
        self.skin = tuple(g("avatar.skin_color", [247, 216, 196]))
        self.hair = tuple(g("avatar.hair_color", [40, 28, 34]))
        self.iris = tuple(g("avatar.eye_color", [64, 138, 128]))
        self.lips = tuple(g("avatar.lip_color", [214, 110, 122]))
        self.shirt = tuple(g("avatar.shirt_color", [28, 64, 96]))
        self.holo = bool(g("avatar.holographic", False))
        self.tint = (90, 200, 255) if self.holo else None
        # animation state
        self.open, self.width, self.round, self.teeth = 0.04, 1.0, 0.0, False
        self.gaze = [0.0, 0.0]
        self.gaze_target = [0.0, 0.0]
        self.next_blink = random.uniform(2.0, 4.0)
        self.blink_t = -1.0
        self.next_saccade = 1.0
        self.saccade = [0.0, 0.0]
        self.brow = 0.0        # -1 furrow .. +1 raised
        self.smile = 0.5
        self.eye_open = 1.0
        self._surf = None
        self._mask = None
        # mirroring the user (from eyes.py face tracking)
        self.mirror_head = bool(g("avatar.mirror_head", True))
        self.mirror_expr = bool(g("avatar.mirror_expressions", True))
        self.mirror_k = float(g("avatar.mirror_strength", 0.8))
        self.head = [0.0, 0.0, 0.0, 0.0]   # yaw, pitch, roll (deg), lean (-1..1)
        self.user_smile = 0.0
        self.blush = 1.0       # cheek colour strength (1 = her usual soft blush)
        self.user_jaw = 0.0
        self.user_pucker = 0.0
        self._blink_base = 0.3
        self._user_blinking = False

    # ---- what the HUD needs for the portrait transform -------------------

    def tilt(self, t: float, state: str) -> float:
        idle = 2.5 * math.sin(t * 0.5) + (3.0 if state == "listening" else 0.0)
        return idle * (0.4 if abs(self.head[2]) > 1 else 1.0) + self.head[2]

    def scale(self) -> float:
        return 1.0 + 0.07 * self.head[3]

    # ---- per-frame update -------------------------------------------------

    def _mirror(self, dt: float, face: dict | None, state: str) -> None:
        """Follow the user's head and expressions (smoothed, scaled, clamped)."""
        km = self.mirror_k
        hk = min(1.0, dt * 6.0)
        if face and self.mirror_head:
            yaw = max(-35.0, min(35.0, float(face.get("yaw", 0.0)))) * km
            pitch = max(-25.0, min(25.0, float(face.get("pitch", 0.0)))) * km
            roll = max(-30.0, min(30.0, float(face.get("roll", 0.0)))) * km * 0.8
            # lean in / back: face size relative to a typical 0.28 of frame width
            lean = max(-1.0, min(1.0, (float(face.get("size", 0.28)) - 0.28) * 5.0)) * km
        else:
            yaw = pitch = roll = lean = 0.0
        self.head[0] = _lerp(self.head[0], yaw, hk)
        self.head[1] = _lerp(self.head[1], pitch, hk)
        self.head[2] = _lerp(self.head[2], roll, hk)
        self.head[3] = _lerp(self.head[3], lean, hk * 0.5)

        ek = min(1.0, dt * 8.0)
        if face and self.mirror_expr and "smile" in face:
            self.user_smile = _lerp(self.user_smile, float(face.get("smile", 0.0)) * km, ek)
            self.user_jaw = _lerp(self.user_jaw, float(face.get("jaw_open", 0.0)) * km, ek)
            self.user_pucker = _lerp(self.user_pucker, float(face.get("pucker", 0.0)) * km, ek)
            # blinks: compare with a slow baseline (glasses / camera angle bias the raw value)
            b = (float(face.get("blink_l", 0.0)) + float(face.get("blink_r", 0.0))) / 2
            self._blink_base = _lerp(self._blink_base, b, min(1.0, dt * 0.4))
            blinking = b - self._blink_base > 0.3 or b > 0.75
            if blinking and not self._user_blinking and self.blink_t < 0 and state != "paused":
                self.blink_t = -2.0   # marker: start a blink on this frame (see update)
            self._user_blinking = blinking
        else:
            self.user_smile = _lerp(self.user_smile, 0.0, ek)
            self.user_jaw = _lerp(self.user_jaw, 0.0, ek)
            self.user_pucker = _lerp(self.user_pucker, 0.0, ek)

    def update(self, dt: float, t: float, state: str, level: float, viseme: str,
               gaze_target: tuple[float, float] | None, face: dict | None = None) -> None:
        self._mirror(dt, face, state)
        if self.blink_t == -2.0:   # a mirrored blink was requested
            self.blink_t = t
            self.next_blink = t + random.uniform(2.5, 6.0)

        # mouth: viseme shape × audio level
        o, w, r, teeth = _SHAPE.get(viseme, _SHAPE["rest"])
        if state == "speaking":
            o = o * (0.45 + 0.55 * min(1.0, level * 1.4))
        elif state == "paused":
            o, w, r, teeth = 0.0, 0.95, 0.0, False
        else:
            # idle: mirror the user's mouth a little (open in surprise, pucker)
            o = 0.04 + 0.6 * max(0.0, self.user_jaw - 0.12)
            if self.user_pucker > 0.35:
                w, r = 0.6, 1.0
                o = max(o, 0.25)
        k = min(1.0, dt * 22.0)
        self.open = _lerp(self.open, o, k)
        self.width = _lerp(self.width, w, k)
        self.round = _lerp(self.round, r, k)
        self.teeth = teeth and o > 0.12

        # expression: her own mood by state, plus yours mirrored on top
        target_brow = {"listening": 0.8, "thinking": -0.35, "speaking": 0.25, "paused": -0.1}.get(state, 0.0)
        target_smile = {"listening": 0.35, "thinking": 0.15, "speaking": 0.2, "paused": 0.1}.get(state, 0.5)
        if face and self.mirror_expr and "brow_up" in face:
            target_brow += (float(face.get("brow_up", 0.0)) - float(face.get("brow_down", 0.0)) * 0.8) * self.mirror_k * 1.2
            target_brow = max(-1.0, min(1.0, target_brow))
        target_smile = min(1.0, target_smile + self.user_smile * 0.8)
        # ...and what she is feeling right now
        d_smile, d_brow, blush = FEELINGS.get(ui_state_feeling(), (0.0, 0.0, 1.0))
        target_smile = max(0.0, min(1.0, target_smile + d_smile))
        target_brow = max(-1.0, min(1.0, target_brow + d_brow))
        self.blush = _lerp(self.blush, blush, min(1.0, dt * 2))
        self.brow = _lerp(self.brow, target_brow, min(1.0, dt * 5))
        self.smile = _lerp(self.smile, target_smile, min(1.0, dt * 3))

        # gaze: thinking looks up and away; otherwise follow the target (+ saccades)
        if state == "thinking":
            tgt = (0.55 + 0.25 * math.sin(t * 0.9), -0.75)
        elif state == "paused":
            tgt = (0.0, 0.3)
        else:
            base = gaze_target if gaze_target is not None else (0.0, 0.0)
            if t > self.next_saccade:
                self.saccade = [random.uniform(-0.12, 0.12), random.uniform(-0.08, 0.08)]
                self.next_saccade = t + random.uniform(0.8, 2.6)
            tgt = (base[0] + self.saccade[0], base[1] + self.saccade[1])
        gk = min(1.0, dt * (9.0 if state != "thinking" else 4.0))
        self.gaze[0] = _lerp(self.gaze[0], max(-1, min(1, tgt[0])), gk)
        self.gaze[1] = _lerp(self.gaze[1], max(-1, min(1, tgt[1])), gk)

        # blinking (eyes stay closed while muted)
        if state == "paused":
            self.eye_open = _lerp(self.eye_open, 0.0, min(1.0, dt * 6))
            return
        if self.blink_t < 0 and t > self.next_blink:
            self.blink_t = t
            self.next_blink = t + random.uniform(2.2, 6.0) + (1.5 if state == "listening" else 0)
        if self.blink_t >= 0:
            ph = (t - self.blink_t) / 0.17
            if ph >= 1.0:
                self.blink_t = -1.0
                self.eye_open = 1.0
            else:
                self.eye_open = 1.0 - math.sin(math.pi * ph)
        else:
            wide = 1.12 if state == "listening" else 1.0
            self.eye_open = _lerp(self.eye_open, wide, min(1.0, dt * 8))

    # ---- rendering ----------------------------------------------------------

    def _ensure_surfaces(self, pygame):
        d = self.R * 2
        if self._surf is None or self._surf.get_width() != d:
            self._surf = pygame.Surface((d, d), pygame.SRCALPHA)
            self._mask = pygame.Surface((d, d), pygame.SRCALPHA)
            self._mask.fill((0, 0, 0, 0))
            pygame.draw.circle(self._mask, (255, 255, 255, 255), (self.R, self.R), self.R - 1)

    def render(self, pygame, t: float, state: str):
        """Return a round portrait surface (2R × 2R, per-pixel alpha)."""
        import pygame.gfxdraw as gfx

        self._ensure_surfaces(pygame)
        s = self._surf
        s.fill((0, 0, 0, 0))
        R = self.R
        u = R / 100.0
        # breathing + sway, plus the user's head turn/nod as 2.5D parallax:
        # features slide more than the head outline, hair behind slides less.
        sway = 3 * u * math.sin(t * 0.8)
        bob = 1.5 * u * math.sin(t * 1.6)
        yaw, pitch = self.head[0], self.head[1]
        fdx, fdy = yaw * 0.55 * u, pitch * 0.45 * u          # feature offset
        hdx, hdy = yaw * 0.22 * u, pitch * 0.18 * u          # head outline offset
        cx, cy = R + sway + hdx, R + 6 * u + bob + hdy
        squash = 1.0 - min(0.12, abs(yaw) / 300.0)           # head narrows slightly when turned
        tint = self.tint
        skin, hair, iris, lips, shirt = (_col(c, tint) for c in (self.skin, self.hair, self.iris, self.lips, self.shirt))
        dark = _col(self.hair, tint, 0.7)
        white = _col((250, 250, 252), tint) if tint else (250, 250, 252)

        # background disc — a soft dark-blue vignette behind her
        gfx.filled_circle(s, R, R, R - 1, (14, 30, 52, 235))
        gfx.filled_circle(s, R, R, int(R * 0.86), (18, 40, 66, 255))

        # shoulders / shirt
        pygame.draw.ellipse(s, shirt, (cx - 95 * u, cy + 98 * u, 190 * u, 120 * u))
        # neck
        pygame.draw.rect(s, _col(self.skin, tint, 0.92), (cx - 16 * u, cy + 66 * u, 32 * u, 48 * u), border_radius=int(8 * u))

        # hair (back): long hair behind the head (moves least)
        pygame.draw.ellipse(s, hair, (cx - 76 * u - hdx * 0.6, cy - 84 * u - hdy * 0.5, 152 * u, 210 * u))

        # head
        head = pygame.Rect(0, 0, int(124 * u * squash), int(146 * u))
        head.center = (cx, cy + 2 * u)
        pygame.draw.ellipse(s, skin, head)
        # jaw softening: slightly narrower chin
        pygame.draw.ellipse(s, skin, (cx - 44 * u * squash + fdx * 0.5, cy + 30 * u + fdy * 0.5, 88 * u * squash, 46 * u))

        # ears (the far ear hides a little when the head turns)
        for sx in (-1, 1):
            hide = max(0.0, -sx * yaw / 35.0) * 6 * u
            pygame.draw.ellipse(s, _col(self.skin, tint, 0.95),
                                (cx + sx * (66 * u * squash - hide) - 8 * u, cy - 4 * u, 16 * u, 26 * u))

        # from here on, facial features follow the turn/nod
        cx, cy = cx + fdx, cy + fdy

        # eyes
        ey = cy + 4 * u
        for sx in (-1, 1):
            ex = cx + sx * 31 * u * squash
            ew, eh = 34 * u, 22 * u * max(0.0, min(1.25, self.eye_open))
            if self.eye_open > 0.12:
                rect = pygame.Rect(0, 0, int(ew), max(2, int(eh)))
                rect.center = (ex, ey)
                pygame.draw.ellipse(s, white, rect)
                # iris + pupil, clamped inside the eye
                ix = ex + self.gaze[0] * 9 * u
                iy = ey + self.gaze[1] * 5 * u
                ir = 11.5 * u * min(1.0, 0.7 + 0.3 * self.eye_open)
                clip = s.get_clip()
                s.set_clip(rect)
                gfx.filled_circle(s, int(ix), int(iy), int(ir), iris)
                gfx.aacircle(s, int(ix), int(iy), int(ir), _col(self.iris, tint, 0.6))
                gfx.filled_circle(s, int(ix), int(iy), int(ir * 0.48), (20, 16, 24))
                gfx.filled_circle(s, int(ix - 3.5 * u), int(iy - 3.5 * u), int(2.8 * u), (255, 255, 255))
                _soft_circle(pygame, s, (ix + 2.5 * u, iy + 3 * u), 1.4 * u, (255, 255, 255, 170))
                s.set_clip(clip)
                # lash line (upper lid) and a faint lower lid
                pygame.draw.arc(s, dark, rect.inflate(2, 2), math.radians(15), math.radians(165), max(2, int(2.4 * u)))
                pygame.draw.arc(s, _col(self.skin, tint, 0.72), rect, math.radians(205), math.radians(335), 1)
                # outer lashes
                lx = ex + sx * 16 * u
                pygame.draw.line(s, dark, (lx, ey - 7 * u), (lx + sx * 4 * u, ey - 11 * u), max(1, int(1.6 * u)))
            else:
                pygame.draw.arc(s, dark, (ex - 17 * u, ey - 6 * u, 34 * u, 14 * u), math.radians(200), math.radians(340), max(2, int(2.5 * u)))
            # eyebrow
            by = ey - 22 * u - self.brow * 6 * u
            brow_rect = pygame.Rect(0, 0, int(38 * u), int(14 * u))
            brow_rect.center = (ex, by)
            if self.brow < -0.2:   # furrow: inner end lower
                pygame.draw.line(s, dark, (ex - sx * 17 * u, by + 3 * u), (ex + sx * 16 * u, by - 3 * u), max(2, int(3 * u)))
            else:
                pygame.draw.arc(s, dark, brow_rect, math.radians(20), math.radians(160), max(2, int(3 * u)))

        # nose
        pygame.draw.arc(s, _col(self.skin, tint, 0.78), (cx - 5 * u, cy + 20 * u, 10 * u, 12 * u), math.radians(200), math.radians(340), max(1, int(1.5 * u)))

        # blush (alpha-blended, soft)
        for sx in (-1, 1):
            _soft_circle(pygame, s, (cx + sx * 42 * u, cy + 27 * u), 11 * u, (240, 130, 145, int(min(140, 48 * self.blush))))
            _soft_circle(pygame, s, (cx + sx * 42 * u, cy + 27 * u), 6 * u, (240, 130, 145, int(min(120, 40 * self.blush))))

        # mouth
        my = cy + 47 * u
        mw = 34 * u * self.width
        mh = 3 * u + 24 * u * self.open
        if self.open < 0.08:
            # closed: a smile curve
            sm = self.smile
            rect = pygame.Rect(0, 0, int(mw), int(10 * u + 10 * u * sm))
            rect.center = (cx, my - 4 * u * sm)
            pygame.draw.arc(s, _col(self.lips, tint, 0.8), rect, math.radians(200), math.radians(340), max(2, int(2.2 * u)))
        else:
            if self.round > 0.5:
                rect = pygame.Rect(0, 0, int(max(6 * u, mw * 0.7)), int(mh))
            else:
                rect = pygame.Rect(0, 0, int(mw), int(mh))
            rect.center = (cx, my)
            pygame.draw.ellipse(s, (96, 34, 46), rect)              # mouth cavity
            if self.teeth and mh > 6 * u:
                teeth = pygame.Rect(rect.left + int(3 * u), rect.top + int(1 * u), rect.width - int(6 * u), int(min(mh * 0.42, 7 * u)))
                pygame.draw.rect(s, (245, 245, 240), teeth, border_radius=int(2 * u))
            if self.open > 0.5 and not self.teeth:
                tongue = pygame.Rect(0, 0, int(rect.width * 0.6), int(rect.height * 0.45))
                tongue.midbottom = (cx, rect.bottom - int(1 * u))
                pygame.draw.ellipse(s, (170, 70, 90), tongue)
            pygame.draw.ellipse(s, lips, rect, max(2, int(2.2 * u)))  # lips outline

        # hair (front): bangs and side locks over the face (follow the head, not the features)
        cx, cy = cx - fdx + hdx * 0.4, cy - fdy + hdy * 0.4
        pygame.draw.ellipse(s, hair, (cx - 66 * u, cy - 84 * u, 132 * u, 62 * u))
        pygame.draw.polygon(s, hair, [(cx - 64 * u, cy - 50 * u), (cx - 30 * u, cy - 62 * u), (cx - 8 * u, cy - 28 * u), (cx - 40 * u, cy - 36 * u)])
        pygame.draw.polygon(s, hair, [(cx + 64 * u, cy - 52 * u), (cx + 22 * u, cy - 66 * u), (cx + 2 * u, cy - 36 * u), (cx + 40 * u, cy - 40 * u)])
        pygame.draw.polygon(s, hair, [(cx + 12 * u, cy - 66 * u), (cx + 34 * u, cy - 68 * u), (cx + 22 * u, cy - 34 * u)])
        # side locks framing the face
        pygame.draw.ellipse(s, hair, (cx - 82 * u, cy - 40 * u, 26 * u, 120 * u))
        pygame.draw.ellipse(s, hair, (cx + 56 * u, cy - 40 * u, 26 * u, 120 * u))
        # hair shine
        pygame.draw.arc(s, _col(self.hair, tint, 1.9), (cx - 46 * u, cy - 80 * u, 70 * u, 40 * u), math.radians(30), math.radians(120), max(1, int(2 * u)))

        # rim light (cyan) on the medallion edge
        gfx.aacircle(s, R, R, R - 2, (90, 200, 255, 140))
        gfx.aacircle(s, R, R, R - 3, (90, 200, 255, 60))

        # clip to the circle
        s.blit(self._mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        return s


# ---------------------------------------------------------------------------
# A picture as her face
# ---------------------------------------------------------------------------

# Where things are in assets/avatar.png (pixels in the original picture).
# Change these under avatar.image_points in config.yaml for another picture.
IMAGE_POINTS = {
    "crop": [90, -64, 1168],          # left, top, side of the square shown: the whole picture, head centred
    "eyes": [[527, 492], [812, 492]],  # centre of each eye
    "eye_size": [158, 112],           # width, height of the open eye
    "mouth": [680, 724],              # centre of the closed lips
    "mouth_width": 150,
    "cheeks": [[478, 612], [880, 612]],
    "brows": [[452, 332, 198, 82], [712, 332, 198, 82]],   # left, top, width, height of each eyebrow
    "forehead": [680, 330],           # a point of clear skin (the colour painted under a moved brow)
    "skin": [252, 224, 196],          # eyelid colour
    "lip": [244, 150, 128],
}


class ImageAvatar(Avatar):
    """Her face from a picture (avatar.image), brought to life: she blinks,
    her mouth moves with the words she is saying, her cheeks colour with what
    she feels, and the whole portrait breathes and tilts like the drawn one."""

    def __init__(self, radius: int, settings=None, image_path=None):
        super().__init__(radius, settings)
        g = (settings.get if settings else (lambda k, d=None: d))
        self.image_path = str(image_path)
        self.points = {**IMAGE_POINTS, **(g("avatar.image_points") or {})}
        self._base = None      # the picture, cropped and scaled to the portrait
        self._brows = []       # (sprite, cover patch, x, y) for each eyebrow
        self._expr = 0.0       # how strongly her feeling shows right now, 0..1
        self._lid = 0.0        # smoothed eyelid lowering from her feeling
        self._brow_tilt = 0.0
        self._head_tilt = 0.0
        self._lively = 1.0
        self._level = 0.0      # her voice level, for the nod while she speaks
        self._jaw = 0.0        # smoothed mouth opening, 0..1
        self._lip_w = 1.0      # smoothed lip width (1 = relaxed)
        self._lips_on = 0.0    # 0 = the picture's own mouth, 1 = the moving lips
        self._lips_layer = None
        self._mouth_skin = None
        self._mouth_patch = None
        self.mouth_style = str(g("avatar.mouth_style", "lips")).lower()   # lips | drawn | jaw

    def _load(self, pygame):
        d = self.R * 2
        if self._base is not None and self._base.get_width() == d:
            return
        left, top, side = self.points["crop"]
        picture = pygame.image.load(self.image_path)
        square = pygame.Surface((side, side), pygame.SRCALPHA)
        square.blit(picture, (-left, -top))
        self._base = pygame.transform.smoothscale(square, (d, d))
        self._k = k = d / float(side)
        # The lower lip and chin, cut out with soft edges so it can slide.
        mx, my = self._at(self.points["mouth"])
        w, h = int(self.points["mouth_width"] * 1.9 * k), int(118 * k)
        self._jaw_pos = (int(mx - w / 2), int(my + 1 * k))
        patch = pygame.Surface((w, h), pygame.SRCALPHA)
        patch.blit(self._base, (-self._jaw_pos[0], -self._jaw_pos[1]))
        fade = pygame.Surface((w, h), pygame.SRCALPHA)
        fade.fill((255, 255, 255, 0))
        steps = 14
        for i in range(steps):            # solid in the middle, fading to nothing at the sides and bottom
            shrink = (steps - 1 - i) / steps
            rect = pygame.Rect(0, 0, int(w * (0.50 + 0.50 * shrink)), int(h * 2 * (0.42 + 0.58 * shrink)))
            rect.center = (w // 2, 0)
            pygame.draw.ellipse(fade, (255, 255, 255, int(255 * (i + 1) / steps)), rect)
        patch.blit(fade, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        self._jaw_patch = patch
        self._cut_brows(pygame, k)

    def _cut_brows(self, pygame, k) -> None:
        """Lift her eyebrows off the picture so they can move: each becomes a
        sprite holding only the dark hairs (the skin around them is left
        behind), plus a soft patch of forehead colour to paint over the place
        the brow came from."""
        import numpy as np

        fx, fy = self._at(self.points["forehead"])
        skin = tuple(self._base.get_at((int(fx), int(fy))))[:3]
        self._brows = []
        for left, top, w, h in self.points["brows"]:
            x, y = self._at((left, top))
            rect = pygame.Rect(int(x), int(y), max(4, int(w * k)), max(4, int(h * k)))
            sprite = pygame.Surface(rect.size, pygame.SRCALPHA)
            sprite.blit(self._base, (-rect.x, -rect.y))
            rgb = pygame.surfarray.pixels3d(sprite).astype("float32")
            lum = rgb[..., 0] * 0.30 + rgb[..., 1] * 0.59 + rgb[..., 2] * 0.11
            del rgb
            alpha = pygame.surfarray.pixels_alpha(sprite)
            alpha[...] = np.clip((165.0 - lum) / 70.0, 0.0, 1.0) * 255   # dark = brow, light = skin
            del alpha
            cover = pygame.Surface(rect.size, pygame.SRCALPHA)
            for i in range(10):
                f = 1.0 - i / 10.0
                r = pygame.Rect(0, 0, int(rect.w * (0.80 + 0.20 * f)), int(rect.h * (0.62 + 0.38 * f)))
                r.center = (rect.w // 2, rect.h // 2)
                pygame.draw.ellipse(cover, (*skin, int(255 * (i + 1) / 10)), r)
            self._brows.append((sprite, cover, rect.x, rect.y))

    def update(self, dt, t, state, level, viseme, gaze_target, face=None):
        super().update(dt, t, state, level, viseme, gaze_target, face)
        # Her feeling shows fully while she speaks and for a moment after, then
        # eases to a trace of itself; at rest she is the picture.
        lids, tilt, head, lively = EXPRESSIONS.get(ui_state_feeling(), (0.0, 0.0, 0.0, 1.0))
        self._expr = _lerp(self._expr, 1.0 if state == "speaking" else 0.35, min(1.0, dt * (4.0 if state == "speaking" else 0.5)))
        ease = min(1.0, dt * 4.0)
        self._lid = _lerp(self._lid, lids * self._expr, ease)
        self._brow_tilt = _lerp(self._brow_tilt, tilt * self._expr, ease)
        self._head_tilt = _lerp(self._head_tilt, head * self._expr, min(1.0, dt * 2.5))
        self._lively = _lerp(self._lively, lively, ease)
        self._level = _lerp(self._level, level if state == "speaking" else 0.0, min(1.0, dt * 10.0))

    def tilt(self, t: float, state: str) -> float:
        # her own way of holding her head for this feeling, plus a living sway
        sway = (1.2 + 1.6 * self._lively) * math.sin(t * (0.45 + 0.25 * self._lively))
        talk = 2.2 * self._level * math.sin(t * 5.2) if state == "speaking" else 0.0
        return super().tilt(t, state) * 0.4 + self._head_tilt + sway + talk

    def scale(self) -> float:
        # she leans in a touch on the stressed sounds as she talks
        return super().scale() * (1.0 + 0.025 * self._level)

    def bob(self, t: float, state: str) -> float:
        """Vertical movement of the portrait in units of her radius: a small
        nod with her words, a slow breath otherwise."""
        nod = 0.030 * self._level * math.sin(t * 7.0) if state == "speaking" else 0.0
        return 0.010 * math.sin(t * 1.4) + nod

    def _at(self, point):
        left, top, _ = self.points["crop"]
        return (point[0] - left) * self._k, (point[1] - top) * self._k

    def render(self, pygame, t: float, state: str):
        self._ensure_surfaces(pygame)
        self._load(pygame)
        s, k, p = self._surf, None, self.points
        s.fill((0, 0, 0, 0))
        s.blit(self._base, (0, 0))
        k = self._k

        # cheeks: a little more colour when she is shy or loving, less when sad
        extra = max(0.0, self.blush - 1.0)
        if extra > 0.05:
            for cheek in p["cheeks"]:
                cx, cy = self._at(cheek)
                for radius in (74, 62, 50, 38, 26):   # layered, so the colour fades out softly
                    _soft_circle(pygame, s, (cx, cy), radius * k, (255, 112, 128, int(min(26, 13 * extra))))

        # eyebrows: they rise when she is surprised or curious, draw together
        # when she thinks, and tilt up in the middle when she is worried or tender
        raise_px = self.brow * 10.0 * k * max(0.35, self._expr)
        if self._brows and (abs(raise_px) > 0.4 or abs(self._brow_tilt) > 0.03):
            for i, (sprite, cover, bx, by) in enumerate(self._brows):
                s.blit(cover, (bx, by))
                side = 1 if i == 0 else -1               # mirror the tilt for the other brow
                moved = pygame.transform.rotozoom(sprite, -side * 9.0 * self._brow_tilt, 1.0)
                cx0, cy0 = bx + sprite.get_width() / 2, by + sprite.get_height() / 2 - raise_px
                s.blit(moved, (int(cx0 - moved.get_width() / 2), int(cy0 - moved.get_height() / 2)))

        # eyes: a lid comes down over each one when she blinks (or rests),
        # and part of the way when her feeling softens her gaze
        closed = max(0.0, min(1.0, max(1.0 - self.eye_open, self._lid)))
        if closed > 0.05:
            ew, eh = p["eye_size"][0] * k, p["eye_size"][1] * k
            for eye in p["eyes"]:
                ex, ey = self._at(eye)
                lid = pygame.Rect(0, 0, int(ew), max(2, int(eh * closed)))
                lid.midtop = (int(ex), int(ey - eh / 2))
                pygame.draw.ellipse(s, tuple(p["skin"]), lid)
                if closed > 0.6 or self._lid > 0.08:   # lashes along the edge of the lid
                    lash = pygame.Rect(0, 0, int(ew * 0.86), int(eh * 0.42))
                    lash.midbottom = (int(ex), lid.bottom + int(2 * k))
                    pygame.draw.arc(s, (40, 24, 22), lash, math.radians(200), math.radians(340), max(2, int(5 * k)))

        # mouth: her own lips move. The lower lip and chin are a piece cut from
        # the picture that slides down a little as she speaks (a jaw, not a
        # sticker), and the gap that opens between the lips shows the inside
        # of the mouth. Small, smooth movements read as speech on a picture.
        self._jaw += (max(0.0, self.open - 0.05) - self._jaw) * 0.45
        gap = min(1.0, self._jaw * 2.2) * 13 * k   # a small opening: beyond this a still picture stops looking right
        if self.mouth_style == "lips":
            # At rest she is exactly her picture. The drawn lips fade in as her
            # mouth starts to move and fade out again when she stops.
            target = 1.0 if (state == "speaking" or self._jaw > 0.03) else 0.0
            self._lips_on += (target - self._lips_on) * (0.5 if target else 0.18)
            if self._lips_on > 0.02:
                if self._lips_layer is None or self._lips_layer.get_size() != s.get_size():
                    self._lips_layer = pygame.Surface(s.get_size(), pygame.SRCALPHA)
                layer = self._lips_layer
                layer.fill((0, 0, 0, 0))
                self._lips(pygame, layer, k)
                if self._lips_on < 0.98:
                    layer.fill((255, 255, 255, int(255 * self._lips_on)), special_flags=pygame.BLEND_RGBA_MULT)
                s.blit(layer, (0, 0))
        elif self.mouth_style != "jaw":
            self._drawn_mouth(pygame, s, k)
        elif gap > 0.6:
            mx, my = self._at(p["mouth"])
            width = p["mouth_width"] * k * (0.50 + 0.22 * self.width) * (0.78 if self.round > 0.5 else 1.0)
            cavity = pygame.Rect(0, 0, int(width), int(gap * 1.15 + 3 * k))
            cavity.midtop = (int(mx), int(my - 1 * k))
            pygame.draw.ellipse(s, (92, 30, 38), cavity)
            if self.teeth and gap > 7 * k:
                teeth = pygame.Rect(0, 0, int(width * 0.66), int(min(gap * 0.42, 9 * k)))
                teeth.midtop = (cavity.centerx, cavity.top + int(1 * k))
                pygame.draw.rect(s, (250, 247, 242), teeth, border_radius=int(4 * k))
                s.blit(self._jaw_patch, (self._jaw_pos[0], self._jaw_pos[1] + int(round(gap))))

        s.blit(self._mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        return s


def _drawn_mouth(self, pygame, s, k) -> None:
    """The mouth drawn over the picture: opens with her voice, shaped by the
    sound she is making (the style Inayat preferred)."""
    p = self.points
    opening = max(0.0, self.open - 0.06)
    if opening <= 0.02:
        return
    mx, my = self._at(p["mouth"])
    mw = p["mouth_width"] * k * (0.62 + 0.38 * self.width) * (0.72 if self.round > 0.5 else 1.0)
    mh = (16 + 86 * min(1.0, opening * 1.6)) * k
    cavity = pygame.Rect(0, 0, int(mw), int(mh))
    cavity.midtop = (int(mx), int(my - 4 * k))
    pygame.draw.ellipse(s, tuple(p["lip"]), cavity.inflate(int(16 * k), int(18 * k)))   # lips around the opening
    pygame.draw.ellipse(s, (104, 36, 44), cavity)                                        # inside of the mouth
    if self.teeth and mh > 26 * k:
        teeth = pygame.Rect(cavity.left + int(mw * 0.14), cavity.top + int(2 * k),
                            int(mw * 0.72), int(min(mh * 0.34, 20 * k)))
        pygame.draw.rect(s, (250, 248, 244), teeth, border_radius=int(6 * k))
    if mh > 44 * k:
        tongue = pygame.Rect(0, 0, int(mw * 0.56), int(mh * 0.4))
        tongue.midbottom = (cavity.centerx, cavity.bottom - int(2 * k))
        pygame.draw.ellipse(s, (226, 108, 118), tongue)


ImageAvatar._drawn_mouth = _drawn_mouth


def _lips(self, pygame, s, k) -> None:
    """Her lips, drawn whole and always (closed too), so they MOVE: the upper
    lip lifts, the lower lip drops, the corners pull in for "o/u" and out for
    "e/i", teeth show on the sounds that show them. The lips in the picture
    are covered by a skin-coloured patch first, so only these are seen."""
    p = self.points
    mx, my = self._at(p["mouth"])
    if self._mouth_skin is None:
        # skin tone just beside the mouth, taken from the picture itself
        w0 = p["mouth_width"] * k
        samples = [self._base.get_at((int(mx + dx * w0), int(my + dy * w0))) for dx, dy in
                   ((-0.95, 0.05), (0.95, 0.05), (-0.6, 0.48), (0.6, 0.48), (0.0, 0.55))]
        self._mouth_skin = tuple(sum(c[i] for c in samples) // len(samples) for i in range(3))
        w, h = int(w0 * 2.25), int(w0 * 0.95)
        patch = pygame.Surface((w, h), pygame.SRCALPHA)
        for i in range(12):   # soft-edged, so the patch melts into her skin
            f = 1.0 - i / 12.0
            rect = pygame.Rect(0, 0, int(w * (0.70 + 0.30 * f)), int(h * (0.62 + 0.38 * f)))
            rect.center = (w // 2, h // 2)
            pygame.draw.ellipse(patch, (*self._mouth_skin, int(255 * (i + 1) / 12)), rect)
        self._mouth_patch = patch
    s.blit(self._mouth_patch, (int(mx - self._mouth_patch.get_width() / 2),
                               int(my + 6 * k - self._mouth_patch.get_height() / 2)))

    opening = max(0.0, self._jaw)                                  # smoothed 0..~0.9
    shape = self.width if not self.round > 0.5 else 0.45           # < 1 pursed, > 1 spread
    self._lip_w += (shape - self._lip_w) * 0.35                    # corners glide, never jump
    half = p["mouth_width"] * k * (0.46 + 0.22 * self._lip_w)
    gap = min(1.0, opening * 1.9) * 26 * k
    up_th, low_th = 17 * k, (27 + 7 * (1.0 - min(1.0, self._lip_w))) * k   # pursed lips look fuller
    corner_y = my + gap * 0.18

    n = 18
    xs = [mx - half + 2 * half * i / n for i in range(n + 1)]
    arch = [math.sin(math.pi * i / n) for i in range(n + 1)]
    bow = [math.exp(-((i / n - 0.5) / 0.09) ** 2) for i in range(n + 1)]          # the dip of the cupid's bow
    upper_top = [(x, corner_y - gap * 0.30 * a - up_th * (a ** 0.7) + up_th * 0.30 * b) for x, a, b in zip(xs, arch, bow)]
    upper_bot = [(x, corner_y - gap * 0.30 * a + 1.5 * k * a) for x, a in zip(xs, arch)]
    lower_top = [(x, corner_y + gap * 0.70 * a) for x, a in zip(xs, arch)]
    lower_bot = [(x, corner_y + gap * 0.70 * a + low_th * (a ** 0.8)) for x, a in zip(xs, arch)]

    # her smile: the corners of the mouth lift (more when she is happy)
    lift = (3.0 + 7.0 * max(0.0, min(1.0, self.smile))) * k
    def smiling(curve):
        return [(x, y - lift * (1.0 - a)) for (x, y), a in zip(curve, arch)]
    upper_top, upper_bot, lower_top, lower_bot = map(smiling, (upper_top, upper_bot, lower_top, lower_bot))

    lip = tuple(p["lip"])
    shade = tuple(int(c * 0.86) for c in lip)
    if gap > 1.5 * k:
        pygame.draw.polygon(s, (92, 30, 38), upper_bot + lower_top[::-1])          # inside of the mouth
        if self.teeth or gap > 12 * k:
            band = min(gap * 0.42, 10 * k)
            mid = slice(n // 6, n - n // 6 + 1)
            pygame.draw.polygon(s, (250, 247, 242), upper_bot[mid] + [(x, y + band) for x, y in upper_bot[mid]][::-1])
        if gap > 16 * k:
            tongue = pygame.Rect(0, 0, int(half * 1.0), int(gap * 0.45))
            tongue.midbottom = (int(mx), int(corner_y + gap * 0.70))
            pygame.draw.ellipse(s, (228, 112, 122), tongue)
    pygame.draw.polygon(s, lip, lower_top + lower_bot[::-1])                       # lower lip
    pygame.draw.polygon(s, shade, upper_top + upper_bot[::-1])                     # upper lip, a shade deeper
    # the line where the lips meet, and a soft highlight on the lower lip
    pygame.draw.lines(s, tuple(int(c * 0.68) for c in lip), False, [(x, (a + b) / 2) for (x, a), (_, b) in zip(upper_bot, lower_top)] if gap <= 1.5 * k else upper_bot, max(1, int(2 * k)))
    hi = [(x, y + low_th * 0.38 * a) for (x, y), a in zip(lower_top, arch)][n // 3: n - n // 3 + 1]
    if len(hi) > 1:
        pygame.draw.lines(s, tuple(min(255, int(c * 1.10) + 8) for c in lip), False, hi, max(1, int(3 * k)))


ImageAvatar._lips = _lips


def make_avatar(radius: int, settings=None):
    """Her face: the picture named in avatar.image if it exists, else the drawn one."""
    from pathlib import Path

    from .config import PROJECT_ROOT

    g = (settings.get if settings else (lambda k, d=None: d))
    name = g("avatar.image", "assets/avatar.png") or ""
    path = Path(name) if Path(name).is_absolute() else PROJECT_ROOT / name
    if name and path.exists():
        try:
            return ImageAvatar(radius, settings, path)
        except Exception as e:
            print(f"[ui] could not use {path.name} as her face ({e}); drawing her instead.")
    return Avatar(radius, settings)
