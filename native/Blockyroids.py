"""Blockyroids (native pygame-ce port).

This file intentionally keeps all gameplay logic in one place to match the
original Construct event sheets closely, while still providing a small state
machine for screens and transitions.

Primary states:
- title: attract screen
- play: active gameplay
- gameover_wait: last-life transition delay (explosion + SFX, then next state)
- gameover: game-over screen (press any key)
- enter_initials: high-score initials entry
- highscores: top-10 display
"""

from __future__ import annotations

import contextlib
import math
import os
import random
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Final

import pygame

# Allow running this file directly (e.g. `python native/Blockyroids.py`).
# In that case, Python sets sys.path[0] to the `native/` folder, which prevents
# `import native.*` from resolving. Add the project root to sys.path.
if __package__ in (None, ""):
    _project_root = Path(__file__).resolve().parent.parent
    if str(_project_root) not in sys.path:
        sys.path.insert(0, str(_project_root))

from native.frame_map_generated import FRAME_MAP


LOGICAL_W: Final[int] = 1280
LOGICAL_H: Final[int] = 720

# Construct-exported layout size (used for powerup draw reference/scale).
POWERUP_DRAW_SIZE: Final[int] = 30

# Score formatting/wrapping: 7 digits (0..9,999,999), then wrap to 0.
SCORE_MOD: Final[int] = 10_000_000

HIGH_SCORE_FILENAME: Final[str] = "highscores.json"

START_WINDOW_SIZE: Final[tuple[int, int]] = (960, 540)

WARP_SOUND_FILENAME: Final[str] = "Space-warp.ogg"
WARP_SOUND_FALLBACK_FILENAME: Final[str] = "Space-warp.mp3"

# --- UI/state machine ---
STATE_TITLE: Final[str] = "title"
STATE_PLAY: Final[str] = "play"
STATE_GAMEOVER_WAIT: Final[str] = "gameover_wait"
STATE_GAMEOVER: Final[str] = "gameover"
STATE_ENTER_INITIALS: Final[str] = "enter_initials"
STATE_HIGHSCORES: Final[str] = "highscores"


def clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def _fit_scale(src_w: int, src_h: int, max_w: int, max_h: int) -> float:
    if src_w <= 0 or src_h <= 0:
        return 1.0
    return min(max_w / src_w, max_h / src_h, 1.0)


def draw_wrapped(
    dst: pygame.Surface,
    *,
    font: pygame.font.Font,
    text: str,
    color: tuple[int, int, int],
    rect: pygame.Rect,
    align: str = "center",  # "left"|"center"
    line_spacing: int = 4,
) -> None:
    words = text.split()
    lines: list[str] = []
    current: list[str] = []

    def flush() -> None:
        if current:
            lines.append(" ".join(current))
            current.clear()

    for w in words:
        test = (" ".join(current + [w])).strip()
        if test and font.size(test)[0] <= rect.width:
            current.append(w)
        else:
            flush()
            current.append(w)
    flush()

    y = rect.top
    for ln in lines:
        if y > rect.bottom:
            break
        surf = font.render(ln, True, color)
        if align == "left":
            x = rect.left
        else:
            x = rect.centerx - surf.get_width() // 2
        dst.blit(surf, (x, y))
        y += surf.get_height() + line_spacing


def _resource_base_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]

    # Source/dev mode: locate the project root by walking upwards until we find
    # the exported Construct `webroot` folder.
    here = Path(__file__).resolve().parent
    for candidate in (here, *here.parents):
        webroot = candidate / "webroot"
        if webroot.exists() and (webroot / "images").exists() and (webroot / "media").exists():
            return candidate
    # Fallback: previous behavior (file lived under native/)
    return here.parent


@dataclass
class SpriteAnim:
    frames: list[pygame.Surface]
    origin: tuple[float, float]


class Assets:
    def __init__(self, base_dir: Path):
        self.base_dir = base_dir
        self.webroot = base_dir / "webroot"
        self._sheet_cache: dict[str, pygame.Surface] = {}
        self._anim_cache: dict[str, SpriteAnim] = {}

        # Pre-generated Construct2 frame map (generated from `webroot/data.js`).
        self._frame_map = FRAME_MAP

        self._sound_cache: dict[str, pygame.mixer.Sound] = {}

        # Scaled-frame caches (keeps animation size consistent across frames)
        self._anim_max_side_cache: dict[str, int] = {}
        self._scaled_frame_cache: dict[tuple[str, int, int], pygame.Surface] = {}

    def _load_sheet(self, rel_path: str) -> pygame.Surface:
        if rel_path not in self._sheet_cache:
            sheet = pygame.image.load(self.webroot / rel_path).convert_alpha()
            self._sheet_cache[rel_path] = sheet
        return self._sheet_cache[rel_path]

    def anim(self, name: str) -> SpriteAnim:
        if name in self._anim_cache:
            return self._anim_cache[name]

        frames_def = self._frame_map.get(name)
        if not frames_def:
            raise KeyError(f"Unknown animation/sprite: {name}")

        sheet = self._load_sheet(frames_def[0].sheet_path)
        frames: list[pygame.Surface] = []
        for fr in frames_def:
            if fr.sheet_path != frames_def[0].sheet_path:
                sheet = self._load_sheet(fr.sheet_path)
            subs = sheet.subsurface(pygame.Rect(fr.x, fr.y, fr.w, fr.h)).copy()
            frames.append(subs)

        origin = (frames_def[0].origin_x, frames_def[0].origin_y)
        anim = SpriteAnim(frames=frames, origin=origin)
        self._anim_cache[name] = anim
        return anim

    def sound(self, filename: str) -> pygame.mixer.Sound:
        if filename not in self._sound_cache:
            snd = pygame.mixer.Sound(self.webroot / "media" / filename)
            self._sound_cache[filename] = snd
        return self._sound_cache[filename]

    def scaled_anim_frame(self, name: str, *, frame_index: int, max_side: int) -> pygame.Surface:
        """Return a frame scaled so the whole animation fits within `max_side`.

        Uses a single per-animation scale factor (based on the maximum side across frames),
        which prevents visible size changes when consecutive frames have different dimensions.
        """

        if max_side <= 0:
            raise ValueError("max_side must be > 0")

        cache_key = (name, int(frame_index), int(max_side))
        cached = self._scaled_frame_cache.get(cache_key)
        if cached is not None:
            return cached

        anim = self.anim(name)
        if not anim.frames:
            raise KeyError(f"No frames for animation: {name}")

        fi = int(frame_index) % len(anim.frames)
        frame = anim.frames[fi]

        max_dim = self._anim_max_side_cache.get(name)
        if not max_dim:
            max_dim = max(max(f.get_width(), f.get_height()) for f in anim.frames)
            max_dim = max(1, int(max_dim))
            self._anim_max_side_cache[name] = max_dim

        scale = max_side / max_dim
        if abs(scale - 1.0) < 1e-6:
            scaled = frame
        else:
            scaled = pygame.transform.smoothscale(
                frame,
                (max(1, int(frame.get_width() * scale)), max(1, int(frame.get_height() * scale))),
            )

        self._scaled_frame_cache[cache_key] = scaled
        return scaled


def db_to_amp(db: float) -> float:
    # Construct2 uses a dB-style scale (0 is loudest, negative quieter).
    # Map to pygame's 0..1 amplitude.
    try:
        amp = 10 ** (db / 20.0)
    except Exception:
        amp = 1.0
    return max(0.0, min(1.0, amp))


def save_dir(app_name: str = "PythonBlockyroids") -> Path:
    base = os.getenv("APPDATA")
    if base:
        return Path(base) / app_name
    return Path.home() / "." / app_name


def game_save_path(filename: str = "save.json") -> Path:
    """Return a writable save path alongside the game.

    - Frozen build: next to the executable.
    - Dev/source: next to the project (where `webroot/` lives).
    """
    if getattr(sys, "frozen", False):
        with contextlib.suppress(Exception):
            return Path(sys.executable).resolve().parent / filename
    return _resource_base_dir() / filename


def wrap_pos(x: float, y: float) -> tuple[float, float]:
    if x < 0:
        x += LOGICAL_W
    elif x >= LOGICAL_W:
        x -= LOGICAL_W
    if y < 0:
        y += LOGICAL_H
    elif y >= LOGICAL_H:
        y -= LOGICAL_H
    return x, y


def vec_from_angle(deg: float) -> pygame.Vector2:
    rad = math.radians(deg)
    return pygame.Vector2(math.cos(rad), math.sin(rad))


@dataclass
class Bullet:
    pos: pygame.Vector2
    vel: pygame.Vector2
    life: float
    angle: float
    width: float
    height: float
    frame: int = 0
    damage: int = 1
    wrap: bool = True
    radius: float = 6.0

    def update(self, dt: float) -> None:
        self.pos += self.vel * dt
        if self.wrap:
            self.pos.x, self.pos.y = wrap_pos(self.pos.x, self.pos.y)
        self.life -= dt

    @staticmethod
    def make(
        *,
        pos: pygame.Vector2,
        vel: pygame.Vector2,
        life: float,
        angle: float,
        width: float,
        height: float,
        frame: int = 0,
        damage: int = 1,
        wrap: bool = True,
    ) -> "Bullet":
        radius = max(width, height) * 0.5
        return Bullet(
            pos=pos,
            vel=vel,
            life=life,
            angle=angle,
            width=width,
            height=height,
            frame=int(frame),
            damage=damage,
            wrap=wrap,
            radius=radius,
        )


@dataclass
class Particle:
    pos: pygame.Vector2
    vel: pygame.Vector2
    life: float
    max_life: float
    radius: float
    color: tuple[int, int, int]

    def update(self, dt: float) -> None:
        self.pos += self.vel * dt
        self.vel *= 0.92
        self.life -= dt

    def alpha(self) -> int:
        if self.max_life <= 1e-6:
            return 0
        return int(clamp(self.life / self.max_life, 0.0, 1.0) * 255)


@dataclass
class Asteroid:
    pos: pygame.Vector2
    vel: pygame.Vector2
    angle: float
    spin: float
    kind: str  # "big"|"med"|"small"
    frame: int
    hp: int

    @property
    def radius(self) -> float:
        return {"big": 44.0, "med": 28.0, "small": 18.0}[self.kind]

    def update(self, dt: float) -> None:
        self.pos += self.vel * dt
        self.pos.x, self.pos.y = wrap_pos(self.pos.x, self.pos.y)
        self.angle = (self.angle + self.spin * dt) % 360.0


@dataclass
class UFO:
    pos: pygame.Vector2
    vel: pygame.Vector2
    fire_cd: float
    kind: str  # "small"|"big"
    angle: float = 0.0
    anim_t: float = 0.0

    @property
    def radius(self) -> float:
        return 22.0 if self.kind == "small" else 30.0

    def update(self, dt: float) -> None:
        self.pos += self.vel * dt
        # Keep an angle for legacy/other uses; visuals use `anim_t` for smooth frame cycling.
        self.angle = (self.angle + 90.0 * dt) % 360.0
        self.anim_t += dt
        self.fire_cd -= dt


def _approach(value: float, target: float, delta: float) -> float:
    if value < target:
        return min(target, value + delta)
    if value > target:
        return max(target, value - delta)
    return value


@dataclass
class Ship:
    pos: pygame.Vector2
    vel: pygame.Vector2
    angle: float
    invuln: float
    fire_cd: float
    hyperspace_cd: float

    @property
    def radius(self) -> float:
        return 18.0


@dataclass
class SpriteEffect:
    pos: pygame.Vector2
    angle: float
    anim_key: str
    fps: float
    t: float = 0.0

    def update(self, dt: float) -> None:
        self.t += dt

    def frame_index(self, frame_count: int) -> int:
        if frame_count <= 1:
            return 0
        return max(0, min(frame_count - 1, int(self.t * self.fps)))

    def done(self, frame_count: int) -> bool:
        if frame_count <= 0:
            return True
        return int(self.t * self.fps) >= frame_count


@dataclass
class PowerUpDrop:
    pos: pygame.Vector2
    vel: pygame.Vector2
    mode: int
    hp: int
    ttl: float
    sine_phase: float
    sine_mag: float

    @property
    def radius(self) -> float:
        # Construct layout instance size is 30x30.
        return POWERUP_DRAW_SIZE * 0.55

    def update(self, dt: float) -> None:
        self.pos += self.vel * dt
        self.pos.x, self.pos.y = wrap_pos(self.pos.x, self.pos.y)
        self.ttl -= dt

    def y_offset(self, t: float) -> float:
        # Construct Sine behavior: period 2s, magnitude ~4 (+random).
        return math.sin((t * math.tau / 2.0) + self.sine_phase) * self.sine_mag

    def alpha(self) -> int:
        # Construct Fade: wait 15s, fade out 1s.
        if self.ttl >= 1.0:
            return 255
        if self.ttl <= 0.0:
            return 0
        return int(clamp(self.ttl / 1.0, 0.0, 1.0) * 255)


@dataclass
class Star:
    x: float
    y: float
    speed: float
    size: int


@dataclass
class DepthStar:
    x: float  # normalized [-1, 1]
    y: float  # normalized [-1, 1]
    z: float  # depth (0, 1]
    spd: float
    bright: float


@dataclass
class WarpRay:
    ang: float
    base_r: float
    travel: float


class Game:
    def __init__(self, screen: pygame.Surface):
        # Window surface (resizable) and fixed logical canvas
        self.window = screen
        self.screen = pygame.Surface((LOGICAL_W, LOGICAL_H)).convert()
        self.clock = pygame.time.Clock()

        self._is_fullscreen = False

        self.assets = Assets(_resource_base_dir())

        # Mouse visibility (hide cursor when idle over the window)
        self._mouse_over_window = False
        self._cursor_visible = True
        self._last_mouse_move_ms = pygame.time.get_ticks()
        self._mouse_hide_delay_ms = 700

        # Current screen/state (see STATE_* constants above).
        self.state = STATE_TITLE
        # Score: `score_total` drives pacing; `score` is the wrapped 7-digit display value.
        self.score_total = 0
        self.score = 0
        self._score_wrapped_this_run = False
        self.lives = 3

        # High scores (top-10). Back-compat: migrate old single high score.
        self.high_scores: list[dict[str, object]] = []
        self.high_score = 0
        self._initials_chars = [" ", " ", " "]
        self._initials_pos = 0
        self._entry_score = 0
        self._entry_wrapped = False
        self._highscores_flash_index: int | None = None
        self._highscores_flash_started_ms = 0

        # Game over transition: delay before showing initials entry.
        self._gameover_wait_timer = 0.0
        self._gameover_next_state = STATE_GAMEOVER
        self._load_high_scores()

        # --- Construct-style global variables (subset, from BRoids_GameScreen1_Events.xml) ---
        self.no_shots_fired = 0
        self.no_shots_onscreen = 4
        self.ship_max_speed = 350.0

        self.bullet_speed = 500.0
        self.shot_damage = 1
        self.gun_type = 0  # 0..2
        self.gun_type2_spread = 10.0
        self.beam_type = 0  # 0..4

        # --- PowerUp Control Variables (from BRoids_GameScreen1_Events.xml) ---
        self.powerup_cap = 8
        self.powerup_value = 2000
        self.ship_thrust_animation_reset = 0
        self.ship_thrust_animation_select = 0
        self.ship_powerup_type = 0  # PShip.PowereUpType (0/1)
        self.ship_last_mode = 0  # PShip.LastMode

        # Baseline "Reset" values (Construct saves these on layout start)
        self.beam_type_reset = int(self.beam_type)
        self.shot_damage_reset = int(self.shot_damage)
        self.gun_type_reset = int(self.gun_type)
        self.no_shots_onscreen_reset = int(self.no_shots_onscreen)

        self.ba_hitpoints = 1
        self.ma_hitpoints = 1
        self.sa_hitpoints = 1

        self.extra_life_next = 10000
        self.extra_life_increment = 10000

        self.wave_number = 0
        self.num_asteroids_to_spawn = 1

        self.big_ufo_next_appears = 1000
        self.small_ufo_next_appears = 10000
        self.small_ufo_accuracy_mod = -1
        self.small_ufo_accuracy = 30.0
        self.big_ufo_fire_rate = 1.0
        self.small_ufo_fire_rate = 0.8

        # Store baselines for scaling behavior over rounds.
        self._small_ufo_accuracy_base = float(self.small_ufo_accuracy)
        self._small_ufo_fire_rate_base = float(self.small_ufo_fire_rate)

        self.thump_rate = 0.8
        self.thump_rate_shorten_pct = 0.03
        self.thump_rate_eol_store = self.thump_rate
        self._heartbeat_timer = self.thump_rate * 2.0
        self._heartbeat_low_timer = -1.0

        self.ship = Ship(
            pos=pygame.Vector2(LOGICAL_W / 2, LOGICAL_H / 2),
            vel=pygame.Vector2(0, 0),
            angle=-90.0,
            invuln=2.0,
            fire_cd=0.0,
            hyperspace_cd=0.0,
        )

        self.bullets: list[Bullet] = []
        self.asteroids: list[Asteroid] = []
        self.ufos: list[UFO] = []
        self.powerups: list[PowerUpDrop] = []

        # Title-screen background animation (separate from gameplay state)
        self.title_asteroids: list[Asteroid] = self._make_title_asteroids()

        self._forcefield_channel: pygame.mixer.Channel | None = None

        # Dedicated mixer channels for looping UFO drones (Construct tags: ssaucer/lsaucer)
        self._small_ufo_drone_channel_index = 1
        self._big_ufo_drone_channel_index = 2

        # Dedicated channels for other recurring background SFX.
        self._forcefield_channel_index = 3
        self._heartbeat_channel_index = 4

        # Ship death/respawn state (Construct ShipCollision + RespawnShip)
        self._ship_dead_timer = 0.0
        self._ship_alive = True

        # One-shot visual effects (explosions, strikes, etc.)
        self.effects: list[SpriteEffect] = []

        # Bullet impact particles
        self.particles: list[Particle] = []

        # Cached bullet glow layers (tight gradient around bullet shape)
        # Key: (w, h, frame, is_player, color)
        self._glow_cache: dict[tuple[int, int, int, bool, tuple[int, int, int]], list[pygame.Surface]] = {}

        # Construct TransformShip (ShipM1/ShipC1) support
        self._ship_variant = 0  # 0 or 1
        self._ship_transform_anim: str | None = None
        self._ship_transform_t = 0.0
        self._ship_transform_target = 0

        # Ship turn-tilt animation (Construct RotateLeft/Right + T variants)
        # -1 = full left tilt, +1 = full right tilt, 0 = straight.
        self._ship_tilt = 0.0
        self._ship_tilt_speed = 10.0  # units/sec; reaches full tilt in ~0.1s

        self._between_waves_timer = 0.0
        self._between_waves_text = ""

        # Starfield/warp (simple animated background)
        self._stars_play: list[Star] = self._make_starfield(count=70, speed_range=(14.0, 55.0))
        # High-scores starfield matches PythonBlockyroids: depth-projection star streaks.
        self._hs_stars: list[DepthStar] = []
        self._hs_star_spread = float(min(LOGICAL_W, LOGICAL_H)) * 0.45
        self._init_high_score_starfield()
        self._warp_timer = 0.0
        # Default duration; when warp starts we try to match it to the sound length.
        self._warp_duration = 1.0
        self._warp_rays: list[WarpRay] = []
        self._warp_center = pygame.Vector2(LOGICAL_W * 0.5, LOGICAL_H * 0.5)

        self.big_ufo_active = True
        self.small_ufo_active = True

        font_path = self.assets.base_dir / "RobotikaPixelGreek-nAWJR.otf"
        if font_path.exists():
            self.font = pygame.font.Font(str(font_path), 32)
            self.small_font = pygame.font.Font(str(font_path), 24)
        else:
            self.font = pygame.font.SysFont(None, 32)
            self.small_font = pygame.font.SysFont(None, 24)

        # Bold variants used for the high-score pulse highlight.
        try:
            if font_path.exists():
                self.font_bold = pygame.font.Font(str(font_path), 32)
                self.small_font_bold = pygame.font.Font(str(font_path), 24)
                with contextlib.suppress(Exception):
                    self.font_bold.set_bold(True)
                with contextlib.suppress(Exception):
                    self.small_font_bold.set_bold(True)
            else:
                self.font_bold = pygame.font.SysFont(None, 32, bold=True)
                self.small_font_bold = pygame.font.SysFont(None, 24, bold=True)
        except Exception:
            self.font_bold = self.font
            self.small_font_bold = self.small_font

        # Fixed-width digit cell (font digits are not guaranteed monospaced).
        self._digit_cell_w = max(
            max(self.font.size(d)[0] for d in "0123456789"),
            max(getattr(self, "font_bold", self.font).size(d)[0] for d in "0123456789"),
        )

        self._spawn_wave()

    def _toggle_fullscreen(self) -> None:
        try:
            if not self._is_fullscreen:
                self.window = pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                self._is_fullscreen = True
            else:
                self.window = pygame.display.set_mode(START_WINDOW_SIZE, pygame.NOFRAME)
                self._is_fullscreen = False
        except Exception:
            return

    def _blit_fixed_digits(
        self,
        *,
        font: pygame.font.Font,
        digits: str,
        color: tuple[int, int, int],
        right_x: int,
        center_y: int,
        cell_w: int,
    ) -> None:
        # Render each digit into a fixed-width cell so columns line up even with
        # proportional fonts.
        s = "".join(ch for ch in str(digits) if ch.isdigit())
        if not s:
            return
        total_w = int(cell_w) * len(s)
        left_x = int(right_x) - total_w
        for i, ch in enumerate(s):
            surf = font.render(ch, True, color)
            cell_left = left_x + i * int(cell_w)
            x = cell_left + (int(cell_w) - surf.get_width()) // 2
            y = int(center_y) - surf.get_height() // 2
            self.screen.blit(surf, (x, y))

    def _make_starfield(self, *, count: int, speed_range: tuple[float, float]) -> list[Star]:
        lo, hi = speed_range
        out: list[Star] = []
        for _ in range(max(0, int(count))):
            size = 1 if random.random() < 0.75 else 2
            out.append(
                Star(
                    x=random.uniform(0.0, float(LOGICAL_W - 1)),
                    y=random.uniform(0.0, float(LOGICAL_H - 1)),
                    speed=random.uniform(float(lo), float(hi)),
                    size=int(size),
                )
            )
        return out

    def _update_starfield(self, stars: list[Star], dt: float) -> None:
        if not stars:
            return
        for s in stars:
            s.y += s.speed * dt
            if s.y >= LOGICAL_H:
                s.y -= LOGICAL_H
                s.x = random.uniform(0.0, float(LOGICAL_W - 1))

    def _draw_starfield(self, stars: list[Star], *, color: tuple[int, int, int]) -> None:
        # Keep it cheap: 1–2px squares.
        for s in stars:
            x = int(s.x)
            y = int(s.y)
            if s.size <= 1:
                if 0 <= x < LOGICAL_W and 0 <= y < LOGICAL_H:
                    self.screen.set_at((x, y), color)
            else:
                pygame.draw.rect(self.screen, color, pygame.Rect(x, y, 2, 2))

    def _init_high_score_starfield(self) -> None:
        # Star coordinates are normalized in [-1,1] with a depth z in (0,1].
        # Projection pushes them outward from screen center as z decreases.
        self._hs_star_spread = float(min(LOGICAL_W, LOGICAL_H)) * 0.45

        stars: list[DepthStar] = []
        count = 140  # subtle density
        for _ in range(count):
            stars.append(
                DepthStar(
                    x=random.uniform(-1.0, 1.0),
                    y=random.uniform(-1.0, 1.0),
                    z=random.uniform(0.10, 1.00),
                    spd=random.uniform(0.6, 1.2),
                    bright=random.uniform(70.0, 150.0),
                )
            )
        self._hs_stars = stars

    def _respawn_high_score_star(self, star: DepthStar) -> None:
        star.x = random.uniform(-1.0, 1.0)
        star.y = random.uniform(-1.0, 1.0)
        star.z = 1.0
        star.spd = random.uniform(0.6, 1.2)
        star.bright = random.uniform(70.0, 150.0)

    def _update_high_score_starfield(self, dt: float) -> None:
        if not self._hs_stars:
            self._init_high_score_starfield()

        # Speed is in "depth units" per second (small = subtle)
        base_speed = 0.085
        cx = float(LOGICAL_W) * 0.5
        cy = float(LOGICAL_H) * 0.5
        spread = float(self._hs_star_spread or 400.0)

        margin = 60.0
        for s in self._hs_stars:
            s.z = float(s.z) - dt * base_speed * float(s.spd)
            if s.z <= 0.06:
                self._respawn_high_score_star(s)
                continue

            # If it drifts off-screen, recycle it.
            px = cx + (float(s.x) / float(s.z)) * spread
            py = cy + (float(s.y) / float(s.z)) * spread
            if px < -margin or px > (float(LOGICAL_W) + margin) or py < -margin or py > (float(LOGICAL_H) + margin):
                self._respawn_high_score_star(s)

    def _draw_high_score_starfield(self) -> None:
        stars = self._hs_stars or []
        if not stars:
            return

        cx = float(LOGICAL_W) * 0.5
        cy = float(LOGICAL_H) * 0.5
        spread = float(self._hs_star_spread or 400.0)
        base_r = 1

        for s in stars:
            z = float(s.z) if float(s.z) > 0.0 else 1.0
            px = cx + (float(s.x) / z) * spread
            py = cy + (float(s.y) / z) * spread
            ix, iy = int(px), int(py)

            # Brightness and size ramp slightly as stars get "closer" (smaller z)
            closeness = max(0.0, min(1.0, 1.0 - z))
            intensity = int(max(35.0, min(185.0, float(s.bright) + closeness * 60.0)))
            col = (intensity, intensity, intensity)
            r = base_r + (1 if closeness > 0.70 else 0)

            with contextlib.suppress(Exception):
                pygame.draw.circle(self.screen, col, (ix, iy), r)

    def _begin_warp(self, *, center: pygame.Vector2 | None = None, play_sound: bool = True) -> None:
        # Try to match animation duration to the warp sound length.
        if play_sound:
            with contextlib.suppress(Exception):
                snd = self.assets.sound(WARP_SOUND_FILENAME)
                try:
                    self._warp_duration = max(0.2, float(snd.get_length()))
                except Exception:
                    self._warp_duration = 1.0

        self._warp_timer = float(self._warp_duration)
        self._warp_rays.clear()

        if center is None:
            self._warp_center = pygame.Vector2(LOGICAL_W * 0.5, LOGICAL_H * 0.5)
        else:
            self._warp_center = pygame.Vector2(center)

        if play_sound:
            # Use the requested warp sound.
            try:
                self.assets.sound(WARP_SOUND_FILENAME).play()
            except Exception:
                # Fallback if the preferred format isn't available/decodable.
                with contextlib.suppress(Exception):
                    self.assets.sound(WARP_SOUND_FALLBACK_FILENAME).play()
                with contextlib.suppress(Exception):
                    self.assets.sound("hyperjump.ogg").play()

        # Rays start near center and streak outward.
        ray_count = 140
        for _ in range(ray_count):
            ang = random.uniform(0.0, math.tau)
            base_r = random.uniform(0.0, 70.0)
            travel = random.uniform(520.0, 1050.0)
            self._warp_rays.append(WarpRay(ang=float(ang), base_r=float(base_r), travel=float(travel)))

    def _update_warp(self, dt: float) -> None:
        if self._warp_timer > 0.0:
            # Keep the warp centered on the ship while it plays.
            # (Ship may drift during the between-waves intermission.)
            with contextlib.suppress(Exception):
                self._warp_center.update(self.ship.pos)
            self._warp_timer = max(0.0, self._warp_timer - dt)

    def _draw_warp(self) -> None:
        if self._warp_timer <= 0.0 or not self._warp_rays:
            return

        # Progress: 0..1
        p = 1.0 - (self._warp_timer / max(1e-6, float(self._warp_duration)))
        p = clamp(p, 0.0, 1.0)

        cx = float(self._warp_center.x)
        cy = float(self._warp_center.y)
        line_len = 10.0 + p * 70.0

        for r in self._warp_rays:
            ca = math.cos(r.ang)
            sa = math.sin(r.ang)
            rr = r.base_r + (r.travel * p)
            x = cx + ca * rr
            y = cy + sa * rr

            x0 = x - ca * line_len
            y0 = y - sa * line_len
            pygame.draw.aaline(self.screen, (255, 255, 255), (x0, y0), (x, y))

    def _make_title_asteroids(self) -> list[Asteroid]:
        # Drift slowly in the background on the title screen.
        out: list[Asteroid] = []
        count = 14
        for _ in range(count):
            r = random.random()
            if r < 0.45:
                kind = "small"
                frame = random.randrange(0, 4)
            elif r < 0.8:
                kind = "med"
                frame = random.randrange(0, 3)
            else:
                kind = "big"
                frame = random.randrange(0, 5)

            speed = random.uniform(12.0, 45.0)
            ang = random.uniform(0.0, 360.0)
            vel = pygame.Vector2(math.cos(math.radians(ang)), math.sin(math.radians(ang))) * speed
            out.append(
                Asteroid(
                    pos=pygame.Vector2(random.uniform(0, LOGICAL_W), random.uniform(0, LOGICAL_H)),
                    vel=vel,
                    angle=random.uniform(0.0, 360.0),
                    spin=random.uniform(-35.0, 35.0),
                    kind=kind,
                    frame=frame,
                    hp=1,
                )
            )
        return out

    def _load_high_score(self) -> None:
        # Legacy shim: load the top-10 table and mirror `high_score`.
        self._load_high_scores()

    def _save_high_score(self) -> None:
        # Legacy shim: save the top-10 table.
        self._save_high_scores()

    def _normalize_high_scores(self, scores: list[dict[str, object]]) -> list[dict[str, object]]:
        cleaned: list[dict[str, object]] = []
        for row in scores or []:
            if not isinstance(row, dict):
                continue
            try:
                initials = str(row.get("initials", "") or "").upper()
            except Exception:
                initials = ""
            initials = "".join(ch for ch in initials if ch.isalnum())[:3]
            try:
                score = int(row.get("score", 0) or 0)
            except Exception:
                score = 0

            # Whether the player wrapped past 9,999,999 during that run.
            wrapped = bool(row.get("wrapped", False))

            score = int(score) % SCORE_MOD
            cleaned.append({"initials": initials, "score": max(0, int(score)), "wrapped": wrapped})

        cleaned.sort(key=lambda r: int(r.get("score", 0) or 0), reverse=True)
        return cleaned[:10]

    def _load_high_scores(self) -> None:
        """Load top-10 scores from disk and migrate legacy single-high-score formats."""

        try:
            path = game_save_path(HIGH_SCORE_FILENAME)

            # Migration candidates (old filenames/locations):
            # - alongside-game save.json (previous behavior)
            # - legacy AppData save.json
            legacy_alongside = game_save_path("save.json")
            legacy_appdata = save_dir() / "save.json"

            source_was_legacy = False
            if (not path.exists()) and legacy_alongside.exists():
                path = legacy_alongside
                source_was_legacy = True
            if (not path.exists()) and legacy_appdata.exists():
                path = legacy_appdata
                source_was_legacy = True

            if not path.exists():
                self.high_scores = []
                self.high_score = 0
                return

            data = path.read_text(encoding="utf-8").strip()
            if not data:
                self.high_scores = []
                self.high_score = 0
                return

            # Legacy format: a single integer line.
            try:
                legacy = int(data)
            except Exception:
                legacy = None

            import json

            if legacy is not None:
                scores: list[dict[str, object]] = []
                if legacy > 0:
                    scores = [{"initials": "CPU", "score": int(legacy)}]
                scores = self._normalize_high_scores(scores)
                self.high_scores = scores
                self.high_score = int(scores[0]["score"]) if scores else 0
                self._save_high_scores(scores)
                return

            obj = json.loads(data)
            if not isinstance(obj, dict):
                self.high_scores = []
                self.high_score = 0
                return

            raw = obj.get("high_scores")
            scores = []
            if isinstance(raw, list):
                for row in raw:
                    if isinstance(row, dict):
                        scores.append(row)
            else:
                # Legacy JSON: {"high_score": n}
                try:
                    legacy_hs = int(obj.get("high_score", 0) or 0)
                except Exception:
                    legacy_hs = 0
                if legacy_hs > 0:
                    scores = [{"initials": "CPU", "score": int(legacy_hs)}]

            scores = self._normalize_high_scores(scores)
            self.high_scores = scores
            self.high_score = int(scores[0]["score"]) if scores else 0

            if source_was_legacy:
                # Persist into the new alongside-game location/filename.
                with contextlib.suppress(Exception):
                    self._save_high_scores(scores)
        except Exception:
            self.high_scores = []
            self.high_score = 0

    def _save_high_scores(self, scores: list[dict[str, object]] | None = None) -> None:
        try:
            if scores is None:
                scores = list(self.high_scores or [])
            scores = self._normalize_high_scores(scores)

            self.high_scores = scores
            self.high_score = int(scores[0]["score"]) if scores else 0

            path = game_save_path(HIGH_SCORE_FILENAME)
            path.parent.mkdir(parents=True, exist_ok=True)
            import json

            payload = {
                "version": 2,
                "high_score": int(self.high_score),
                "high_scores": scores,
            }
            path.write_text(json.dumps(payload), encoding="utf-8")
        except Exception:
            pass

    def _qualifies_for_high_scores(self, score: int) -> bool:
        try:
            score_i = int(score) % SCORE_MOD
        except Exception:
            score_i = 0
        if score_i <= 0:
            return False

        scores = list(self.high_scores or [])
        if len(scores) < 10:
            return True
        try:
            last = int(scores[-1].get("score", 0) or 0)
        except Exception:
            last = 0
        return score_i > last

    def _begin_initials_entry(self) -> None:
        self.state = STATE_ENTER_INITIALS
        self._initials_chars = [" ", " ", " "]
        self._initials_pos = 0
        try:
            pygame.key.start_text_input()
        except Exception:
            pass

    def _commit_high_score_entry(self) -> None:
        try:
            pygame.key.stop_text_input()
        except Exception:
            pass

        initials = "".join(self._initials_chars or [" ", " ", " "]).upper().strip()
        if not initials:
            initials = "AAA"
        initials = "".join(ch for ch in initials if ch.isalnum())[:3]

        try:
            score = int(self._entry_score)
        except Exception:
            score = 0
        score = int(score) % SCORE_MOD

        scores = list(self.high_scores or [])
        new_row = {"initials": initials, "score": max(0, int(score)), "wrapped": bool(self._entry_wrapped)}
        scores.append(new_row)

        normalized = self._normalize_high_scores(scores)
        # Highlight the row we just inserted (prefer the last match to handle duplicates).
        match = [
            i
            for i, r in enumerate(normalized)
            if str(r.get("initials", "")) == new_row["initials"]
            and int(r.get("score", 0) or 0) == int(new_row["score"])
            and bool(r.get("wrapped", False)) == bool(new_row["wrapped"])
        ]
        self._highscores_flash_index = match[-1] if match else None
        self._highscores_flash_started_ms = pygame.time.get_ticks()

        self._save_high_scores(normalized)
        self.state = STATE_HIGHSCORES

    def reset(self) -> None:
        self.score_total = 0
        self.score = 0
        self._score_wrapped_this_run = False
        self.lives = 3

        self._gameover_wait_timer = 0.0
        self._gameover_next_state = STATE_GAMEOVER

        self.no_shots_fired = 0
        self.no_shots_onscreen = 4
        self.ship_max_speed = 350.0
        self.bullet_speed = 500.0
        self.shot_damage = 1
        self.gun_type = 0
        self.gun_type2_spread = 10.0
        self.beam_type = 0
        self.ship_thrust_animation_reset = 0
        self.ship_thrust_animation_select = 0
        self.ship_powerup_type = 0
        self.ship_last_mode = 0
        self.ba_hitpoints = 1
        self.ma_hitpoints = 1
        self.sa_hitpoints = 1
        self.extra_life_next = 10000
        self.extra_life_increment = 10000
        self.wave_number = 0
        self.num_asteroids_to_spawn = 1
        self.big_ufo_next_appears = 1000
        self.small_ufo_next_appears = 10000
        self.small_ufo_accuracy_mod = -1
        self.small_ufo_accuracy = 30.0
        self.big_ufo_fire_rate = 1.0
        self.small_ufo_fire_rate = 0.8
        self._small_ufo_accuracy_base = float(self.small_ufo_accuracy)
        self._small_ufo_fire_rate_base = float(self.small_ufo_fire_rate)
        self.thump_rate = 0.8
        self.thump_rate_eol_store = self.thump_rate
        self._heartbeat_timer = self.thump_rate * 2.0
        self._heartbeat_low_timer = -1.0
        self._between_waves_timer = 0.0
        self._between_waves_text = ""
        self.big_ufo_active = True
        self.small_ufo_active = True
        self.ship.pos = pygame.Vector2(LOGICAL_W / 2, LOGICAL_H / 2)
        self.ship.vel = pygame.Vector2(0, 0)
        self.ship.angle = -90.0
        self.ship.invuln = 2.0
        self.ship.fire_cd = 0.0
        self.ship.hyperspace_cd = 0.0
        self._ship_dead_timer = 0.0
        self._ship_alive = True
        self.effects.clear()
        self.particles.clear()
        self.bullets.clear()
        self.asteroids.clear()
        self.ufos.clear()
        self.powerups.clear()
        self._stop_forcefield_loop()
        self._stop_ufo_drones()
        self._begin_warp(center=pygame.Vector2(self.ship.pos))
        self._spawn_wave()

    def _ufo_drone_channel(self, kind: str) -> pygame.mixer.Channel:
        idx = self._small_ufo_drone_channel_index if kind == "small" else self._big_ufo_drone_channel_index
        return pygame.mixer.Channel(idx)

    def _start_ufo_drone(self, kind: str) -> None:
        try:
            ch = self._ufo_drone_channel(kind)
            if ch.get_busy():
                return
            snd_name = "ssaucer.ogg" if kind == "small" else "lsaucer.ogg"
            ch.play(self.assets.sound(snd_name), loops=-1)
        except Exception:
            return

    def _stop_ufo_drone(self, kind: str) -> None:
        try:
            self._ufo_drone_channel(kind).stop()
        except Exception:
            return

    def _stop_ufo_drones(self) -> None:
        self._stop_ufo_drone("small")
        self._stop_ufo_drone("big")

    def _sync_ufo_drones(self) -> None:
        has_small = any(u.kind == "small" for u in self.ufos)
        has_big = any(u.kind == "big" for u in self.ufos)
        if has_small:
            self._start_ufo_drone("small")
        else:
            self._stop_ufo_drone("small")
        if has_big:
            self._start_ufo_drone("big")
        else:
            self._stop_ufo_drone("big")

    def _round_num(self) -> int:
        # `wave_number` increments at end-of-round. During the first playable round,
        # `wave_number` is still 0.
        return max(1, int(self.wave_number) + 1)

    def _small_ufo_aim_offset_deg(self) -> float:
        """Return the +/- aim offset (degrees) applied to small UFO shots.

        Spec:
        - For the first 5 rounds: keep current behavior.
        - Then tighten accuracy round-by-round to round 20 (perfect aim).
        """

        r = self._round_num()
        if r <= 5:
            return float(self._small_ufo_accuracy_base)
        if r >= 20:
            return 0.0

        # Linear ramp: round 6 -> near base, round 20 -> 0.
        t = (20.0 - float(r)) / 15.0  # 15 steps from 5->20
        return float(self._small_ufo_accuracy_base) * clamp(t, 0.0, 1.0)

    def _small_ufo_fire_cooldown(self) -> float:
        """Return the fire cooldown (seconds) for the small UFO this round.

        Spec:
        - Rounds < 20: unchanged.
        - Rounds 20+: fire rate increases by 2% per round, capped at 200%.
          (i.e., cooldown scales down to as low as 50% of base).
        """

        r = self._round_num()
        if r <= 20:
            return float(self._small_ufo_fire_rate_base)

        rof_mult = 1.0 + (float(r - 20) * 0.02)
        rof_mult = clamp(rof_mult, 1.0, 2.0)
        return float(self._small_ufo_fire_rate_base) / float(rof_mult)

    def _start_forcefield_loop(self) -> None:
        try:
            ch = pygame.mixer.Channel(self._forcefield_channel_index)
            if ch.get_busy():
                self._forcefield_channel = ch
                return
            snd = self.assets.sound("force-field-very-low-end.ogg")
            snd.set_volume(db_to_amp(15.0))
            ch.play(snd, loops=-1)
            self._forcefield_channel = ch
        except Exception:
            self._forcefield_channel = None

    def _stop_forcefield_loop(self) -> None:
        try:
            pygame.mixer.Channel(self._forcefield_channel_index).stop()
        except Exception:
            pass
        self._forcefield_channel = None

    def _reset_powerups(self) -> None:
        # Mirrors the ResetPowerUps function in BRoids_GameScreen1_Events.xml.
        self.beam_type = int(getattr(self, "beam_type_reset", 0))
        self.shot_damage = int(getattr(self, "shot_damage_reset", 1))
        self.gun_type = int(getattr(self, "gun_type_reset", 0))
        self.no_shots_onscreen = int(getattr(self, "no_shots_onscreen_reset", 4))
        self.ship_thrust_animation_select = int(self.ship_thrust_animation_reset)
        self.ship_powerup_type = 0

        self._ship_variant = 0
        self._ship_transform_anim = None
        self._ship_transform_t = 0.0
        self._ship_transform_target = 0
        self._ship_tilt = 0.0

    def _apply_powerup_mode(self, mode: int) -> None:
        # Mirrors the PowerUp function (modes 0..9) in BRoids_GameScreen1_Events.xml.
        self.ship_last_mode = int(mode)

        if mode == 0:
            self.no_shots_onscreen = 8
            self.beam_type = 0
            self.shot_damage = 1
            self.gun_type = 0
            self.ship_thrust_animation_select = 0
            self.ship_powerup_type = 1
        elif mode == 1:
            self.no_shots_onscreen = 8
            self.beam_type = 0
            self.shot_damage = 1
            self.gun_type = 1
            self.ship_thrust_animation_select = 1
            self.ship_powerup_type = 1
        elif mode == 2:
            self.no_shots_onscreen = 6
            self.beam_type = 2
            self.shot_damage = 3
            self.gun_type = 0
            self.ship_thrust_animation_select = 0
            self.ship_powerup_type = 1
        elif mode == 3:
            self.no_shots_onscreen = 6
            self.beam_type = 2
            self.shot_damage = 3
            self.gun_type = 1
            self.ship_thrust_animation_select = 1
            self.ship_powerup_type = 1
        elif mode == 4:
            self.no_shots_onscreen = 3
            self.beam_type = 1
            self.shot_damage = 8
            self.gun_type = 0
            self.ship_thrust_animation_select = 0
            self.ship_powerup_type = 1
        elif mode == 5:
            self.no_shots_onscreen = 3
            self.beam_type = 1
            self.shot_damage = 8
            self.gun_type = 1
            self.ship_thrust_animation_select = 1
            self.ship_powerup_type = 1
        elif mode == 6:
            self.no_shots_onscreen = 40
            self.beam_type = 3
            self.shot_damage = 8
            self.gun_type = 1
            self.ship_thrust_animation_select = 1
            self.ship_powerup_type = 1
        elif mode == 7:
            self.no_shots_onscreen = 100
            self.beam_type = 4
            self.shot_damage = 16
            self.gun_type = 2
            self.ship_thrust_animation_select = 1
            self.ship_powerup_type = 1
        elif mode == 8:
            self.no_shots_onscreen_store = int(self.no_shots_onscreen)
            self.no_shots_onscreen = 10
        elif mode == 9:
            self.no_shots_onscreen_store = int(self.no_shots_onscreen)
            self.no_shots_onscreen = 40

        # Trigger ship morph when changing between Ship0 and Ship1 variants.
        if mode in (0, 1, 2, 3, 4, 5, 6, 7):
            self._request_ship_variant(int(self.ship_thrust_animation_select))

    def _request_ship_variant(self, target: int) -> None:
        target = 0 if int(target) <= 0 else 1
        if target == self._ship_variant:
            return

        # Base -> upgraded: ShipM1, upgraded -> base: ShipC1.
        anim_name = "ShipM1" if (self._ship_variant == 0 and target == 1) else "ShipC1"
        try:
            _ = self.assets.anim(anim_name)
            self._ship_transform_anim = anim_name
            self._ship_transform_t = 0.0
            self._ship_transform_target = target
        except Exception:
            self._ship_variant = target
            self._ship_transform_anim = None
            self._ship_transform_t = 0.0
            self._ship_transform_target = target

    def _update_ship_transform(self, dt: float) -> None:
        if self._ship_transform_anim is None:
            return
        self._ship_transform_t += dt
        try:
            frames = self.assets.anim(self._ship_transform_anim).frames
        except Exception:
            frames = []

        fps = 12.0
        if not frames:
            self._ship_variant = int(self._ship_transform_target)
            self._ship_transform_anim = None
            self._ship_transform_t = 0.0
            return

        if int(self._ship_transform_t * fps) >= len(frames):
            self._ship_variant = int(self._ship_transform_target)
            self._ship_transform_anim = None
            self._ship_transform_t = 0.0

    def _maybe_spawn_powerup(self, pos: pygame.Vector2) -> None:
        # Mirrors SpawnPowerUp: 20% chance (floor(int(random(5)))==3), only one powerup at a time.
        if self.powerups:
            return
        if random.randrange(5) != 3:
            return

        if self.ship_powerup_type == 0:
            mode = int(random.randrange(0, int(self.powerup_cap)))
        else:
            mode = int(random.randrange(8, 10))
            self.ship_powerup_type = 0

        ang = random.uniform(0.0, 360.0)
        vel = vec_from_angle(ang) * 30.0
        sine_mag = 4.0 + random.uniform(0.0, 3.0)
        self.powerups.append(
            PowerUpDrop(
                pos=pygame.Vector2(pos),
                vel=vel,
                mode=mode,
                hp=6,
                ttl=16.0,
                sine_phase=random.uniform(0.0, math.tau),
                sine_mag=sine_mag,
            )
        )

    def _spawn_wave(self) -> None:
        for _ in range(max(1, min(8, int(self.num_asteroids_to_spawn)))):
            edge = random.choice(["top", "bottom", "left", "right"])
            if edge == "top":
                pos = pygame.Vector2(random.uniform(0, LOGICAL_W), 0)
            elif edge == "bottom":
                pos = pygame.Vector2(random.uniform(0, LOGICAL_W), LOGICAL_H)
            elif edge == "left":
                pos = pygame.Vector2(0, random.uniform(0, LOGICAL_H))
            else:
                pos = pygame.Vector2(LOGICAL_W, random.uniform(0, LOGICAL_H))

            vel = pygame.Vector2(random.uniform(-80, 80), random.uniform(-80, 80))
            if vel.length_squared() < 900:
                vel = vel.normalize() * 110

            self.asteroids.append(
                Asteroid(
                    pos=pos,
                    vel=vel,
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-90, 90),
                    kind="big",
                    frame=random.randrange(0, 5),
                    hp=int(self.ba_hitpoints),
                )
            )

    def _compute_beam_params(self) -> tuple[float, float, int, str, float]:
        # (width, height, frame, sound_base, volume_db)
        if self.beam_type == 0:
            return (7.0, 7.0, 0, "fire", 0.0)
        if self.beam_type == 1:
            return (14.0, 14.0, 0, "fire", 5.0)
        if self.beam_type == 2:
            return (25.0, 5.0, 1, "classiclaser", -10.0)
        if self.beam_type == 3:
            return (25.0, 5.0, 2, "classiclaser", -10.0)
        if self.beam_type == 4:
            return (60.0, 3.0, 3, "beamlaser", -10.0)
        return (7.0, 7.0, 0, "fire", 0.0)

    def _play_weapon_sound(self, base: str, volume_db: float) -> None:
        # base corresponds to media file name without extension.
        try:
            snd = self.assets.sound(f"{base}.ogg")
            snd.set_volume(db_to_amp(volume_db))
            snd.play()
        except Exception:
            pass

    def _change_heartbeat(self) -> None:
        self.thump_rate = max(0.08, self.thump_rate - (self.thump_rate * self.thump_rate_shorten_pct))

    def _ship_fire(self) -> None:
        if self.state != STATE_PLAY:
            return

        width, height, frame, snd_base, snd_db = self._compute_beam_params()

        # Shot cap depends on gun type in Construct.
        max_bullets = self.no_shots_onscreen
        if self.gun_type in (1, 2):
            max_bullets = self.no_shots_onscreen * 2
        player_bullets = 0
        for b in self.bullets:
            if not b.wrap:
                continue
            player_bullets += 1
            if player_bullets >= max_bullets:
                return

        dirv = vec_from_angle(self.ship.angle)
        perp = pygame.Vector2(-dirv.y, dirv.x)

        muzzle1 = self.ship.pos + dirv * 28
        muzzle2 = self.ship.pos + dirv * 24 + perp * 10
        muzzle3 = self.ship.pos + dirv * 24 - perp * 10

        ship_speed = self.ship.vel.length()
        bullet_speed = ship_speed + self.bullet_speed

        def spawn_bullet(pos: pygame.Vector2, angle: float, w: float, h: float) -> None:
            vel = vec_from_angle(angle) * bullet_speed + self.ship.vel
            self.bullets.append(
                Bullet.make(
                    pos=pygame.Vector2(pos),
                    vel=vel,
                    life=1.1,
                    angle=angle,
                    width=w,
                    height=h,
                    frame=int(frame),
                    damage=int(self.shot_damage),
                    wrap=True,
                )
            )

        if self.gun_type == 0:
            spawn_bullet(muzzle1, self.ship.angle, width, height)
        elif self.gun_type == 1:
            spawn_bullet(muzzle2, self.ship.angle, width, height)
            spawn_bullet(muzzle3, self.ship.angle, width, height)
        else:  # gun_type == 2
            spawn_bullet(muzzle1, self.ship.angle, max(2.0, width / 2.0), height)
            spawn_bullet(muzzle2, self.ship.angle - self.gun_type2_spread, width, height)
            spawn_bullet(muzzle3, self.ship.angle + self.gun_type2_spread, width, height)

        self.no_shots_fired += 1
        self._play_weapon_sound(snd_base, snd_db)

    def _maybe_award_extra_life(self) -> None:
        if self.score_total < self.extra_life_next:
            return
        if self.lives < 6:
            self.lives += 1
            with contextlib.suppress(Exception):
                self.assets.sound("life.ogg").play()
        self.extra_life_next += int(self.extra_life_increment)

    def _score_str(self, score: int) -> str:
        try:
            s = int(score)
        except Exception:
            s = 0
        s %= SCORE_MOD
        return f"{s:07d}"

    def _add_score(self, points: int) -> None:
        try:
            p = int(points)
        except Exception:
            p = 0
        if p == 0:
            return

        old_total = int(self.score_total)
        new_total = old_total + p

        # Track if we wrapped at least once this run.
        if (new_total // SCORE_MOD) > (old_total // SCORE_MOD):
            self._score_wrapped_this_run = True

        self.score_total = new_total
        self.score = int(new_total % SCORE_MOD)

        # Gameplay rules (extra lives) use the unwrapped total.
        self._maybe_award_extra_life()

    def run(self) -> None:
        """Main frame loop.

        Keeps a lightweight screen state machine (`self.state`) while updating
        gameplay, effects, and background animation at a steady 60 FPS.
        """
        running = True
        while running:
            dt = self.clock.tick(60) / 1000.0

            fire_pressed = False
            hyperspace_pressed = False

            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.MOUSEMOTION:
                    self._last_mouse_move_ms = pygame.time.get_ticks()
                    if not self._cursor_visible:
                        pygame.mouse.set_visible(True)
                        self._cursor_visible = True
                elif getattr(pygame, "WINDOWENTER", None) is not None and event.type == pygame.WINDOWENTER:
                    self._mouse_over_window = True
                    self._last_mouse_move_ms = pygame.time.get_ticks()
                    if not self._cursor_visible:
                        pygame.mouse.set_visible(True)
                        self._cursor_visible = True
                elif getattr(pygame, "WINDOWLEAVE", None) is not None and event.type == pygame.WINDOWLEAVE:
                    self._mouse_over_window = False
                    if not self._cursor_visible:
                        pygame.mouse.set_visible(True)
                        self._cursor_visible = True
                elif getattr(pygame, "WINDOWFOCUSLOST", None) is not None and event.type == pygame.WINDOWFOCUSLOST:
                    if not self._cursor_visible:
                        pygame.mouse.set_visible(True)
                        self._cursor_visible = True
                elif event.type == pygame.KEYDOWN:
                    # Display toggle (disabled during initials entry so it doesn't
                    # interfere with typing).
                    if self.state != STATE_ENTER_INITIALS and event.key == pygame.K_1:
                        self._toggle_fullscreen()
                        continue

                    if self.state == STATE_TITLE:
                        if event.key == pygame.K_ESCAPE:
                            running = False
                            continue
                        self.state = STATE_PLAY
                        self.reset()
                    elif self.state == STATE_ENTER_INITIALS:
                        if event.key == pygame.K_BACKSPACE:
                            if self._initials_pos > 0:
                                self._initials_pos = max(0, min(2, self._initials_pos - 1))
                                self._initials_chars[self._initials_pos] = " "
                        elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                            self._commit_high_score_entry()
                        elif event.key == pygame.K_ESCAPE:
                            self._commit_high_score_entry()
                    elif self.state == STATE_GAMEOVER:
                        self.state = STATE_HIGHSCORES
                    elif self.state == STATE_GAMEOVER_WAIT:
                        # Ignore input during the short game-over delay.
                        pass
                    elif self.state == STATE_HIGHSCORES:
                        self._highscores_flash_index = None
                        self.state = STATE_TITLE
                    else:
                        if event.key == pygame.K_ESCAPE:
                            running = False
                        if event.key == pygame.K_SPACE:
                            fire_pressed = True
                        if event.key in (pygame.K_h, pygame.K_RSHIFT, pygame.K_LSHIFT):
                            hyperspace_pressed = True

                elif getattr(pygame, "TEXTINPUT", None) is not None and event.type == pygame.TEXTINPUT:
                    if self.state == STATE_ENTER_INITIALS:
                        txt = getattr(event, "text", "") or ""
                        for ch in str(txt):
                            if not ch.isalnum():
                                continue
                            if self._initials_pos >= 3:
                                break
                            self._initials_chars[self._initials_pos] = ch.upper()
                            self._initials_pos += 1

            if self.state == STATE_PLAY:
                self._update_play(dt, fire_pressed=fire_pressed, hyperspace_pressed=hyperspace_pressed)
            elif self.state == STATE_GAMEOVER_WAIT:
                # Keep explosion effects animating briefly, but freeze gameplay input.
                self._update_play(dt, fire_pressed=False, hyperspace_pressed=False)
                self._stop_forcefield_loop()
                self._stop_ufo_drones()
            else:
                if self.state == STATE_TITLE:
                    self._update_title(dt)
                self._stop_forcefield_loop()
                self._stop_ufo_drones()

            # Background animation (starfield) runs on all non-title screens.
            if self.state != STATE_TITLE:
                self._update_starfield(self._stars_play, dt)
                if self.state == STATE_HIGHSCORES:
                    self._update_high_score_starfield(dt)
                self._update_warp(dt)

            # Auto-hide cursor only when over the game window and idle.
            # Use both WINDOWENTER/LEAVE (when available) and mouse focus as a safety net.
            now_ms = pygame.time.get_ticks()
            focused = False
            with contextlib.suppress(Exception):
                focused = bool(pygame.mouse.get_focused())
            should_hide = (self._mouse_over_window or focused) and (now_ms - self._last_mouse_move_ms >= self._mouse_hide_delay_ms)
            if should_hide and self._cursor_visible:
                pygame.mouse.set_visible(False)
                self._cursor_visible = False
            if (not should_hide) and (not self._cursor_visible):
                pygame.mouse.set_visible(True)
                self._cursor_visible = True

            self._draw()

    def _update_play(self, dt: float, *, fire_pressed: bool, hyperspace_pressed: bool) -> None:
        """Update gameplay simulation and one-shot effects.

        Note: during `STATE_GAMEOVER_WAIT` we intentionally early-return after
        updating only effects/particles so the ship explosion can play out.
        """
        keys = pygame.key.get_pressed()

        # Update one-shot effects
        for e in list(self.effects):
            e.update(dt)
            try:
                fc = len(self.assets.anim(e.anim_key).frames)
            except Exception:
                fc = 0
            if fc <= 0 or e.done(fc):
                with contextlib.suppress(ValueError):
                    self.effects.remove(e)

        # Update particles
        for p in list(self.particles):
            p.update(dt)
            if p.life <= 0.0:
                with contextlib.suppress(ValueError):
                    self.particles.remove(p)

        # Game over delay: let one-shot effects (ship explosion) finish, then
        # transition to initials entry (if applicable).
        if self.state == STATE_GAMEOVER_WAIT:
            self._gameover_wait_timer = max(0.0, float(self._gameover_wait_timer) - float(dt))
            if self._gameover_wait_timer <= 0.0:
                if str(self._gameover_next_state) == STATE_ENTER_INITIALS:
                    self._begin_initials_entry()
                else:
                    self.state = STATE_GAMEOVER
            return

        # Ship morph animation (Construct TransformShip)
        self._update_ship_transform(dt)

        # Heartbeat timing (Construct: every ThumpRate*2 seconds call HeartBeat,
        # which plays thumphi, waits ThumpRate, then plays thumplo).
        self._heartbeat_timer -= dt
        if self._heartbeat_timer <= 0.0:
            self._heartbeat_timer = self.thump_rate * 2.0
            self._heartbeat_low_timer = self.thump_rate
            self._play_heartbeat("thumphi.ogg")

        if self._heartbeat_low_timer >= 0.0:
            self._heartbeat_low_timer -= dt
            if self._heartbeat_low_timer <= 0.0:
                self._heartbeat_low_timer = -1.0
                self._play_heartbeat("thumplo.ogg")

        # Between-waves intermission
        if self._between_waves_timer > 0.0:
            self._between_waves_timer -= dt
            if self._between_waves_timer <= 0.0:
                self._between_waves_text = ""
                self._begin_warp(center=pygame.Vector2(self.ship.pos))
                self._spawn_wave()
            # Don't freeze the simulation during the intermission; only delay the next wave spawn.

        # Ship death/respawn timer (Construct: wait 3 seconds before RespawnShip)
        if not self._ship_alive:
            self._ship_dead_timer -= dt
            if self._ship_dead_timer <= 0.0:
                self._respawn_ship()
            # While dead, keep the world sim running but ignore ship controls/collisions.

        # Ship controls
        turn_speed = 125.0  # matches Construct RotateLeft/Right (125*dt)
        thrust_accel = 240.0
        friction = 0.985

        turning_left = bool(keys[pygame.K_LEFT] or keys[pygame.K_a])
        turning_right = bool(keys[pygame.K_RIGHT] or keys[pygame.K_d])

        # Tilt animation behavior:
        # - When held: ramp to last frame and hold.
        # - When released: play in reverse back to straight.
        target_tilt = 0.0
        if turning_left and not turning_right:
            target_tilt = -1.0
        elif turning_right and not turning_left:
            target_tilt = 1.0
        self._ship_tilt = _approach(self._ship_tilt, target_tilt, dt * self._ship_tilt_speed)

        if self._ship_alive:
            if turning_left:
                self.ship.angle -= turn_speed * dt
            if turning_right:
                self.ship.angle += turn_speed * dt

            thrusting = bool(keys[pygame.K_UP] or keys[pygame.K_w])
            if thrusting:
                self.ship.vel += vec_from_angle(self.ship.angle) * thrust_accel * dt
                with contextlib.suppress(Exception):
                    if not pygame.mixer.Channel(0).get_busy():
                        pygame.mixer.Channel(0).play(self.assets.sound("thrust.ogg"), loops=-1)
            else:
                with contextlib.suppress(Exception):
                    pygame.mixer.Channel(0).stop()
        else:
            thrusting = False
            with contextlib.suppress(Exception):
                pygame.mixer.Channel(0).stop()

        self.ship.vel *= friction
        if self.ship.vel.length() > self.ship_max_speed:
            self.ship.vel.scale_to_length(self.ship_max_speed)
        if self._ship_alive:
            self.ship.pos += self.ship.vel * dt
            self.ship.pos.x, self.ship.pos.y = wrap_pos(self.ship.pos.x, self.ship.pos.y)

        self.ship.invuln = max(0.0, self.ship.invuln - dt)
        self.ship.hyperspace_cd = max(0.0, self.ship.hyperspace_cd - dt)

        # Fire (Construct: On key pressed)
        if fire_pressed and self._ship_alive:
            self._ship_fire()

        # Hyperspace
        if hyperspace_pressed and self._ship_alive and self.ship.hyperspace_cd <= 0.0:
            self.ship.pos = pygame.Vector2(random.uniform(0, LOGICAL_W), random.uniform(0, LOGICAL_H))
            self.ship.vel *= 0.3
            self.ship.invuln = max(self.ship.invuln, 1.0)
            self.ship.hyperspace_cd = 2.0
            with contextlib.suppress(Exception):
                self.assets.sound("hyperjump.ogg").play()

        # Update bullets
        for b in list(self.bullets):
            b.update(dt)
            if not b.wrap:
                if b.pos.x < -100 or b.pos.x > LOGICAL_W + 100 or b.pos.y < -100 or b.pos.y > LOGICAL_H + 100:
                    self.bullets.remove(b)
                    continue
            if b.life <= 0:
                self.bullets.remove(b)

        # Update blockyroids
        for a in self.asteroids:
            a.update(dt)

        # Update powerups (Construct: PowerUpBase has Wrap+Fade; PowerUp has Sine+Fade)
        for p in list(self.powerups):
            p.update(dt)
            if p.ttl <= 0.0:
                self.powerups.remove(p)

        if self.powerups:
            self._start_forcefield_loop()
        else:
            self._stop_forcefield_loop()

        # Score-based UFO spawn scheduling (Construct: BigUFONextAppears/SmallUFONextAppears)
        # Use unwrapped `score_total` so wrapping doesn't break pacing.
        if self.big_ufo_active and self.score_total < 40000 and self.score_total >= self.big_ufo_next_appears:
            if not any(u.kind == "big" for u in self.ufos):
                self._spawn_ufo("big")
                self.big_ufo_active = False

        if self.small_ufo_active and self.score_total >= self.small_ufo_next_appears:
            if not any(u.kind == "small" for u in self.ufos):
                self._spawn_ufo("small")
                self.small_ufo_active = False

        for u in list(self.ufos):
            u.update(dt)
            if u.pos.x < -80 or u.pos.x > LOGICAL_W + 80:
                self.ufos.remove(u)
                if u.kind == "small":
                    self._reset_small_ufo()
                else:
                    self._reset_big_ufo()
                self._sync_ufo_drones()
                continue

            if u.fire_cd <= 0.0:
                # Construct uses fixed fire rates per UFO type.
                u.fire_cd = self._small_ufo_fire_cooldown() if u.kind == "small" else self.big_ufo_fire_rate
                to_ship = (self.ship.pos - u.pos)
                if to_ship.length_squared() > 1:
                    aim_angle = math.degrees(math.atan2(to_ship.y, to_ship.x))
                    if u.kind == "small":
                        offset = self._small_ufo_aim_offset_deg()
                        if offset != 0.0:
                            aim_angle = aim_angle + (offset * self.small_ufo_accuracy_mod)
                            self.small_ufo_accuracy_mod *= -1

                    vel = vec_from_angle(aim_angle) * 360
                    self.bullets.append(
                        Bullet.make(
                            pos=pygame.Vector2(u.pos),
                            vel=vel,
                            life=2.0,
                            angle=aim_angle,
                            width=15.0,
                            height=15.0,
                            damage=1,
                            wrap=False,
                        )
                    )
                    with contextlib.suppress(Exception):
                        self.assets.sound("sufofire.ogg" if u.kind == "small" else "bigufofire.ogg").play()

        # Collisions: bullets vs blockyroids
        for b in list(self.bullets):
            for a in list(self.asteroids):
                if (b.pos - a.pos).length_squared() <= (b.radius + a.radius) ** 2:
                    hit_pos = pygame.Vector2(b.pos)
                    with contextlib.suppress(ValueError):
                        self.bullets.remove(b)
                    self._spawn_hit_particles(hit_pos, is_player=b.wrap)
                    self._hit_asteroid(a, damage=b.damage)
                    break

        # Collisions: ship bullets vs UFOs (Construct: Bullet collides with BigUFO/SmallUFO)
        for b in list(self.bullets):
            if not b.wrap:
                continue
            for u in list(self.ufos):
                if (b.pos - u.pos).length_squared() <= (b.radius + u.radius) ** 2:
                    self._spawn_hit_particles(pygame.Vector2(b.pos), is_player=True)
                    with contextlib.suppress(ValueError):
                        self.bullets.remove(b)
                    with contextlib.suppress(ValueError):
                        self.ufos.remove(u)

                    if u.kind == "small":
                        self._add_score(1000)
                        with contextlib.suppress(Exception):
                            self.assets.sound("bangsmall.ogg").play()
                        self._reset_small_ufo()
                    else:
                        self._add_score(200)
                        with contextlib.suppress(Exception):
                            self.assets.sound("banglarge.ogg").play()
                        self._reset_big_ufo()

                    # Construct stops the corresponding saucer drone immediately on death.
                    self._sync_ufo_drones()
                    break

        # Collisions: ship bullets vs powerups (Construct: Bullet collides with PowerUpAssembly)
        for b in list(self.bullets):
            if not b.wrap:
                continue
            for p in list(self.powerups):
                if (b.pos - p.pos).length_squared() <= (b.radius + p.radius) ** 2:
                    self._spawn_hit_particles(pygame.Vector2(b.pos), is_player=True)
                    with contextlib.suppress(ValueError):
                        self.bullets.remove(b)
                    p.hp -= 1
                    with contextlib.suppress(Exception):
                        self.assets.sound("bangsmall.ogg").play()
                    with contextlib.suppress(Exception):
                        self.assets.sound("sfx5.ogg").play()
                    if p.hp <= 0:
                        self._add_score(int(self.powerup_value))
                        with contextlib.suppress(Exception):
                            self.assets.sound("bangsmall.ogg").play()
                        with contextlib.suppress(ValueError):
                            self.powerups.remove(p)
                    break

        # Collisions: ship vs blockyroids/ufo bullets
        if self._ship_alive and self.ship.invuln <= 0.0:
            for a in self.asteroids:
                if (self.ship.pos - a.pos).length_squared() <= (self.ship.radius + a.radius) ** 2:
                    self._kill_ship()
                    break

            for b in list(self.bullets):
                if not b.wrap:  # UFO bullet
                    if (self.ship.pos - b.pos).length_squared() <= (self.ship.radius + b.radius) ** 2:
                        self._spawn_hit_particles(pygame.Vector2(b.pos), is_player=False)
                        self.bullets.remove(b)
                        self._kill_ship()
                        break

        # Collisions: ship vs powerups
        for p in list(self.powerups):
            if (self.ship.pos - p.pos).length_squared() <= (self.ship.radius + p.radius) ** 2:
                self._apply_powerup_mode(p.mode)
                with contextlib.suppress(Exception):
                    self.assets.sound("powerup-3.ogg").play()
                with contextlib.suppress(ValueError):
                    self.powerups.remove(p)
                break

        # Only trigger end-of-wave once; during the between-waves timer we intentionally
        # have zero blockyroids but should not keep incrementing rounds.
        if (not self.asteroids) and self._between_waves_timer <= 0.0:
            self._end_of_wave()

        self._maybe_award_extra_life()

        # Keep looping drones in sync with active UFO presence.
        self._sync_ufo_drones()

    def _bullet_glow_color(self, *, is_player: bool) -> tuple[int, int, int]:
        if not is_player:
            return (255, 140, 80)
        # Player bullets: slightly cyan/white.
        return (140, 230, 255)

    def _bullet_glow_layers(
        self,
        surf: pygame.Surface,
        *,
        frame: int,
        is_player: bool,
        color: tuple[int, int, int],
    ) -> list[pygame.Surface]:
        # Build a tight gradient around the *shape* of the bullet by taking its alpha mask
        # and drawing 2-3 slightly scaled copies with decreasing alpha. This keeps the glow
        # only a few pixels outside the sprite, instead of a big halo.
        w, h = surf.get_width(), surf.get_height()
        cache_key = (int(w), int(h), int(frame), bool(is_player), color)
        cached = self._glow_cache.get(cache_key)
        if cached is not None:
            return cached

        try:
            mask = pygame.mask.from_surface(surf)
            base = mask.to_surface(setcolor=(color[0], color[1], color[2], 255), unsetcolor=(0, 0, 0, 0))
            base = base.convert_alpha()
        except Exception:
            self._glow_cache[cache_key] = []
            return []

        layers: list[pygame.Surface] = []

        # Small expansions only: roughly +2px, +4px around the bullet.
        for scale, alpha in ((1.18, 80), (1.33, 35)):
            nw = max(1, int(round(w * scale)))
            nh = max(1, int(round(h * scale)))
            layer = pygame.transform.smoothscale(base, (nw, nh))
            layer.set_alpha(alpha)
            layers.append(layer)

        self._glow_cache[cache_key] = layers
        return layers

    def _spawn_hit_particles(self, pos: pygame.Vector2, *, is_player: bool) -> None:
        color = self._bullet_glow_color(is_player=is_player)
        count = 14 if is_player else 10
        for _ in range(count):
            ang = random.uniform(0.0, math.tau)
            spd = random.uniform(80.0, 240.0) * (1.15 if is_player else 1.0)
            vel = pygame.Vector2(math.cos(ang), math.sin(ang)) * spd
            life = random.uniform(0.18, 0.45)
            self.particles.append(
                Particle(
                    pos=pygame.Vector2(pos),
                    vel=vel,
                    life=life,
                    max_life=life,
                    radius=random.uniform(1.5, 3.5),
                    color=color,
                )
            )

    def _spawn_ship_death_particles(self, pos: pygame.Vector2) -> None:
        # Orangy-yellow burst on ship destruction (visual only).
        color = (255, 210, 90)
        for _ in range(42):
            ang = random.uniform(0.0, math.tau)
            spd = random.uniform(90.0, 420.0)
            vel = pygame.Vector2(math.cos(ang), math.sin(ang)) * spd
            life = random.uniform(0.35, 0.85)
            self.particles.append(
                Particle(
                    pos=pygame.Vector2(pos),
                    vel=vel,
                    life=life,
                    max_life=life,
                    radius=random.uniform(2.0, 5.0),
                    color=color,
                )
            )

    def _end_of_wave(self) -> None:
        self.wave_number += 1
        self.num_asteroids_to_spawn = min(8, self.num_asteroids_to_spawn + 1)
        self.thump_rate = self.thump_rate_eol_store
        self._between_waves_text = f"COMPLETED ROUND {self.wave_number}"
        self._between_waves_timer = 3.0
        # Clear active UFOs and reset thresholds
        self.ufos.clear()
        self._stop_ufo_drones()
        self._reset_big_ufo()
        self._reset_small_ufo()

    def _spawn_ufo(self, kind: str) -> None:
        y = random.uniform(80, LOGICAL_H - 80)
        left_to_right = random.choice([True, False])
        x = -50 if left_to_right else LOGICAL_W + 50
        vel = pygame.Vector2(140 if left_to_right else -140, random.uniform(-20, 20))
        self.ufos.append(UFO(pos=pygame.Vector2(x, y), vel=vel, fire_cd=0.2, kind=kind))
        self._sync_ufo_drones()

    def _reset_small_ufo(self) -> None:
        self.small_ufo_next_appears = int(self.score_total + math.floor(random.uniform(4300, 5001)))
        self.small_ufo_active = True

    def _reset_big_ufo(self) -> None:
        self.big_ufo_next_appears = int(self.score_total + math.floor(random.uniform(2200, 4001)))
        self.big_ufo_active = True

    def _play_heartbeat(self, name: str) -> None:
        try:
            ch = pygame.mixer.Channel(self._heartbeat_channel_index)
            snd = self.assets.sound(name)
            snd.set_volume(0.75)
            ch.play(snd)
        except Exception:
            return

    def _respawn_ship(self) -> None:
        # Mirrors Construct RespawnShip (random position + flash invulnerability).
        self._ship_alive = True
        self.ship.pos = pygame.Vector2(random.uniform(200, 1000), random.uniform(100, 500))
        self.ship.vel = pygame.Vector2(0, 0)
        self.ship.angle = -90.0
        self.ship.invuln = max(self.ship.invuln, 3.0)
        self._ship_tilt = 0.0

    def _hit_asteroid(self, a: Asteroid, *, damage: int) -> None:
        a.hp -= max(1, int(damage))
        if a.hp > 0:
            return

        self.asteroids.remove(a)
        self._change_heartbeat()
        if a.kind == "big":
            self._add_score(20)
            with contextlib.suppress(Exception):
                self.assets.sound("banglarge.ogg").play()
            self._split_asteroid(a, "med", 2)
        elif a.kind == "med":
            self._add_score(50)
            with contextlib.suppress(Exception):
                self.assets.sound("bangmedium.ogg").play()
            self._split_asteroid(a, "small", 2)
        else:
            self._add_score(100)
            with contextlib.suppress(Exception):
                self.assets.sound("bangsmall.ogg").play()
            self._maybe_spawn_powerup(a.pos)

    def _split_asteroid(self, a: Asteroid, new_kind: str, count: int) -> None:
        for _ in range(count):
            vel = pygame.Vector2(a.vel)
            vel.rotate_ip(random.uniform(-35, 35))
            vel *= random.uniform(1.15, 1.45)
            self.asteroids.append(
                Asteroid(
                    pos=pygame.Vector2(a.pos),
                    vel=vel,
                    angle=random.uniform(0, 360),
                    spin=random.uniform(-120, 120),
                    kind=new_kind,
                    frame=(
                        random.randrange(0, 5)
                        if new_kind == "big"
                        else (random.randrange(0, 3) if new_kind == "med" else random.randrange(0, 4))
                    ),
                    hp=int(self.ma_hitpoints if new_kind == "med" else self.sa_hitpoints),
                )
            )

    def _kill_ship(self) -> None:
        """Handle ship death, including last-life game-over transition."""
        if not self._ship_alive:
            return

        # Mirrors Construct ShipCollision + BlowUpShip at a high level.
        self.lives -= 1
        self._reset_powerups()

        # Stop thrust immediately.
        with contextlib.suppress(Exception):
            pygame.mixer.Channel(0).stop()

        # Play ship hit/explosion SFX (Construct uses bangSmall here).
        with contextlib.suppress(Exception):
            self.assets.sound("bangsmall.ogg").play()

        # Spawn explosion visuals (Construct spawns ShipExplosion + ExplodeShip)
        self._spawn_ship_death_particles(pygame.Vector2(self.ship.pos))
        self.effects.append(SpriteEffect(pos=pygame.Vector2(self.ship.pos), angle=self.ship.angle, anim_key="t52:Default", fps=18.0))
        # ShipExplosion is a static image; treat it as a 1-frame effect.
        self.effects.append(SpriteEffect(pos=pygame.Vector2(self.ship.pos), angle=self.ship.angle, anim_key="t12:Default", fps=1.0))

        # Hide/disable ship for a short delay before respawn.
        self._ship_alive = False
        self._ship_dead_timer = 3.0
        self.ship.invuln = 0.0
        self._ship_tilt = 0.0
        if self.lives <= 0:
            # Enter a brief delay state so the ship can explode before prompting
            # for initials (or showing the game-over screen).
            self.state = STATE_GAMEOVER_WAIT
            self._gameover_wait_timer = 2.0
            with contextlib.suppress(Exception):
                self.assets.sound("gameover1.ogg").play()

            qualifies = bool(self._qualifies_for_high_scores(int(self.score)))
            if qualifies:
                self._gameover_next_state = STATE_ENTER_INITIALS
                self._entry_score = int(self.score)
                self._entry_wrapped = bool(self._score_wrapped_this_run)
            else:
                self._gameover_next_state = STATE_GAMEOVER
                # Still keep `high_score` accurate for the title display.
                if int(self.score) > int(self.high_score):
                    self.high_score = int(self.score)
                    self._save_high_scores()

            # Ensure looping background SFX are stopped on game-over.
            self._stop_forcefield_loop()
            self._stop_ufo_drones()

    def _draw(self) -> None:
        self.screen.fill((0, 0, 0))

        if self.state == STATE_TITLE:
            self._draw_title()
        elif self.state == STATE_HIGHSCORES:
            self._draw_highscores()
        else:
            self._draw_play()
            if self.state in (STATE_GAMEOVER_WAIT, STATE_GAMEOVER, STATE_ENTER_INITIALS):
                self._draw_gameover()

        # Letterbox scale logical canvas into the current window
        win_w, win_h = self.window.get_size()
        scale = min(win_w / LOGICAL_W, win_h / LOGICAL_H)
        scale = clamp(scale, 0.1, 32.0)
        target_w = max(1, int(LOGICAL_W * scale))
        target_h = max(1, int(LOGICAL_H * scale))
        scaled = pygame.transform.smoothscale(self.screen, (target_w, target_h))

        self.window.fill((0, 0, 0))
        ox = (win_w - target_w) // 2
        oy = (win_h - target_h) // 2
        self.window.blit(scaled, (ox, oy))
        pygame.display.flip()

    def _draw_title(self) -> None:
        safe = pygame.Rect(40, 30, LOGICAL_W - 80, LOGICAL_H - 60)

        # Background animated blockyroids
        for a in self.title_asteroids:
            try:
                if a.kind == "big":
                    keys = ["BA1", "BA2", "BA3", "BA4", "BA5"]
                elif a.kind == "med":
                    keys = ["MA1", "MA2", "MA3"]
                else:
                    keys = ["SA1", "SA2", "SA3", "SA4"]
                key = keys[a.frame % len(keys)]
                sprite = self.assets.anim(key).frames[0]
                rotated = pygame.transform.rotozoom(sprite, -a.angle, 1.0)
                rect = rotated.get_rect(center=(a.pos.x, a.pos.y))
                self.screen.blit(rotated, rect)
            except Exception:
                continue

        try:
            # Logo object uses a 'Default' animation; this is namespaced to avoid collisions.
            logo_anim = self.assets.anim("t53:Default")
            frames = logo_anim.frames
            # Construct animations advance on time; match roughly with a simple fixed rate.
            frame_i = int(pygame.time.get_ticks() / 120) % max(1, len(frames))
            logo_src = frames[frame_i]
            max_w = safe.width
            max_h = int(safe.height * 0.42)
            s = _fit_scale(logo_src.get_width(), logo_src.get_height(), max_w, max_h)
            if s < 1.0:
                logo = pygame.transform.smoothscale(
                    logo_src,
                    (max(1, int(logo_src.get_width() * s)), max(1, int(logo_src.get_height() * s))),
                )
            else:
                logo = logo_src
            rect = logo.get_rect(center=(safe.centerx, safe.top + max_h // 2))
            self.screen.blit(logo, rect)
        except Exception:
            pass

        # Title text block (kept within safe area, wrapped)
        press = self.font.render("Press any key", True, (255, 255, 255))
        press_y = int(safe.top + safe.height * 0.54)
        self.screen.blit(press, press.get_rect(center=(safe.centerx, press_y)))

        # Move the instruction block down by ~1 line while keeping it within the safe area.
        line_h = self.small_font.get_linesize() + 4
        down = int(line_h * 1)
        instr_rect = pygame.Rect(safe.left, safe.bottom - 90 + down, safe.width, max(1, 90 - down))
        draw_wrapped(
            self.screen,
            font=self.small_font,
            text="Arrows/WASD: move  Space: fire  Shift/H: hyperspace",
            color=(200, 200, 200),
            rect=instr_rect,
            align="center",
        )

    def _update_title(self, dt: float) -> None:
        # Simple looping drift to match the Construct-style animated title background.
        for a in self.title_asteroids:
            a.update(dt)

    def _draw_gameover(self) -> None:
        t = self.font.render("GAME OVER", True, (255, 80, 80))
        cy = LOGICAL_H // 2
        self.screen.blit(t, t.get_rect(center=(LOGICAL_W // 2, cy - 30)))

        if self.state == STATE_ENTER_INITIALS:
            prompt = self.small_font.render("Enter initials", True, (200, 200, 200))
            self.screen.blit(prompt, prompt.get_rect(center=(LOGICAL_W // 2, cy + 10)))

            chars = list(self._initials_chars or [" ", " ", " "])
            while len(chars) < 3:
                chars.append(" ")
            chars = chars[:3]
            caret_pos = max(0, min(2, int(self._initials_pos)))

            shown: list[str] = []
            for i, ch in enumerate(chars):
                if ch == " ":
                    ch = "_"
                shown.append(ch)
            # Simple caret marker by brightening the current slot (draw as brackets).
            shown[caret_pos] = f"[{shown[caret_pos]}]"
            entry = " ".join(shown)

            entry_surf = self.font.render(entry, True, (255, 255, 255))
            self.screen.blit(entry_surf, entry_surf.get_rect(center=(LOGICAL_W // 2, cy + 54)))

            score_surf = self.small_font.render(f"Score: {self._score_str(int(self._entry_score))}", True, (200, 200, 200))
            self.screen.blit(score_surf, score_surf.get_rect(center=(LOGICAL_W // 2, cy + 92)))

            hint = self.small_font.render("Enter: save   Backspace: edit", True, (200, 200, 200))
            self.screen.blit(hint, hint.get_rect(center=(LOGICAL_W // 2, cy + 122)))
        elif self.state == STATE_GAMEOVER:
            prompt = self.small_font.render("Press any key", True, (200, 200, 200))
            self.screen.blit(prompt, prompt.get_rect(center=(LOGICAL_W // 2, cy + 20)))
        else:
            # gameover_wait: show only the GAME OVER label during the delay.
            return

    def _draw_highscores(self) -> None:
        safe = pygame.Rect(40, 30, LOGICAL_W - 80, LOGICAL_H - 60)

        # PythonBlockyroids-style starfield background
        self._draw_high_score_starfield()

        header = self.font.render("HIGH SCORES", True, (255, 255, 255))
        self.screen.blit(header, header.get_rect(center=(safe.centerx, safe.top + 50)))

        entries = list(self.high_scores or [])
        while len(entries) < 10:
            entries.append({"initials": "---", "score": 0})
        entries = entries[:10]

        # Two columns of 5, centered.
        font_norm = self.font
        font_bold = getattr(self, "font_bold", self.font)
        line_h = max(font_norm.get_linesize(), font_bold.get_linesize()) + 6
        start_y = safe.top + 120
        col_gap = 120
        col_w = (safe.width - col_gap) // 2
        left_left = safe.left
        right_left = safe.left + col_w + col_gap

        rank_w = max(font_norm.size("10.")[0], font_bold.size("10.")[0])
        init_w = max(font_norm.size("WWW")[0], font_bold.size("WWW")[0])
        score_w = max(font_norm.size("9999999")[0], font_bold.size("9999999")[0])
        inner_gap = 18
        if rank_w + init_w + score_w + (inner_gap * 2) > col_w:
            inner_gap = max(8, int((col_w - (rank_w + init_w + score_w)) / 2))

        for i in range(10):
            row = entries[i]
            rank = i + 1
            try:
                initials = str(row.get("initials", "") or "")
            except Exception:
                initials = ""
            initials = "".join(ch for ch in initials.upper() if ch.isalnum())[:3] or "---"
            try:
                score = int(row.get("score", 0) or 0)
            except Exception:
                score = 0

            wrapped = bool(row.get("wrapped", False))
            color = (255, 80, 80) if wrapped else (255, 255, 255)

            row_font = font_norm
            if self._highscores_flash_index is not None and i == self._highscores_flash_index and i < len(self.high_scores or []):
                # Slow pulse to make the newly entered row easier to spot.
                t = max(0.0, (pygame.time.get_ticks() - int(self._highscores_flash_started_ms)) / 1000.0)
                period_s = 1.8 / 1.3
                pulse01 = 0.5 * (1.0 + math.sin(t * math.tau / period_s))
                bright = 0.55 + 0.45 * pulse01
                color = (int(color[0] * bright), int(color[1] * bright), int(color[2] * bright))
                if pulse01 > 0.5:
                    row_font = font_bold

            col_left = left_left if i < 5 else right_left
            y = start_y + (i % 5) * line_h

            rank_s = row_font.render(f"{rank:>2}.", True, color)
            rank_r = rank_s.get_rect()
            rank_r.right = col_left + rank_w
            rank_r.centery = y
            self.screen.blit(rank_s, rank_r)

            init_s = row_font.render(f"{initials:<3}", True, color)
            init_box_left = col_left + rank_w + inner_gap
            init_box = pygame.Rect(init_box_left, y - (line_h // 2), init_w, line_h)
            init_r = init_s.get_rect(center=init_box.center)
            self.screen.blit(init_s, init_r)

            score_s = row_font.render(self._score_str(score), True, color)
            score_right = col_left + col_w
            # Use fixed-width digit cells for perfect vertical alignment.
            self._blit_fixed_digits(
                font=row_font,
                digits=self._score_str(score),
                color=color,
                right_x=int(score_right),
                center_y=int(y),
                cell_w=int(self._digit_cell_w),
            )

        hint = self.small_font.render("Press any key", True, (200, 200, 200))
        self.screen.blit(hint, hint.get_rect(center=(safe.centerx, safe.bottom - 40)))

    def _draw_play(self) -> None:
        # Dim starfield background
        self._draw_starfield(self._stars_play, color=(200, 200, 200))
        self._draw_warp()

        # Blockyroids
        for a in self.asteroids:
            try:
                if a.kind == "big":
                    keys = ["BA1", "BA2", "BA3", "BA4", "BA5"]
                elif a.kind == "med":
                    keys = ["MA1", "MA2", "MA3"]
                else:
                    keys = ["SA1", "SA2", "SA3", "SA4"]

                key = keys[a.frame % len(keys)]
                sprite = self.assets.anim(key).frames[0]
            except Exception:
                continue

            rotated = pygame.transform.rotozoom(sprite, -a.angle, 1.0)
            rect = rotated.get_rect(center=(a.pos.x, a.pos.y))
            self.screen.blit(rotated, rect)

        # UFOs
        for u in self.ufos:
            try:
                # UFO objects are separate types with a 'Default' animation; namespaced here.
                key = "t27:Default" if u.kind == "small" else "t26:Default"
                frames = self.assets.anim(key).frames
                if frames:
                    # Time-based frame cycling is smoother than mapping from angle.
                    fps = 26.0 if u.kind == "small" else 22.0
                    fi = int(u.anim_t * fps) % len(frames)
                    sprite = frames[fi]
                else:
                    continue
            except Exception:
                continue
            rect = sprite.get_rect(center=(u.pos.x, u.pos.y))
            self.screen.blit(sprite, rect)

        # Bullets
        for b in self.bullets:
            try:
                bullet_frames = self.assets.anim("Default").frames
                src = bullet_frames[int(b.frame) % max(1, len(bullet_frames))]
                surf = pygame.transform.smoothscale(src, (max(1, int(b.width)), max(1, int(b.height))))
            except Exception:
                surf = pygame.Surface((max(1, int(b.width)), max(1, int(b.height))), pygame.SRCALPHA)
                pygame.draw.rect(surf, (255, 255, 255), surf.get_rect())

            # Tight gradient glow (behind bullet)
            try:
                glow_color = self._bullet_glow_color(is_player=b.wrap)
                layers = self._bullet_glow_layers(surf, frame=int(b.frame), is_player=b.wrap, color=glow_color)
                for layer in layers:
                    grow = pygame.transform.rotozoom(layer, -b.angle, 1.0)
                    grect = grow.get_rect(center=(b.pos.x, b.pos.y))
                    self.screen.blit(grow, grect, special_flags=pygame.BLEND_ADD)
            except Exception:
                pass

            rot = pygame.transform.rotozoom(surf, -b.angle, 1.0)
            rect = rot.get_rect(center=(b.pos.x, b.pos.y))
            self.screen.blit(rot, rect)

        # Impact particles
        if self.particles:
            for p in self.particles:
                a = p.alpha()
                if a <= 0:
                    continue
                r = max(1, int(p.radius))
                s = pygame.Surface((r * 2 + 2, r * 2 + 2), pygame.SRCALPHA)
                pygame.draw.circle(s, (p.color[0], p.color[1], p.color[2], a), (r + 1, r + 1), r)
                self.screen.blit(s, (p.pos.x - (r + 1), p.pos.y - (r + 1)), special_flags=pygame.BLEND_ADD)

        # Powerups
        if self.powerups:
            t = pygame.time.get_ticks() / 1000.0
            for p in self.powerups:
                y = p.pos.y + p.y_offset(t)
                a = p.alpha()
                try:
                    key = f"P{int(p.mode)}"
                    max_side = POWERUP_DRAW_SIZE
                    # P9's source frames have more padding; boost it slightly so it
                    # reads consistently with the other powerups.
                    if int(p.mode) == 9:
                        max_side = int(round(POWERUP_DRAW_SIZE * 1.35))
                    sprite = self.assets.scaled_anim_frame(
                        key,
                        frame_index=int(pygame.time.get_ticks() / 250),
                        max_side=max_side,
                    )
                    if a < 255:
                        sprite = sprite.copy()
                        sprite.set_alpha(a)
                    rect = sprite.get_rect(center=(p.pos.x, y))
                    self.screen.blit(sprite, rect)
                except Exception:
                    surf = pygame.Surface((60, 60), pygame.SRCALPHA)
                    pygame.draw.circle(surf, (80, 220, 255, a), (30, 30), 26)
                    rect = surf.get_rect(center=(p.pos.x, y))
                    self.screen.blit(surf, rect)

        # Ship
        if self.state == STATE_PLAY and self._ship_alive:
            try:
                sprite: pygame.Surface

                if self._ship_transform_anim is not None:
                    anim = self.assets.anim(self._ship_transform_anim).frames
                    fps = 12.0
                    fi = min(len(anim) - 1, max(0, int(self._ship_transform_t * fps)))
                    sprite = anim[fi]
                else:
                    idx = int(self._ship_variant)
                    base_key = f"Ship{idx}"
                    thrust_key = f"ShipThrust{idx}"
                    base = self.assets.anim(base_key).frames[0]
                    thrust_anim = self.assets.anim(thrust_key).frames
                    thrust = thrust_anim[int(pygame.time.get_ticks() / 90) % max(1, len(thrust_anim))]
                    keys = pygame.key.get_pressed()
                    thrusting = bool(keys[pygame.K_UP] or keys[pygame.K_w])

                    # Tilt animation: uses non-looping frame selection based on `_ship_tilt`.
                    if abs(self._ship_tilt) > 1e-3:
                        turning_left = self._ship_tilt < 0.0
                        if int(self.gun_type) == 0:
                            turn_key = "RotateLeft" if turning_left else "RotateRight"
                        else:
                            turn_key = "RotateLeftT" if turning_left else "RotateRightT"
                        turn_frames = self.assets.anim(turn_key).frames
                        if len(turn_frames) <= 1:
                            sprite = turn_frames[0] if turn_frames else base
                        else:
                            # 0..1 maps to first..last frame.
                            t = min(1.0, max(0.0, abs(self._ship_tilt)))
                            fi = int(round(t * (len(turn_frames) - 1)))
                            sprite = turn_frames[fi]
                    else:
                        sprite = thrust if thrusting else base
                rotated = pygame.transform.rotozoom(sprite, -self.ship.angle, 1.0)
                # invuln blink
                if self.ship.invuln <= 0.0 or int(pygame.time.get_ticks() / 120) % 2 == 0:
                    rect = rotated.get_rect(center=(self.ship.pos.x, self.ship.pos.y))
                    self.screen.blit(rotated, rect)
            except Exception:
                pass

        # Effects (explosions)
        for e in self.effects:
            try:
                anim = self.assets.anim(e.anim_key)
                fi = e.frame_index(len(anim.frames))
                src = anim.frames[fi]
                # ExplodeShip frames are huge (512x512); scale to match ship size.
                max_side = 160 if e.anim_key == "t52:Default" else max(src.get_width(), src.get_height())
                if e.anim_key == "t52:Default":
                    sprite = self.assets.scaled_anim_frame(e.anim_key, frame_index=fi, max_side=max_side)
                else:
                    sprite = src
                rot = pygame.transform.rotozoom(sprite, -e.angle, 1.0)
                rect = rot.get_rect(center=(e.pos.x, e.pos.y))
                self.screen.blit(rot, rect)
            except Exception:
                continue

        # HUD
        hud_y = 12
        gap = 8

        # SCORE block (label + value) centered as a whole.
        score_label = self.font.render("SCORE:", True, (255, 255, 255))
        score_value = self.font.render(self._score_str(int(self.score)), True, (255, 255, 255))
        score_total_w = score_label.get_width() + gap + score_value.get_width()
        score_left = (LOGICAL_W - score_total_w) // 2
        self.screen.blit(score_label, (score_left, hud_y))
        self.screen.blit(score_value, (score_left + score_label.get_width() + gap, hud_y))

        # HIGH SCORE line (smaller font) below SCORE.
        # Spec note: requested "half height" but also "3/4 height"; we use `small_font` (3/4 of main).
        high_y = hud_y + self.font.get_linesize() - 4
        high_label = self.small_font.render("HIGH:", True, (200, 200, 200))
        high_value = self.small_font.render(self._score_str(int(self.high_score)), True, (200, 200, 200))
        high_total_w = high_label.get_width() + gap + high_value.get_width()
        high_left = (LOGICAL_W - high_total_w) // 2
        self.screen.blit(high_label, (high_left, high_y))
        self.screen.blit(high_value, (high_left + high_label.get_width() + gap, high_y + 1))

        # LIVES label fixed top-left; value drawn to the right.
        lives_label = self.font.render("LIVES:", True, (255, 255, 255))
        self.screen.blit(lives_label, (20, hud_y))
        lives_value = self.font.render(str(max(0, int(self.lives))), True, (255, 255, 255))
        self.screen.blit(lives_value, (20 + lives_label.get_width() + gap, hud_y))

        if self._between_waves_text:
            t = self.font.render(self._between_waves_text, True, (255, 255, 255))
            self.screen.blit(t, t.get_rect(center=(LOGICAL_W // 2, LOGICAL_H // 2)))


def main() -> int:
    pygame.init()
    pygame.mixer.init()
    with contextlib.suppress(Exception):
        pygame.mixer.set_num_channels(32)
        # Reserve 0-4 for: thrust, small drone, big drone, forcefield, heartbeat.
        pygame.mixer.set_reserved(5)

    # Chromeless window; we letterbox-scale internally.
    screen = pygame.display.set_mode((960, 540), pygame.NOFRAME)
    pygame.display.set_caption("Blockyroids (Native)")

    try:
        try:
            Game(screen).run()
        except KeyboardInterrupt:
            return 0
        return 0
    finally:
        with contextlib.suppress(Exception):
            pygame.mixer.quit()
        pygame.quit()


if __name__ == "__main__":
    raise SystemExit(main())
