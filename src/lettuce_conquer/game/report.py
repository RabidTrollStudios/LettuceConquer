"""The match report: the result, a table per army, and pages of charts about how the match went.

Pages: Overview (score, strength, income, totals), Economy (each army's stock over time, delivered
against spent), Army (each army's units by kind over time, what fell to whom), Battlefield (a map of
where units fell) and Timeline (each army's buildings, sprouts, raids and losses).

Drawn into a pygame surface, so it works in the game (press G; the arrow keys or 1-5 change page)
and headless (saved as PNGs).
"""
from __future__ import annotations

from pathlib import Path

import pygame

from lettuce_conquer import art
from lettuce_conquer.game import charts
from lettuce_conquer.sim import data, scoring
from lettuce_conquer.sim.mapgen import FIELD
from lettuce_conquer.units import UNITS

REPORT_SIZE = (1600, 1000)
BACKGROUND = (241, 234, 214)
PAGES = ("Overview", "Economy", "Army", "Battlefield", "Timeline")
UNIT_NAMES = {k: UNITS[k].name.split()[-1] for k in data.UNIT_SPEED}   # Spud, Cabbage, Shooter, Lancer
RESOURCE_COLORS = {"compost": (107, 74, 43), "lumber": (176, 122, 69), "stone": (150, 144, 136),
                   "water": (90, 170, 220)}
KIND_COLORS = {"spud": (196, 150, 92), "cabbage": (110, 170, 80), "pea": (160, 205, 90), "carrot": (235, 140, 50)}
COUNTED = [r for r in data.RESOURCES if r != "water"]   # water stays in the shared cans


def team_rgb(color: str) -> tuple:
    return tuple(pygame.Color(art.TEAM_COLORS[color]))[:3]


def result_line(world, result) -> str:
    """The headline: who won and how, or where the match stands if it's still going."""
    if result is not None:
        return result.describe()
    if world.winner is not None:
        if world.winner < 0:
            return f"A draw at {charts.clock(world.tick)}: the last Greenhouses fell together"
        return f"{world.teams[world.winner].color.capitalize()} won at {charts.clock(world.tick)}"
    return f"In progress at {charts.clock(world.tick)}"


def _names(recorder) -> list[str]:
    return [f"{h.color.capitalize()} {h.strategy}" for h in recorder.armies]


def _out_markers(world) -> list:
    return [charts.Marker(tick, team_rgb(world.teams[team].color), "out")
            for tick, what, team, _ in world.events if what == "out"]


def _sum_series(parts: list) -> list:
    """Add several (tick, value) series that share their ticks."""
    if not parts:
        return []
    return [(tick, sum(p[i][1] for p in parts)) for i, (tick, _) in enumerate(parts[0])]


# ---------------------------------------------------------------- pages
def overview_charts(world, recorder) -> list:
    armies, names = recorder.armies, _names(recorder)
    colors = [team_rgb(h.color) for h in armies]
    markers = _out_markers(world)

    def lines(title, getter):
        return charts.LineChart(title, [charts.Series(n, c, getter(h)) for n, c, h in zip(names, colors, armies)],
                                markers)

    def bars(title, categories, getter):
        return charts.BarChart(title, categories, [(n, c, getter(h)) for n, c, h in zip(names, colors, armies)])

    kinds = list(data.UNIT_SPEED)
    return [
        lines("Score (units + buildings + stock)", lambda h: h.series("score")),
        lines("Fighting strength (fighters' cost)", lambda h: h.series("army_value")),
        lines("Income (delivered per minute)", lambda h: _sum_series([h.income(r) for r in COUNTED])),
        bars("Resources delivered", [r.capitalize() for r in COUNTED],
             lambda h: [world.tally[h.team]["delivered"][r] for r in COUNTED]),
        bars("Units sprouted, per kind", [UNIT_NAMES[k] for k in kinds],
             lambda h: [world.tally[h.team]["sprouted"][k] for k in kinds]),
        bars("Units lost, per kind", [UNIT_NAMES[k] for k in kinds],
             lambda h: [world.tally[h.team]["lost"][k] for k in kinds]),
    ]


def economy_charts(world, recorder) -> list:
    """One stock chart per army (a line per resource), then delivered against spent per army, then what
    every army spent per minute."""
    out = []
    for h in recorder.armies:
        out.append(charts.LineChart(f"{h.color.capitalize()} {h.strategy}: stock", [
            charts.Series(r.capitalize(), RESOURCE_COLORS[r], h.series("stock", r)) for r in data.RESOURCES]))
    out.append(charts.LineChart("Buildings grown", [
        charts.Series(f"{h.color.capitalize()} {h.strategy}", team_rgb(h.color), h.series("buildings"))
        for h in recorder.armies], _out_markers(world)))
    out.append(charts.LineChart("Spending per minute (all resources but Water)", [
        charts.Series(f"{h.color.capitalize()} {h.strategy}", team_rgb(h.color),
                      _sum_series([h.income(r, measure="spent") for r in COUNTED])) for h in recorder.armies],
        _out_markers(world)))
    for h in recorder.armies:
        tally = world.tally[h.team]
        out.append(charts.BarChart(f"{h.color.capitalize()}: delivered and spent", [r.capitalize() for r in data.RESOURCES], [
            ("delivered", (120, 170, 90), [tally["delivered"][r] for r in data.RESOURCES]),
            ("spent", (200, 110, 80), [tally["spent"][r] for r in data.RESOURCES])]))
    return out


def army_charts(world, recorder) -> list:
    """Units alive by kind over time for each army, then damage dealt against damage taken."""
    out = []
    for h in recorder.armies:
        out.append(charts.StackedArea(f"{h.color.capitalize()} {h.strategy}: units alive", [
            charts.Series(UNIT_NAMES[k], KIND_COLORS[k], h.series("units", k)) for k in data.UNIT_SPEED]))
    names = [t.color.capitalize() for t in world.teams]
    out.append(charts.BarChart("Damage dealt and taken", names, [
        ("dealt", [team_rgb(t.color) for t in world.teams], [world.tally[t.id]["damage_dealt"] for t in world.teams]),
        ("taken", (150, 140, 120), [world.tally[t.id]["damage_taken"] for t in world.teams])]))
    return out


def milestone_table(world, recorder) -> charts.Table:
    from lettuce_conquer.sim.stats import MILESTONES, milestones
    rows = []
    for team, marks in zip(world.teams, milestones(world, recorder)):
        row = [team.color.capitalize()]
        for name in MILESTONES:
            tick = marks[name]
            row.append("-" if tick is None else charts.clock(tick))
        rows.append(row)
    return charts.Table(["Army"] + [m.capitalize() for m in MILESTONES], rows, [team_rgb(t.color) for t in world.teams])


def felled_table(world) -> charts.Table:
    """Rows: the army that struck. Columns: the army whose units fell (shared kills count for each)."""
    teams = world.teams
    counts = {(a.id, b.id): 0 for a in teams for b in teams}
    for _, victim, _, _, _, by in world.deaths:
        for striker in by:
            counts[(striker, victim)] += 1
    header = ["Row army felled units of"] + [t.color.capitalize() for t in teams]
    rows = [[a.color.capitalize()] + [("-" if a.id == b.id else counts[(a.id, b.id)]) for b in teams] for a in teams]
    return charts.Table(header, rows, [team_rgb(t.color) for t in teams])


def draw_battlefield(surface, rect: pygame.Rect, world, font, small) -> None:
    """The map from above with every fallen unit marked where it fell, plus a heat shading of where the
    fighting was thickest."""
    pygame.draw.rect(surface, charts.PAPER, rect, border_radius=8)
    pygame.draw.rect(surface, charts.GRID, rect, 2, border_radius=8)
    charts._text(surface, font, "Battlefield: where units fell", (rect.x + 12, rect.y + 8))
    area = pygame.Rect(rect.x + 12, rect.y + 40, rect.width - 24, rect.height - 80)
    cell = max(2, min(area.width // world.width, area.height // world.height))
    ox = area.x + (area.width - cell * world.width) // 2
    oy = area.y + (area.height - cell * world.height) // 2
    for y in range(world.height):
        for x in range(world.width):
            color = (196, 170, 120) if world.tiles[y][x] == FIELD else (150, 196, 110)
            pygame.draw.rect(surface, color, (ox + x * cell, oy + y * cell, cell, cell))
    for t in world.things:
        color = {"lake": (90, 170, 220), "watering_can": (170, 180, 190), "compost_heap": (107, 74, 43)}.get(
            t.kind, (60, 110, 50) if "tree" in t.kind else (130, 124, 116))
        pygame.draw.rect(surface, color, (ox + t.x * cell, oy + t.y * cell, t.w * cell, t.h * cell))
    for (x, y), ch in world.channels.items():
        if ch.dug:
            pygame.draw.rect(surface, (90, 170, 220), (ox + x * cell + cell // 3, oy + y * cell + cell // 3,
                                                       max(1, cell // 3), max(1, cell // 3)))
    for b in world.buildings:
        r = pygame.Rect(ox + b.x * cell, oy + b.y * cell, b.w * cell, b.h * cell)
        pygame.draw.rect(surface, team_rgb(world.teams[b.team].color), r)
        pygame.draw.rect(surface, charts.INK, r, 1)
    heat: dict = {}
    for _, _, _, x, y, _ in world.deaths:  # 4x4-tile cells, shaded by how many fell there
        key = (x // 4, y // 4)
        heat[key] = heat.get(key, 0) + 1
    if heat:
        peak = max(heat.values())
        shade = pygame.Surface((cell * 4, cell * 4), pygame.SRCALPHA)
        for (hx, hy), n in heat.items():
            shade.fill((220, 60, 40, 40 + 150 * n // peak))
            surface.blit(shade, (ox + hx * 4 * cell, oy + hy * 4 * cell))
    for _, team, _, x, y, _ in world.deaths:
        cx, cy = ox + x * cell + cell // 2, oy + y * cell + cell // 2
        charts._mark(surface, "cross", team_rgb(world.teams[team].color), (cx, cy))
    pygame.draw.rect(surface, charts.INK, (ox, oy, cell * world.width, cell * world.height), 2)
    charts._text(surface, small, f"{len(world.deaths)} units fell; crosses are coloured by the army that lost them, "
                 "red shading shows where the most fell", (rect.x + 14, rect.bottom - 30), charts.MUTED)
    key = [((150, 196, 110), "grass"), ((196, 170, 120), "tilled field"), ((60, 110, 50), "trees"),
           ((130, 124, 116), "rocks"), ((107, 74, 43), "compost"), ((90, 170, 220), "lake and channels"),
           ((170, 180, 190), "Watering Can"), (charts.INK, "buildings, in army colours")]
    y = rect.y + 44
    for color, name in key:  # the map's colours, down the left side
        pygame.draw.rect(surface, color, (rect.x + 16, y + 2, 14, 14))
        charts._text(surface, small, name, (rect.x + 36, y))
        y += small.get_linesize() + 6


def timeline(world, recorder) -> charts.Timeline:
    lanes = []
    for team in world.teams:
        color = team_rgb(team.color)
        lane = charts.Lane(team.color.capitalize(), color)
        for start, end, *_ in (r[1:] for r in recorder.raids if r[0] == team.id):
            lane.spans.append((start, world.tick if end is None else end, color, "raid"))
        for tick, what, t, detail in world.events:
            if t != team.id:
                continue
            if what == "built":
                lane.marks.append((tick, (90, 140, 60), "diamond"))
            elif what == "ruined":
                lane.marks.append((tick, (200, 60, 40), "diamond"))
            elif what == "out":
                lane.marks.append((tick, charts.INK, "bar"))
        for tick, t, kind in world.sprouts:
            if t == team.id:
                lane.marks.append((tick, KIND_COLORS[kind], "dot"))
        for tick, t, kind, *_ in world.deaths:
            if t == team.id:
                lane.marks.append((tick, (200, 60, 40), "cross"))
        lanes.append(lane)
    legend = [((90, 140, 60), "diamond", "building grown"), ((200, 60, 40), "diamond", "building destroyed"),
              (KIND_COLORS["cabbage"], "dot", "unit sprouted"), ((200, 60, 40), "cross", "unit fell"),
              (charts.INK, "bar", "army out"), ((120, 120, 120), "bar", "bars: raids")]
    return charts.Timeline("Timeline", lanes, max(world.tick, 1), legend)


def army_table(world, recorder=None) -> charts.Table:
    header = ["Army", "Strategy", "Score", "Units", "Buildings", "Felled", "Lost", "Delivered", "Damage dealt", "Raids"]
    rows, colors = [], []
    raid_counts = {}
    for team_id, *_ in (recorder.raids if recorder is not None else ()):
        raid_counts[team_id] = raid_counts.get(team_id, 0) + 1
    for team in world.teams:
        tally = world.tally[team.id]
        units = sum(1 for u in world.units if u.team == team.id)
        buildings = sum(1 for b in world.buildings if b.team == team.id and b.progress >= b.work)
        name = team.color.capitalize() + ("" if team.alive else " (out)")
        rows.append([name, world.strategies[team.id], scoring.score(world, team).total, units, buildings,
                     sum(tally["felled"].values()), sum(tally["lost"].values()),
                     sum(tally["delivered"][r] for r in COUNTED), tally["damage_dealt"],
                     raid_counts.get(team.id, 0) if raid_counts else "-"])
        colors.append(team_rgb(team.color))
    return charts.Table(header, rows, colors)


def draw_moments(surface, rect: pygame.Rect, world, recorder, small) -> None:
    """The key moments of the match, as many as fit in `rect`."""
    from lettuce_conquer.sim.stats import key_moments
    line_h = small.get_linesize() + 2
    rows = max(1, rect.height // line_h)
    moments = key_moments(world, recorder, limit=rows - 1)
    charts._text(surface, small, "Key moments", (rect.x, rect.y + 3), charts.MUTED)
    if not moments:
        charts._text(surface, small, "nothing yet", (rect.x, rect.y + 3 + line_h), charts.MUTED)
    for i, (_, text) in enumerate(moments):
        charts._text(surface, small, text, (rect.x, rect.y + 3 + (i + 1) * line_h))


# ---------------------------------------------------------------- layout
def _grid(surface, items, area: pygame.Rect, cols: int, font, small) -> None:
    rows = max(1, -(-len(items) // cols))
    gap = 12
    cell_w = (area.width - gap * (cols - 1)) // cols
    cell_h = (area.height - gap * (rows - 1)) // rows
    for i, chart in enumerate(items):
        x = area.x + (i % cols) * (cell_w + gap)
        y = area.y + (i // cols) * (cell_h + gap)
        chart.draw(surface, pygame.Rect(x, y, cell_w, cell_h), font, small)


def draw_report(surface: pygame.Surface, world, recorder, result=None, rect: pygame.Rect | None = None,
                page: int = 0) -> list:
    """Draw one page of the report into `rect` of `surface` (all of it by default). Returns the page
    tabs' rectangles, in page order, so a click on one can switch page."""
    rect = rect or surface.get_rect()
    page %= len(PAGES)
    title_font = pygame.font.Font(None, 44)
    font = pygame.font.Font(None, 26)
    small = pygame.font.Font(None, 21)
    pygame.draw.rect(surface, BACKGROUND, rect, border_radius=12)
    pygame.draw.rect(surface, charts.INK, rect, 3, border_radius=12)
    pad = 18
    x, y = rect.x + pad, rect.y + pad
    title = surface.blit(title_font.render("Match report", True, charts.INK), (x, y))
    info = f"seed {world.seed}   {len(world.teams)} armies   tick {world.tick} ({charts.clock(world.tick)})"
    surface.blit(small.render(info, True, charts.MUTED), (title.right + 16, y + 12))
    tab_x = rect.right - pad
    tabs = [None] * len(PAGES)
    for i in range(len(PAGES) - 1, -1, -1):  # page tabs, top right
        text = small.render(f"{i + 1} {PAGES[i]}", True, charts.INK if i == page else charts.MUTED)
        tab = text.get_rect(topright=(tab_x, y + 8)).inflate(16, 8)
        if i == page:
            pygame.draw.rect(surface, charts.PAPER, tab, border_radius=6)
            pygame.draw.rect(surface, charts.INK, tab, 2, border_radius=6)
        surface.blit(text, text.get_rect(center=tab.center))
        tabs[i] = tab
        tab_x = tab.left - 6
    y = title.bottom + 6
    line = surface.blit(font.render(result_line(world, result), True, charts.INK), (x, y))
    y = line.bottom + 10
    body = pygame.Rect(x, y, rect.width - 2 * pad, rect.bottom - pad - y)
    name = PAGES[page]
    if name == "Overview":
        used = max(army_table(world, recorder).draw(surface, pygame.Rect(body.x, body.y, body.width, 200), font, small) + 10, 170)
        draw_moments(surface, pygame.Rect(body.x + body.width // 2 + 20, body.y, body.width // 2 - 20, used - 10),
                     world, recorder, small)
        _grid(surface, overview_charts(world, recorder), pygame.Rect(body.x, body.y + used, body.width, body.height - used),
              3, font, small)
    elif name == "Economy":
        items = economy_charts(world, recorder)
        _grid(surface, items, body, max(2, len(world.teams)), font, small)
    elif name == "Army":
        used = felled_table(world).draw(surface, pygame.Rect(body.x, body.y, body.width, 160), font, small) + 10
        _grid(surface, army_charts(world, recorder), pygame.Rect(body.x, body.y + used, body.width, body.height - used),
              2, font, small)
    elif name == "Battlefield":
        draw_battlefield(surface, body, world, font, small)
    else:
        used = milestone_table(world, recorder).draw(surface, pygame.Rect(body.x, body.y, body.width, 160), font, small)
        timeline(world, recorder).draw(surface, pygame.Rect(body.x, body.y + used + 10, body.width,
                                                            body.height - used - 10), font, small)
    return tabs


def save_report(path, world, recorder, result=None, size=REPORT_SIZE, pages=None) -> Path:
    """Draw the report headless and save it as PNG. With several pages, each page is saved next to `path`
    with its name added (report.png -> report_overview.png, report_economy.png, ...)."""
    if not pygame.get_init():
        pygame.init()
    if not pygame.font.get_init():
        pygame.font.init()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    pages = range(len(PAGES)) if pages is None else pages
    first = None
    for page in pages:
        surface = pygame.Surface(size)
        draw_report(surface, world, recorder, result, page=page)
        out = path if len(pages) == 1 else path.with_name(f"{path.stem}_{PAGES[page].lower()}{path.suffix}")
        pygame.image.save(surface, str(out))
        first = first or out
    return first
