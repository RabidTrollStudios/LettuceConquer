"""The tournament report: standings and charts for a finished tournament, drawn with pygame.

Shows the standings table, points and win rates per strategy, a head-to-head grid (two-army
tournaments), wins by seat (how much the corners themselves are worth), how matches ended, and how
long they took.
"""
from __future__ import annotations

from pathlib import Path

import pygame

from lettuce_conquer.game import charts
from lettuce_conquer.sim import data

REPORT_SIZE = (1600, 1000)
BACKGROUND = (241, 234, 214)
STRATEGY_COLORS = [(58, 123, 213), (208, 69, 58), (143, 95, 200), (224, 176, 48), (90, 160, 90),
                   (230, 130, 60), (110, 110, 110), (60, 170, 170)]
SEAT_COLORS = [tuple(pygame.Color(c))[:3] for c in ("#3a7bd5", "#d0453a", "#8f5fc8", "#e0b030")]
REASON_COLORS = {"knockout": (200, 70, 60), "score": (90, 150, 80), "tie": (150, 140, 120), "mutual": (110, 90, 70)}


def strategy_color(i: int) -> tuple:
    return STRATEGY_COLORS[i % len(STRATEGY_COLORS)]


def standings_table(cup) -> charts.Table:
    order = {s.name: i for i, s in enumerate(cup.strategies)}
    header = ["#", "Strategy", "Played", "Won", "Drawn", "Lost", "Points", "Win %", "Knockouts", "Score %", "Rating"]
    rows, colors = [], []
    ratings = cup.ratings()
    for rank, s in enumerate(cup.standings(), 1):
        rows.append([rank, s.strategy, s.played, s.wins, s.draws, s.losses, s.points, s.win_rate, s.knockouts,
                     s.mean_share, ratings[s.strategy]])
        colors.append(strategy_color(order[s.strategy]))
    return charts.Table(header, rows, colors)


def outcome_chart(cup) -> charts.BarChart:
    names = [s.name for s in cup.strategies]
    table = {s.strategy: s for s in cup.standings()}
    return charts.BarChart("Results per strategy", names, [
        ("won", (90, 150, 80), [table[n].wins for n in names]),
        ("drawn", (170, 160, 140), [table[n].draws for n in names]),
        ("lost", (200, 90, 70), [table[n].losses for n in names]),
    ])


def seat_chart(cup) -> charts.BarChart:
    seats = [data.TEAM_COLORS[i].capitalize() for i in range(cup.armies)]
    return charts.BarChart("Wins by seat (whoever sat there)", seats,
                           [("wins", SEAT_COLORS[:cup.armies], cup.seat_wins())])


def length_chart(cup) -> charts.BarChart:
    """How long matches lasted, in five-minute bins, coloured by how they ended."""
    bin_ticks = 3000
    bins = max(1, -(-cup.tick_limit // bin_ticks))
    labels = [f"{i * 5}-{(i + 1) * 5}m" for i in range(bins)]
    series = []
    for reason in ("knockout", "score", "tie", "mutual"):
        counts = [0] * bins
        for p in cup.played:
            if p.result.reason == reason:
                counts[min(bins - 1, max(0, (p.result.ticks - 1) // bin_ticks))] += 1
        if any(counts):
            series.append((reason, REASON_COLORS[reason], counts))
    return charts.BarChart("Match lengths, by how they ended", labels, series, legend=True)


def draw_head_to_head(surface, rect: pygame.Rect, cup, font, small) -> None:
    """A grid: each cell is the row strategy's record against the column strategy, shaded by win share."""
    pygame.draw.rect(surface, charts.PAPER, rect, border_radius=8)
    pygame.draw.rect(surface, charts.GRID, rect, 2, border_radius=8)
    charts._text(surface, font, "Head to head (row's wins-draws-losses)", (rect.x + 12, rect.y + 8))
    names = [s.name for s in cup.strategies]
    if cup.armies != 2:
        charts._text(surface, small, "only for two-army tournaments", rect.center, charts.MUTED, "center")
        return
    h2h = cup.head_to_head()
    label_w = max(small.size(n)[0] for n in names) + 16
    area = pygame.Rect(rect.x + 12 + label_w, rect.y + 64, rect.width - 24 - label_w, rect.height - 76)
    size = min(area.width // len(names), area.height // len(names))
    for j, name in enumerate(names):
        charts._text(surface, small, name, (area.x + j * size + size // 2, area.y - 6), charts.INK, "midbottom")
    for i, a in enumerate(names):
        charts._text(surface, small, a, (area.x - 8, area.y + i * size + size // 2), charts.INK, "midright")
        for j, b in enumerate(names):
            cell = pygame.Rect(area.x + j * size, area.y + i * size, size - 3, size - 3)
            if a == b:
                pygame.draw.rect(surface, charts.GRID, cell, border_radius=4)
                continue
            won, drawn, lost = h2h[(a, b)]
            total = won + drawn + lost
            share = (won + drawn / 2) / total if total else 0.5
            color = (int(210 - 120 * share), int(110 + 80 * share), int(90 + 10 * share))
            pygame.draw.rect(surface, color, cell, border_radius=4)
            pygame.draw.rect(surface, charts.INK, cell, 1, border_radius=4)
            charts._text(surface, small, f"{won}-{drawn}-{lost}", cell.center, charts.INK, "center")


def draw_strategy_notes(surface, rect: pygame.Rect, cup, small) -> None:
    """Each strategy's fingerprint and description (as much as fits), so a table can be traced back to
    exactly what played."""
    line_h = small.get_linesize() + 4
    y = rect.y + 3
    for i, s in enumerate(cup.strategies):
        if y + line_h > rect.bottom + line_h:
            break
        pygame.draw.circle(surface, strategy_color(i), (rect.x + 6, y + line_h // 2 - 2), 5)
        text = f"{s.name} ({s.fingerprint()}): {getattr(s, 'description', '')}"
        while text and small.size(text)[0] > rect.width - 20:
            text = text[:-4] + "..."
        charts._text(surface, small, text, (rect.x + 16, y))
        y += line_h


def draw_tournament(surface: pygame.Surface, cup, rect: pygame.Rect | None = None) -> None:
    rect = rect or surface.get_rect()
    title_font = pygame.font.Font(None, 44)
    font = pygame.font.Font(None, 26)
    small = pygame.font.Font(None, 21)
    pygame.draw.rect(surface, BACKGROUND, rect, border_radius=12)
    pygame.draw.rect(surface, charts.INK, rect, 3, border_radius=12)
    pad = 18
    x, y = rect.x + pad, rect.y + pad
    title = surface.blit(title_font.render("Tournament", True, charts.INK), (x, y))
    reasons = ", ".join(f"{k} {v}" for k, v in sorted(cup.reasons().items()))
    info = (f"{len(cup.played)} matches   {cup.armies} armies a match   seeds {cup.seeds}   "
            f"tick limit {cup.tick_limit}   ended by: {reasons}   hash {cup.table_hash()}")
    surface.blit(small.render(info, True, charts.MUTED), (title.right + 16, y + 12))
    y = title.bottom + 10
    used = standings_table(cup).draw(surface, pygame.Rect(x, y, rect.width - 2 * pad, 260), font, small)
    draw_strategy_notes(surface, pygame.Rect(x + rect.width // 2, y, rect.width // 2 - 2 * pad, used), cup, small)
    y += used + 12
    body = pygame.Rect(x, y, rect.width - 2 * pad, rect.bottom - pad - y)
    gap = 12
    w = (body.width - 3 * gap) // 4
    items = [outcome_chart(cup), seat_chart(cup), length_chart(cup)]
    draw_head_to_head(surface, pygame.Rect(body.x, body.y, w, body.height), cup, font, small)
    for i, chart in enumerate(items, 1):
        chart.draw(surface, pygame.Rect(body.x + i * (w + gap), body.y, w, body.height), font, small)


def save_tournament_report(path, cup, size=REPORT_SIZE) -> Path:
    if not pygame.get_init():
        pygame.init()
    if not pygame.font.get_init():
        pygame.font.init()
    surface = pygame.Surface(size)
    draw_tournament(surface, cup)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pygame.image.save(surface, str(path))
    return path


def draw_series(surface: pygame.Surface, series, rect: pygame.Rect | None = None) -> None:
    """A series report: the standings, then each strategy's average curves with their spread."""
    rect = rect or surface.get_rect()
    cup = series.cup
    title_font = pygame.font.Font(None, 44)
    font = pygame.font.Font(None, 26)
    small = pygame.font.Font(None, 21)
    pygame.draw.rect(surface, BACKGROUND, rect, border_radius=12)
    pygame.draw.rect(surface, charts.INK, rect, 3, border_radius=12)
    pad = 18
    x, y = rect.x + pad, rect.y + pad
    title = surface.blit(title_font.render("Series", True, charts.INK), (x, y))
    info = (f"{len(series.games)} games   seeds {cup.seeds}   every seating   tick limit {cup.tick_limit}   "
            "lines are averages, shading runs from the lowest game to the highest")
    surface.blit(small.render(info, True, charts.MUTED), (title.right + 16, y + 12))
    y = title.bottom + 10
    used = standings_table(cup).draw(surface, pygame.Rect(x, y, rect.width - 2 * pad, 200), font, small)
    y += used + 12
    body = pygame.Rect(x, y, rect.width - 2 * pad, rect.bottom - pad - y)
    titles = {"score": "Score", "army_value": "Fighting strength", "income": "Income (per minute)"}
    gap = 12
    w = (body.width - 2 * gap) // 3
    for i, measure in enumerate(("score", "army_value", "income")):
        bands = []
        for idx, strategy in enumerate(cup.strategies):
            mean, low, high = series.band(idx, measure)
            bands.append(charts.Band(strategy.name, strategy_color(idx), mean, low, high))
        charts.BandChart(titles[measure], bands).draw(
            surface, pygame.Rect(body.x + i * (w + gap), body.y, w, body.height), font, small)


def save_series_report(path, series, size=REPORT_SIZE) -> Path:
    if not pygame.get_init():
        pygame.init()
    if not pygame.font.get_init():
        pygame.font.init()
    surface = pygame.Surface(size)
    draw_series(surface, series)
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pygame.image.save(surface, str(path))
    return path
