"""Small chart widgets drawn with pygame: line charts over game time, grouped bar charts and tables.

Charts draw into a rectangle of any surface and pick their own axis scales. Everything here is drawing
only: it reads numbers it's given and never touches the simulation.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field

import pygame

from lettuce_conquer.sim.data import TICKS_PER_SECOND

INK = (43, 33, 24)
PAPER = (250, 245, 230)
GRID = (222, 212, 188)
MUTED = (140, 128, 108)


def nice_step(span: float, count: int = 5) -> float:
    """A round step (1, 2 or 5 times a power of ten) giving about `count` intervals over `span`."""
    if span <= 0:
        return 1
    raw = span / max(1, count)
    power = 10 ** math.floor(math.log10(raw))
    for factor in (1, 2, 5, 10):
        if power * factor >= raw:
            return power * factor
    return power * 10


def ticks_for(lo: float, hi: float, count: int = 5) -> list[float]:
    """Round axis values covering lo..hi (always including the end that holds hi)."""
    step = nice_step(hi - lo, count)
    first = (lo // step) * step
    values = []
    v = first
    while v < hi + step * 0.999:
        values.append(v)
        v += step
    return values


def label(value: float) -> str:
    """A short axis label: 1200 -> '1.2k', 3 -> '3'."""
    if abs(value) >= 1000:
        text = f"{value / 1000:.1f}".rstrip("0").rstrip(".")
        return text + "k"
    return str(int(value)) if value == int(value) else f"{value:.1f}"


def clock(tick: int) -> str:
    minutes, seconds = divmod(int(tick) // TICKS_PER_SECOND, 60)
    return f"{minutes}:{seconds:02d}"


def _text(surface, font, text, pos, color=INK, anchor="topleft"):
    image = font.render(text, True, color)
    rect = image.get_rect(**{anchor: pos})
    surface.blit(image, rect)
    return rect


@dataclass
class Series:
    name: str
    color: tuple
    points: list            # (tick, value) pairs in tick order
    dashed: bool = False


@dataclass
class Marker:
    tick: int
    color: tuple
    text: str = ""


@dataclass
class LineChart:
    """Values over game time, one line per series, with a legend and optional event markers."""
    title: str
    series: list = field(default_factory=list)
    markers: list = field(default_factory=list)
    y_floor: float = 0          # the y axis starts here (or lower, if a value goes below it)
    range_points: list = field(default_factory=list)   # extra (tick, value) points the axes must cover
    underlay: object = None     # optional draw(surface, to_xy) called after the grid, before the lines

    def draw(self, surface: pygame.Surface, rect: pygame.Rect, font, small) -> None:
        clip = surface.get_clip()
        surface.set_clip(rect.clip(clip) if clip else rect)  # nothing may spill outside the chart's box
        try:
            self._draw(surface, rect, font, small)
        finally:
            surface.set_clip(clip)

    def _draw(self, surface: pygame.Surface, rect: pygame.Rect, font, small) -> None:
        pygame.draw.rect(surface, PAPER, rect, border_radius=8)
        pygame.draw.rect(surface, GRID, rect, 2, border_radius=8)
        _text(surface, font, self.title, (rect.x + 12, rect.y + 8))
        points = [p for s in self.series for p in s.points] + list(self.range_points)
        if not points:
            _text(surface, small, "no data yet", rect.center, MUTED, "center")
            return
        t0, t1 = min(p[0] for p in points), max(p[0] for p in points)
        v0 = min(self.y_floor, min(p[1] for p in points))
        v1 = max(p[1] for p in points)
        if v1 <= v0:
            v1 = v0 + 1
        y_ticks = ticks_for(v0, v1, 4)
        v0, v1 = min(v0, y_ticks[0]), max(v1, y_ticks[-1])
        if t1 <= t0:
            t1 = t0 + 1
        label_w = max(small.size(label(v))[0] for v in y_ticks) + 10
        plot = pygame.Rect(rect.x + label_w + 8, rect.y + 34, rect.width - label_w - 20, rect.height - 34 - 44)
        legend_y = rect.bottom - 22

        def to_xy(t, v):
            x = plot.x + (t - t0) * plot.width / (t1 - t0)
            y = plot.bottom - (v - v0) * plot.height / (v1 - v0)
            return round(x), round(y)

        for v in y_ticks:  # horizontal grid with value labels
            _, y = to_xy(t0, v)
            pygame.draw.line(surface, GRID, (plot.x, y), (plot.right, y), 1)
            _text(surface, small, label(v), (plot.x - 6, y), MUTED, "midright")
        for t in ticks_for(t0, t1, 5):  # time labels under the plot
            if t0 <= t <= t1:
                x, _ = to_xy(t, v0)
                pygame.draw.line(surface, GRID, (x, plot.bottom), (x, plot.bottom + 4), 1)
                anchor = "topright" if x + small.size(clock(t))[0] // 2 > rect.right - 4 else "midtop"
                _text(surface, small, clock(t), (x, plot.bottom + 5), MUTED, anchor)
        for m in self.markers:  # events, as dashed vertical lines
            if t0 <= m.tick <= t1:
                x, _ = to_xy(m.tick, v0)
                for y in range(plot.y, plot.bottom, 8):
                    pygame.draw.line(surface, m.color, (x, y), (x, min(y + 4, plot.bottom)), 2)
                if m.text:
                    _text(surface, small, m.text, (x + 3, plot.y), m.color)
        pygame.draw.line(surface, INK, (plot.x, plot.bottom), (plot.right, plot.bottom), 2)
        pygame.draw.line(surface, INK, (plot.x, plot.y), (plot.x, plot.bottom), 2)
        if self.underlay is not None:
            self.underlay(surface, to_xy)
        for s in self.series:
            xy = [to_xy(t, v) for t, v in s.points]
            if len(xy) == 1:
                pygame.draw.circle(surface, s.color, xy[0], 3)
            elif s.dashed:
                for a, b in zip(xy[::2], xy[1::2]):
                    pygame.draw.line(surface, s.color, a, b, 3)
            else:
                pygame.draw.lines(surface, s.color, False, xy, 3)
        x = plot.x
        for s in self.series:  # legend along the bottom
            pygame.draw.line(surface, s.color, (x, legend_y + 8), (x + 18, legend_y + 8), 4)
            r = _text(surface, small, s.name, (x + 24, legend_y))
            x = r.right + 16
            if x > rect.right - 60:
                break


@dataclass
class BarChart:
    """Grouped bars: one group per category, one bar per series (army) in each group. A series colour may
    also be a list, one colour per category."""
    title: str
    categories: list = field(default_factory=list)
    series: list = field(default_factory=list)      # (name, color, [value per category])
    legend: bool | None = None                      # None: a legend only when there's more than one series

    def draw(self, surface: pygame.Surface, rect: pygame.Rect, font, small) -> None:
        clip = surface.get_clip()
        surface.set_clip(rect.clip(clip) if clip else rect)
        try:
            self._draw(surface, rect, font, small)
        finally:
            surface.set_clip(clip)

    def _draw(self, surface: pygame.Surface, rect: pygame.Rect, font, small) -> None:
        pygame.draw.rect(surface, PAPER, rect, border_radius=8)
        pygame.draw.rect(surface, GRID, rect, 2, border_radius=8)
        _text(surface, font, self.title, (rect.x + 12, rect.y + 8))
        values = [v for _, _, vals in self.series for v in vals]
        if not values or not self.categories:
            _text(surface, small, "no data yet", rect.center, MUTED, "center")
            return
        top = max(values) or 1
        y_ticks = ticks_for(0, top, 4)
        top = max(top, y_ticks[-1])
        label_w = max(small.size(label(v))[0] for v in y_ticks) + 10
        show = len(self.series) > 1 if self.legend is None else self.legend
        legend_h = 20 if show else 0   # the legend gets its own line under the title
        plot = pygame.Rect(rect.x + label_w + 8, rect.y + 34 + legend_h, rect.width - label_w - 20,
                           rect.height - 34 - 30 - legend_h)
        for v in y_ticks:
            y = round(plot.bottom - v * plot.height / top)
            pygame.draw.line(surface, GRID, (plot.x, y), (plot.right, y), 1)
            _text(surface, small, label(v), (plot.x - 6, y), MUTED, "midright")
        group_w = plot.width / len(self.categories)
        bar_w = max(2, int(group_w * 0.8 / max(1, len(self.series))))
        for ci, category in enumerate(self.categories):
            gx = plot.x + ci * group_w + group_w * 0.1
            for si, (_, color, vals) in enumerate(self.series):
                v = vals[ci] if ci < len(vals) else 0
                h = round(v * plot.height / top)
                bar = pygame.Rect(round(gx + si * bar_w), plot.bottom - h, bar_w - 2, h)
                if h:
                    pygame.draw.rect(surface, color[ci] if isinstance(color, list) else color, bar)
                    pygame.draw.rect(surface, INK, bar, 1)
            _text(surface, small, category, (round(gx + group_w * 0.4), plot.bottom + 5), MUTED, "midtop")
        pygame.draw.line(surface, INK, (plot.x, plot.bottom), (plot.right, plot.bottom), 2)
        if legend_h:  # legend, on its own line under the title
            x = rect.x + 14
            for name, color, _ in self.series:
                swatch = color[0] if isinstance(color, list) else color
                pygame.draw.rect(surface, swatch, (x, rect.y + 33, 12, 12))
                r = _text(surface, small, name, (x + 16, rect.y + 31))
                x = r.right + 14


@dataclass
class Table:
    """A simple table: a header row and data rows, numbers right-aligned."""
    header: list
    rows: list
    colors: list = field(default_factory=list)   # optional colour swatch per row

    def draw(self, surface: pygame.Surface, rect: pygame.Rect, font, small) -> int:
        """Draws the table and returns the height it used."""
        cells = [self.header] + [[str(c) for c in r] for r in self.rows]
        widths = [max(small.size(str(row[i]))[0] for row in cells) + 18 for i in range(len(self.header))]
        line_h = small.get_linesize() + 6
        swatch = 18 if self.colors else 0
        y = rect.y
        for r, row in enumerate(cells):
            x = rect.x + swatch
            if r == 0:
                pygame.draw.line(surface, GRID, (rect.x, y + line_h - 2), (rect.x + swatch + sum(widths), y + line_h - 2), 2)
            elif self.colors and r - 1 < len(self.colors):
                pygame.draw.circle(surface, self.colors[r - 1], (rect.x + 7, y + line_h // 2), 6)
            for i, cell in enumerate(row):
                color = MUTED if r == 0 else INK
                numeric = all(str(c).lstrip("-").isdigit() for c in (row[i] for row in cells[1:])) and len(cells) > 1
                if numeric:  # numbers line up on the right, words on the left
                    _text(surface, small, str(cell), (x + widths[i] - 10, y + 3), color, "topright")
                else:
                    _text(surface, small, str(cell), (x, y + 3), color)
                x += widths[i]
            y += line_h
        return y - rect.y


@dataclass
class StackedArea:
    """Several quantities over game time stacked on top of each other (like units alive, by kind)."""
    title: str
    layers: list = field(default_factory=list)   # Series, bottom first; their points must share ticks

    def draw(self, surface: pygame.Surface, rect: pygame.Rect, font, small) -> None:
        clip = surface.get_clip()
        surface.set_clip(rect.clip(clip) if clip else rect)
        try:
            self._draw(surface, rect, font, small)
        finally:
            surface.set_clip(clip)

    def _draw(self, surface, rect, font, small) -> None:
        pygame.draw.rect(surface, PAPER, rect, border_radius=8)
        pygame.draw.rect(surface, GRID, rect, 2, border_radius=8)
        _text(surface, font, self.title, (rect.x + 12, rect.y + 8))
        if not self.layers or not self.layers[0].points:
            _text(surface, small, "no data yet", rect.center, MUTED, "center")
            return
        ticks = [t for t, _ in self.layers[0].points]
        tops = [0] * len(ticks)
        stacks = []
        for layer in self.layers:  # running totals, bottom to top
            bottom = list(tops)
            tops = [b + v for b, (_, v) in zip(bottom, layer.points)]
            stacks.append((layer, bottom, list(tops)))
        t0, t1 = ticks[0], max(ticks[-1], ticks[0] + 1)
        v1 = max(max(tops), 1)
        y_ticks = ticks_for(0, v1, 4)
        v1 = max(v1, y_ticks[-1])
        label_w = max(small.size(label(v))[0] for v in y_ticks) + 10
        plot = pygame.Rect(rect.x + label_w + 8, rect.y + 34, rect.width - label_w - 20, rect.height - 34 - 44)

        def xy(t, v):
            return (round(plot.x + (t - t0) * plot.width / (t1 - t0)), round(plot.bottom - v * plot.height / v1))

        for v in y_ticks:
            _, y = xy(t0, v)
            pygame.draw.line(surface, GRID, (plot.x, y), (plot.right, y), 1)
            _text(surface, small, label(v), (plot.x - 6, y), MUTED, "midright")
        for t in ticks_for(t0, t1, 5):
            if t0 <= t <= t1:
                x, _ = xy(t, 0)
                _text(surface, small, clock(t), (x, plot.bottom + 5), MUTED, "midtop")
        for layer, bottom, top in stacks:
            upper = [xy(t, v) for t, v in zip(ticks, top)]
            lower = [xy(t, v) for t, v in zip(ticks, bottom)]
            if len(upper) > 1 and any(a != b for a, b in zip(top, bottom)):
                pygame.draw.polygon(surface, layer.color, upper + lower[::-1])
                pygame.draw.lines(surface, INK, False, upper, 1)
        pygame.draw.line(surface, INK, (plot.x, plot.bottom), (plot.right, plot.bottom), 2)
        x, legend_y = plot.x, rect.bottom - 22
        for layer in self.layers:
            pygame.draw.rect(surface, layer.color, (x, legend_y + 2, 14, 12))
            r = _text(surface, small, layer.name, (x + 18, legend_y))
            x = r.right + 14


@dataclass
class Lane:
    """One row of a timeline: spans (start, end, colour, text) and point marks (tick, colour, shape)."""
    name: str
    color: tuple
    spans: list = field(default_factory=list)
    marks: list = field(default_factory=list)    # (tick, colour, "dot" | "cross" | "diamond" | "bar")


@dataclass
class Timeline:
    """What happened when, one lane per army, over a shared game-time axis."""
    title: str
    lanes: list = field(default_factory=list)
    end_tick: int = 0
    legend: list = field(default_factory=list)   # (colour, shape, text)

    def draw(self, surface: pygame.Surface, rect: pygame.Rect, font, small) -> None:
        clip = surface.get_clip()
        surface.set_clip(rect.clip(clip) if clip else rect)
        try:
            self._draw(surface, rect, font, small)
        finally:
            surface.set_clip(clip)

    def _draw(self, surface, rect, font, small) -> None:
        pygame.draw.rect(surface, PAPER, rect, border_radius=8)
        pygame.draw.rect(surface, GRID, rect, 2, border_radius=8)
        _text(surface, font, self.title, (rect.x + 12, rect.y + 8))
        if not self.lanes:
            return
        name_w = max(small.size(lane.name)[0] for lane in self.lanes) + 24
        plot = pygame.Rect(rect.x + name_w, rect.y + 40, rect.width - name_w - 20, rect.height - 40 - 56)
        t1 = max(self.end_tick, 1)
        lane_h = plot.height // len(self.lanes)

        def x_at(t):
            return round(plot.x + min(t, t1) * plot.width / t1)

        for t in ticks_for(0, t1, 8):
            if t <= t1:
                x = x_at(t)
                pygame.draw.line(surface, GRID, (x, plot.y), (x, plot.bottom), 1)
                _text(surface, small, clock(t), (x, plot.bottom + 5), MUTED, "midtop")
        for i, lane in enumerate(self.lanes):
            top = plot.y + i * lane_h
            mid = top + lane_h // 2
            pygame.draw.circle(surface, lane.color, (rect.x + 14, mid), 6)
            _text(surface, small, lane.name, (rect.x + 24, mid), INK, "midleft")
            pygame.draw.line(surface, GRID, (plot.x, top + lane_h), (plot.right, top + lane_h), 1)
            for start, end, color, text in lane.spans:
                bar = pygame.Rect(x_at(start), mid - min(26, lane_h // 3) - 4, max(2, x_at(end) - x_at(start)),
                                  min(22, lane_h // 3))
                pygame.draw.rect(surface, color, bar, border_radius=4)
                if text and bar.width > small.size(text)[0] + 6:
                    _text(surface, small, text, bar.center, PAPER, "center")
            for tick, color, shape in lane.marks:
                _mark(surface, shape, color, (x_at(tick), mid + 10))
        x, y = plot.x, rect.bottom - 24
        for color, shape, text in self.legend:
            _mark(surface, shape, color, (x + 6, y + 8))
            r = _text(surface, small, text, (x + 16, y))
            x = r.right + 18


def _mark(surface, shape: str, color, center) -> None:
    x, y = center
    if shape == "cross":
        pygame.draw.line(surface, color, (x - 4, y - 4), (x + 4, y + 4), 2)
        pygame.draw.line(surface, color, (x - 4, y + 4), (x + 4, y - 4), 2)
    elif shape == "diamond":
        pts = [(x, y - 6), (x + 6, y), (x, y + 6), (x - 6, y)]
        pygame.draw.polygon(surface, color, pts)
        pygame.draw.polygon(surface, INK, pts, 1)
    elif shape == "bar":
        pygame.draw.line(surface, color, (x, y - 8), (x, y + 8), 3)
    else:
        pygame.draw.circle(surface, color, (x, y), 3)


@dataclass
class Band:
    name: str
    color: tuple
    mean: list      # (tick, value)
    low: list       # (tick, value), same ticks
    high: list      # (tick, value), same ticks


@dataclass
class BandChart:
    """An average over several games with a shaded band from the lowest to the highest game."""
    title: str
    bands: list = field(default_factory=list)

    def draw(self, surface: pygame.Surface, rect: pygame.Rect, font, small) -> None:
        def shade(target, to_xy):
            layer = pygame.Surface(target.get_size(), pygame.SRCALPHA)
            for b in self.bands:
                pts = [to_xy(t, v) for t, v in b.high] + [to_xy(t, v) for t, v in reversed(b.low)]
                if len(pts) > 2:
                    pygame.draw.polygon(layer, (*b.color, 60), pts)
            target.blit(layer, (0, 0))

        extra = [p for b in self.bands for p in b.low + b.high]
        LineChart(self.title, [Series(b.name, b.color, b.mean) for b in self.bands],
                  range_points=extra, underlay=shade).draw(surface, rect, font, small)
