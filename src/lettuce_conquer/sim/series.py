"""A series: the same strategies played over several seeds and every seating, with each game recorded,
so their curves can be averaged and compared (not just their wins counted).
"""
from __future__ import annotations

from dataclasses import dataclass, field

from lettuce_conquer.sim import data
from lettuce_conquer.sim import tournament as sim_tournament
from lettuce_conquer.sim.match import MatchSpec, play

MEASURES = ("score", "army_value")


@dataclass
class Game:
    seed: int
    seating: tuple            # strategy index per seat
    result: object            # MatchResult
    curves: dict              # strategy index -> {measure: [(tick, value)]}, income under "income"


@dataclass
class Series:
    cup: sim_tournament.Tournament          # the same fixtures, for standings and hashes
    games: list = field(default_factory=list)

    def run(self, progress=None) -> "Series":
        for fixture in self.cup.fixtures():
            spec = MatchSpec(fixture.seed, self.cup.armies, [self.cup.strategies[i] for i in fixture.seating],
                             self.cup.tick_limit)
            result, _, recorder = play(spec, record=True)
            curves = {}
            for seat, idx in enumerate(fixture.seating):
                history = recorder.armies[seat]
                curves[idx] = {m: history.series(m) for m in MEASURES}
                parts = [history.income(r) for r in data.RESOURCES if r != "water"]
                curves[idx]["income"] = [(t, sum(p[i][1] for p in parts)) for i, (t, _) in enumerate(parts[0])]
            self.games.append(Game(fixture.seed, fixture.seating, result, curves))
            self.cup.played.append(sim_tournament.Played(fixture, result))
            if progress is not None:
                progress(len(self.games), len(self.cup.fixtures()), self.games[-1])
        return self

    def band(self, strategy: int, measure: str, step: int = 100) -> tuple[list, list, list]:
        """(mean, low, high) of one strategy's curve over all its games, on a shared grid of ticks. A game
        that ended early keeps its last value to the end (a knocked-out army stays at 0)."""
        curves = [g.curves[strategy][measure] for g in self.games if strategy in g.curves]
        if not curves:
            return [], [], []
        end = max(c[-1][0] for c in curves)
        mean, low, high = [], [], []
        for tick in range(0, end + 1, step):
            values = [_value_at(c, tick) for c in curves]
            mean.append((tick, sum(values) // len(values)))
            low.append((tick, min(values)))
            high.append((tick, max(values)))
        return mean, low, high


def _value_at(curve: list, tick: int) -> int:
    """The curve's value at `tick` (the last sample at or before it)."""
    value = curve[0][1]
    for t, v in curve:
        if t > tick:
            break
        value = v
    return value


def make(refs, seeds, armies: int = 2, tick_limit: int = data.MATCH_TICK_LIMIT) -> Series:
    return Series(sim_tournament.make(refs, seeds, armies, tick_limit))
