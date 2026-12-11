"""Unit and building art: loads the SVGs, recolors them per team, and caches the rasterized result."""
from __future__ import annotations

import io
import re
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import pygame

from lettuce_conquer import fieldart
from lettuce_conquer.buildings import BUILDINGS, FRAMES, INLET_FRAMES
from lettuce_conquer.terrain import DECAL_FRAME, GROUND_TILES, LAKE_FOOTPRINT, OBJECT_FRAME

UNIT_DIR = Path(__file__).parent / "assets" / "units"
BUILDING_DIR = Path(__file__).parent / "assets" / "buildings"
TERRAIN_DIR = Path(__file__).parent / "assets" / "terrain"
STATES = ("idle", "battle")

# Team-colored regions in every SVG are drawn in this key color and swapped at load time.
TEAM_KEY_COLOR = "#3a7bd5"
TEAM_COLORS = {"blue": "#3a7bd5", "red": "#d0453a", "purple": "#8f5fc8", "yellow": "#e0b030"}

# Every unit SVG shares one frame (viewBox="-200 40 340 220") with the feet at (0, 248),
# so in frame pixels the feet are at (200, 208) for any unit.
FRAME_SIZE = (340, 220)
FEET_ANCHOR = (200, 208)


def svg_path(unit: str, state: str) -> Path:
    return UNIT_DIR / f"{unit}_{state}.svg"


def building_path(building: str, state: str) -> Path:
    return BUILDING_DIR / f"{building}_{state}.svg"


@lru_cache(maxsize=None)
def _team_source(path: Path, team: str) -> str:
    return path.read_text(encoding="utf-8").replace(TEAM_KEY_COLOR, TEAM_COLORS[team])


def svg_text(unit: str, state: str, team: str) -> str:
    """The unit's SVG source with the team key color replaced by the team's color."""
    return _team_source(svg_path(unit, state), team)


@lru_cache(maxsize=512)
def _rasterize(path: Path, team: str, width: int, height: int) -> pygame.Surface:
    data = io.BytesIO(_team_source(path, team).encode("utf-8"))
    return pygame.image.load_sized_svg(data, (width, height))


def unit_surface(unit: str, state: str, team: str, scale: float) -> pygame.Surface:
    """The unit rasterized at `scale` (1.0 = 340x220 frame). Rasterizing at the target size keeps
    edges crisp, unlike scaling a bitmap."""
    w, h = (max(1, round(n * scale)) for n in FRAME_SIZE)
    return _rasterize(svg_path(unit, state), team, w, h)


SWING = re.compile(r'\s*<g id="swing" data-pivot="(-?[\d.]+) (-?[\d.]+)">(.*?)</g>', re.S)
PART_PAD = 80  # art units of room around a moving part, so a swing never clips at the frame edge


@lru_cache(maxsize=None)
def split_parts(path: Path) -> tuple[str, str, tuple[float, float]] | None:
    """(body SVG, part SVG, pivot in art units) for a unit whose drawing marks a `<g id="swing">`
    part, or None. The part's SVG has the same frame grown by PART_PAD on every side."""
    source = path.read_text(encoding="utf-8")
    found = SWING.search(source)
    if found is None:
        return None
    body = source[:found.start()] + source[found.end():]
    x0, y0, w, h = -200, 40, *FRAME_SIZE
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="{x0 - PART_PAD} {y0 - PART_PAD} '
            f'{w + 2 * PART_PAD} {h + 2 * PART_PAD}" width="{w + 2 * PART_PAD}" height="{h + 2 * PART_PAD}">')
    return body, f"{head}{found.group(3)}</svg>", (float(found.group(1)), float(found.group(2)))


def has_part(unit: str) -> bool:
    return split_parts(svg_path(unit, "idle")) is not None


@lru_cache(maxsize=512)
def _part_surfaces(unit: str, state: str, team: str, width: int, height: int):
    body, part, _ = split_parts(svg_path(unit, state))
    sx = width / FRAME_SIZE[0]
    pw, ph = round((FRAME_SIZE[0] + 2 * PART_PAD) * sx), round((FRAME_SIZE[1] + 2 * PART_PAD) * sx)
    load = lambda text, size: pygame.image.load_sized_svg(  # noqa: E731
        io.BytesIO(text.replace(TEAM_KEY_COLOR, TEAM_COLORS[team]).encode("utf-8")), size)
    return load(body, (width, height)), load(part, (pw, ph))


def _rotated(surf: pygame.Surface, pivot: tuple[float, float], angle: float, at: tuple[float, float]):
    """`surf` turned `angle` degrees (counter-clockwise) about its own point `pivot`, and where to
    blit it so that point lands on `at`."""
    if not angle:
        return surf, (round(at[0] - pivot[0]), round(at[1] - pivot[1]))
    turned = pygame.transform.rotozoom(surf, angle, 1)
    cx, cy = surf.get_width() / 2, surf.get_height() / 2
    off = pygame.math.Vector2(pivot[0] - cx, pivot[1] - cy).rotate(-angle)
    x = at[0] - off.x - turned.get_width() / 2
    y = at[1] - off.y - turned.get_height() / 2
    return turned, (round(x), round(y))


def blit_unit(dest: pygame.Surface, unit: str, state: str, team: str,
              feet: tuple[float, float], scale: float, pose: Pose | None = None) -> pygame.Rect:
    """Draw the unit so its feet land on `feet`, in `pose` if given (a swinging part, a tilt about
    the feet, a shove sideways). Returns the area drawn."""
    feet = (feet[0] + (pose.shift * scale if pose else 0), feet[1])
    tilt = pose.tilt if pose else 0.0
    swing = pose.swing if pose else 0.0
    if swing and has_part(unit):
        w, h = (max(1, round(n * scale)) for n in FRAME_SIZE)
        body, part = _part_surfaces(unit, state, team, w, h)
        _, _, (px, py) = split_parts(svg_path(unit, state))
        frame = pygame.Surface((w, h), pygame.SRCALPHA)  # body and turned part, then tilted as one
        frame.blit(body, (0, 0))
        pivot = ((px + 200 + PART_PAD) * scale, (py - 40 + PART_PAD) * scale)
        turned, at = _rotated(part, pivot, swing, ((px + 200) * scale, (py - 40) * scale))
        frame.blit(turned, at)
        surf = frame
    else:
        surf = unit_surface(unit, state, team, scale)
    anchor = (FEET_ANCHOR[0] * scale, FEET_ANCHOR[1] * scale)
    surf, top_left = _rotated(surf, anchor, tilt, feet)
    return dest.blit(surf, top_left)


@dataclass(frozen=True)
class Pose:
    """How a unit is drawn this frame (drawing only): `swing` turns its marked part about the
    pivot, `tilt` turns the whole unit about its feet (degrees, counter-clockwise), `shift` moves it
    sideways (art units)."""
    swing: float = 0.0
    tilt: float = 0.0
    shift: float = 0.0


def building_surface(building: str, state: str, team: str, scale: float, flip: bool = False) -> pygame.Surface:
    """The building rasterized at `scale` (1.0 = 120 px per tile, the same scale as units), mirrored
    left-right with `flip`. Neutral resources have no team colors, so `team` changes nothing for them."""
    _, _, fw, fh = FRAMES[BUILDINGS[building].frame]
    return _sized(building_path(building, state), team, max(1, round(fw * scale)), max(1, round(fh * scale)), flip)


@lru_cache(maxsize=512)
def _sized(path: Path, team: str, width: int, height: int, flip: bool) -> pygame.Surface:
    surf = _rasterize(path, team, width, height)
    return pygame.transform.flip(surf, True, False) if flip else surf


def blit_building(dest: pygame.Surface, building: str, state: str, team: str,
                  ground: tuple[float, float], scale: float, flip: bool = False) -> pygame.Rect:
    """Draw the building so its ground point lands on `ground` (mirrored left-right with `flip`).
    Returns the area drawn."""
    fx, fy, fw, _ = FRAMES[BUILDINGS[building].frame]
    surf = building_surface(building, state, team, scale, flip)
    left = -(fx + fw) if flip else fx
    return dest.blit(surf, (round(ground[0] + left * scale), round(ground[1] + fy * scale)))


def blit_inlet(dest: pygame.Surface, stem: str, anchor: tuple[float, float], scale: float,
               flip: bool = False) -> pygame.Rect:
    """Draw an irrigation inlet overlay (inlet_gate or inlet_sign) with its anchor on `anchor`."""
    fx, fy, fw, fh = INLET_FRAMES[stem]
    surf = _sized(BUILDING_DIR / f"{stem}.svg", "blue", max(1, round(fw * scale)), max(1, round(fh * scale)), flip)
    left = -(fx + fw) if flip else fx
    return dest.blit(surf, (round(anchor[0] + left * scale), round(anchor[1] + fy * scale)))


@lru_cache(maxsize=None)
def art_top(building: str, state: str, dx: int = 0) -> int:
    """How high the solid body of the building's drawing reaches above its ground point (art units,
    negative is up) across its inlet column. Thin parts (poles, lattice, leaves) don't count. Beds are
    drawn low, so an inlet at the back of the footprint stands here, against the drawing, instead of out
    on the footprint's back edge."""
    b = BUILDINGS[building]
    fx, fy, _, _ = FRAMES[b.frame]
    surf = _rasterize(building_path(building, state), "blue", *FRAMES[b.frame][2:])
    x = round(-fx + dx)  # dx: how far right of the ground point the inlet column's middle is
    span = range(x - 30, x + 31)
    for y in range(surf.get_height()):
        if sum(surf.get_at((i, y))[3] > 0 for i in span) * 10 >= len(span) * 9:  # a row at least 90% solid
            return y + fy
    return 0


@lru_cache(maxsize=256)
def channel_surface(piece: str, state: str, turns: int, scale: float) -> pygame.Surface:
    """A channel piece turned `turns` quarter turns clockwise, at `scale` (a tile is 120 * scale)."""
    surf = terrain_surface(f"channel_{piece}_{state}", scale)
    return pygame.transform.rotate(surf, -90 * turns) if turns else surf


def terrain_surface(stem: str, scale: float) -> pygame.Surface:
    """A terrain file (tile, overlay, lake or standing object) rasterized at `scale`. Terrain is neutral."""
    if stem == "lake":
        fw, fh = (n * 120 for n in LAKE_FOOTPRINT)
    elif stem in GROUND_TILES or stem.startswith(("path_", "channel_")):
        fw, fh = 120, 120
    else:
        fw, fh = OBJECT_FRAME[2:]
    w, h = max(1, round(fw * scale)), max(1, round(fh * scale))
    return _rasterize(TERRAIN_DIR / f"{stem}.svg", "blue", w, h)


def decal_surface(name: str, scale: float) -> pygame.Surface:
    """A grass decoration (DECAL_FRAME, centered on its middle) rasterized at `scale`."""
    fw, fh = DECAL_FRAME[2:]
    return _rasterize(TERRAIN_DIR / f"decal_{name}.svg", "blue", max(1, round(fw * scale)), max(1, round(fh * scale)))


@lru_cache(maxsize=128)
def field_surface(w_tiles: int, h_tiles: int, seed: int, scale: float) -> pygame.Surface:
    """A freshly tilled plot for a w x h tile field. Its frame starts PAD units up and left of the field."""
    _, _, fw, fh = fieldart.frame(w_tiles, h_tiles)
    data = io.BytesIO(fieldart.field_svg(w_tiles, h_tiles, seed).encode("utf-8"))
    return pygame.image.load_sized_svg(data, (max(1, round(fw * scale)), max(1, round(fh * scale))))


def blit_terrain_object(dest: pygame.Surface, stem: str, ground: tuple[float, float], scale: float) -> pygame.Rect:
    """Draw a standing terrain object (tree, rocks, remains) so its ground point lands on `ground`."""
    fx, fy = OBJECT_FRAME[:2]
    surf = terrain_surface(stem, scale)
    return dest.blit(surf, (round(ground[0] + fx * scale), round(ground[1] + fy * scale)))
