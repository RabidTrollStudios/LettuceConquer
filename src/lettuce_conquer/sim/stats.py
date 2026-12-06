"""Match statistics: a recorder that samples every army over time, for reports and charts.

The recorder only reads the world. It is never stored in the world and never hashed, so recording a
match can't change how it plays.
"""
from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

from lettuce_conquer.sim import data, scoring

SAMPLE_EVERY = 50   # ticks between samples (5 game seconds)


@dataclass
class Sample:
    tick: int
    score: int
    army_value: int                         # what its fighters cost
    units: dict                             # kind -> count alive
    stock: dict                             # resource -> amount in stock
    delivered: dict                         # resource -> delivered so far (running total)
    spent: dict                             # resource -> spent so far (running total)
    buildings: int                          # grown buildings
    alive: bool


@dataclass
class ArmyHistory:
    team: int
    color: str
    strategy: str
    samples: list = field(default_factory=list)

    def series(self, name: str, key: str | None = None) -> list[tuple[int, int]]:
        """(tick, value) pairs of one recorded quantity: a field, or one entry of a dict field."""
        out = []
        for s in self.samples:
            value = getattr(s, name)
            if key is not None:
                value = value.get(key, 0)
            elif isinstance(value, dict):
                value = sum(value.values())
            out.append((s.tick, int(value)))
        return out

    def income(self, resource: str, window: int = 600, measure: str = "delivered") -> list[tuple[int, int]]:
        """Delivered (or, with measure="spent", spent) per minute of game time, measured over the last
        `window` ticks at each sample."""
        totals = self.series(measure, resource)
        out = []
        for i, (tick, total) in enumerate(totals):
            j = i
            while j > 0 and tick - totals[j - 1][0] <= window:
                j -= 1
            span = tick - totals[j][0]
            out.append((tick, (total - totals[j][1]) * 600 // span if span else 0))
        return out


class Recorder:
    """Attach to a world, call `sample()` every tick (it only records every SAMPLE_EVERY ticks)."""

    def __init__(self, world, every: int = SAMPLE_EVERY):
        self.world = world
        self.every = every
        self.armies = [ArmyHistory(t.id, t.color, world.strategies[t.id]) for t in world.teams]
        self.raids: list[list] = []   # [team, start tick, end tick or None, target id]: when armies raided
        self._last = -1
        self.sample(force=True)

    def _watch_raids(self) -> None:
        """A raid starts when a planner sets a target and ends when it clears it (or the army is out)."""
        for team in self.world.teams:
            target = team.bb.get("target") if team.alive else None
            current = next((r for r in self.raids if r[0] == team.id and r[2] is None), None)
            if current is not None and current[3] != target:
                current[2] = self.world.tick
                current = None
            if current is None and target is not None:
                self.raids.append([team.id, self.world.tick, None, target])

    def sample(self, force: bool = False) -> None:
        w = self.world
        self._watch_raids()
        if w.tick == self._last or (not force and w.tick % self.every):
            return
        self._last = w.tick
        for team, history in zip(w.teams, self.armies):
            units = Counter(u.kind for u in w.units if u.team == team.id)
            grown = sum(1 for b in w.buildings if b.team == team.id and b.progress >= b.work)
            history.samples.append(Sample(
                tick=w.tick,
                score=scoring.score(w, team).total,
                army_value=scoring.army_value(w, team),
                units={k: units.get(k, 0) for k in data.UNIT_SPEED},
                stock=dict(team.stock),
                delivered=dict(w.tally[team.id]["delivered"]),
                spent=dict(w.tally[team.id]["spent"]),
                buildings=grown,
                alive=team.alive,
            ))

    def finish(self) -> None:
        """Record the final moment too (matches rarely end on a sample tick)."""
        self.sample(force=True)

    def to_rows(self) -> list[dict]:
        """Every sample of every army as flat rows (for CSV export)."""
        rows = []
        for history in self.armies:
            for s in history.samples:
                row = {"tick": s.tick, "army": history.color, "strategy": history.strategy, "alive": int(s.alive),
                       "score": s.score, "army_value": s.army_value, "buildings": s.buildings}
                row.update({f"units_{k}": v for k, v in s.units.items()})
                row.update({f"stock_{k}": v for k, v in s.stock.items()})
                row.update({f"delivered_{k}": v for k, v in s.delivered.items()})
                row.update({f"spent_{k}": v for k, v in s.spent.items()})
                rows.append(row)
        return rows

    def summary(self) -> list[dict]:
        """Per army: the headline numbers of the whole match."""
        w = self.world
        out = []
        for team, history in zip(w.teams, self.armies):
            tally = w.tally[team.id]
            peak = max((s.army_value for s in history.samples), default=0)
            out.append({
                "team": team.id, "color": team.color, "strategy": history.strategy, "alive": team.alive,
                "score": scoring.score(w, team).total,
                "delivered": dict(tally["delivered"]), "spent": dict(tally["spent"]),
                "sprouted": dict(tally["sprouted"]), "lost": dict(tally["lost"]), "felled": dict(tally["felled"]),
                "built": dict(tally["built"]), "wrecked": dict(tally["wrecked"]), "ruined": dict(tally["ruined"]),
                "damage_dealt": tally["damage_dealt"], "damage_taken": tally["damage_taken"],
                "peak_army_value": peak,
                "raids": sum(1 for r in self.raids if r[0] == team.id),
            })
        return out


def _clock(tick: int) -> str:
    minutes, seconds = divmod(tick // data.TICKS_PER_SECOND, 60)
    return f"{minutes}:{seconds:02d}"


def key_moments(world, recorder, limit: int = 8) -> list[tuple[int, str]]:
    """The moments that shaped the match, in order, each from recorded data: the first unit to fall,
    raids, destroyed buildings, armies knocked out, changes of the lead and the biggest fight."""
    from lettuce_conquer.units import UNITS
    color = [t.color.capitalize() for t in world.teams]
    moments: list[tuple[int, int, str]] = []   # (tick, importance, text)
    if world.deaths:
        tick, team, kind, _, _, by = world.deaths[0]
        killer = f" to {' and '.join(color[b] for b in by)}" if by else ""
        moments.append((tick, 2, f"First blood: {color[team]}'s {UNITS[kind].name} fell{killer}"))
    owner = {b.id: b.team for b in world.buildings}
    for tick, what, team, detail in world.events:
        if what == "out":
            moments.append((tick, 4, f"{color[team]} was knocked out"))
        elif what == "ruined":
            name = detail.replace("_", " ").title()
            moments.append((tick, 3, f"{color[team]}'s {name} was destroyed"))
    for team, start, end, target in recorder.raids:
        victim = owner.get(target)
        whose = f" on {color[victim]}" if victim is not None else ""
        moments.append((start, 2, f"{color[team]} launched a raid{whose}"))
    leader = None
    for i in range(len(recorder.armies[0].samples)):
        scores = [(h.samples[i].score, h.team) for h in recorder.armies]
        best = max(scores)
        top = [t for s, t in scores if s == best[0]]
        now = top[0] if len(top) == 1 else None
        if now is not None and leader is not None and now != leader:
            tick = recorder.armies[0].samples[i].tick
            moments.append((tick, 1, f"{color[now]} took the lead ({best[0]} points)"))
        if now is not None:
            leader = now
    window = 300  # the 30 seconds with the most units falling
    best_count, best_tick = 0, 0
    ticks = [d[0] for d in world.deaths]
    for i, start in enumerate(ticks):
        count = sum(1 for t in ticks[i:] if t < start + window)
        if count > best_count:
            best_count, best_tick = count, start
    if best_count >= 4:
        moments.append((best_tick, 3, f"Biggest fight: {best_count} units fell within 30 seconds"))
    moments.sort(key=lambda m: (m[0], -m[1]))
    if len(moments) > limit:  # keep the most important, then put them back in time order
        keep = sorted(moments, key=lambda m: (-m[1], m[0]))[:limit]
        moments = sorted(keep, key=lambda m: (m[0], -m[1]))
    return [(tick, f"{_clock(tick)}  {text}") for tick, _, text in moments]


MILESTONES = ("first sprout", "first fighter building", "first raid", "peak fighting strength", "knocked out")


def milestones(world, recorder) -> list[dict]:
    """Per army, when it reached each milestone (a tick, or None if it never did)."""
    fighter_buildings = {k for k, unit in data.SPROUTS.items() if unit in data.ATTACK}
    out = []
    for team, history in zip(world.teams, recorder.armies):
        sprouts = [t for t, who, _ in world.sprouts if who == team.id]
        built = [t for t, what, who, kind in world.events if what == "built" and who == team.id
                 and kind in fighter_buildings]
        raids = [r[1] for r in recorder.raids if r[0] == team.id]
        out_at = [t for t, what, who, _ in world.events if what == "out" and who == team.id]
        peak = max(history.samples, key=lambda s: (s.army_value, -s.tick), default=None)
        out.append({
            "first sprout": sprouts[0] if sprouts else None,
            "first fighter building": built[0] if built else None,
            "first raid": raids[0] if raids else None,
            "peak fighting strength": peak.tick if peak is not None and peak.army_value else None,
            "peak value": peak.army_value if peak is not None else 0,
            "knocked out": out_at[0] if out_at else None,
        })
    return out
