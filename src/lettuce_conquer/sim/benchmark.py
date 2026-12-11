"""Benchmark strategies: a ladder of sixteen opponents in four tiers, and the matches that prove it.

The suite lives in lettuce_conquer/trees/strategies/ as files named `<tier>_<name>.json`, four per tier:
Easy, Medium, Hard and Impossible. They are ordinary strategies, made only of behavior trees (no
extra resources, no hidden information), so a student's strategy can be measured against them with the
same rules it plays by.

A ladder plays every strategy of each tier against every strategy of the tier below, on every seed, in
both seats, and checks the tier earns its place: each of its strategies must beat each strategy below
it (more wins than losses over all their games). The same suite, seeds and settings always give the
same results, and `table_hash()` proves it.
"""
from __future__ import annotations

import hashlib
import json
import os
from dataclasses import dataclass, field
from multiprocessing import Pool
from pathlib import Path

from lettuce_conquer.sim import armies as army_lib
from lettuce_conquer.sim import data
from lettuce_conquer.sim.match import MatchResult, MatchSpec, play

TIERS = ("easy", "medium", "hard", "impossible")
TIER_SIZE = 4
DEFAULT_SEEDS = (1, 2, 3)


@dataclass(frozen=True)
class Entry:
    tier: str
    ref: str          # the built-in strategy name, e.g. "hard_orchard"
    name: str         # its display name
    description: str


def suite() -> dict[str, list[Entry]]:
    """tier -> its strategies, in name order. Raises ValueError if a tier doesn't have exactly four."""
    out = {tier: [] for tier in TIERS}
    for ref in army_lib.builtin_names():
        tier = ref.split("_", 1)[0]
        if tier in out:
            strategy = army_lib.load(ref)
            out[tier].append(Entry(tier, ref, strategy.name, strategy.description))
    for tier, entries in out.items():
        if len(entries) != TIER_SIZE:
            raise ValueError(f"the {tier} tier has {len(entries)} strategies, not {TIER_SIZE}")
    return out


def tier_of(ref: str) -> str | None:
    tier = ref.split("_", 1)[0]
    return tier if tier in TIERS else None


@dataclass(frozen=True)
class Game:
    seed: int
    seating: tuple    # (strategy ref in seat 0, strategy ref in seat 1)

    def key(self) -> str:
        return f"{self.seed}:{self.seating[0]}:{self.seating[1]}"


@dataclass
class Record:
    """One strategy's games against one other: wins, draws and losses from the first one's side."""
    wins: int = 0
    draws: int = 0
    losses: int = 0

    @property
    def played(self) -> int:
        return self.wins + self.draws + self.losses

    @property
    def beats(self) -> bool:
        return self.wins > self.losses

    @property
    def percent(self) -> int:
        """Wins as a percent of games, a draw counting half."""
        return (200 * self.wins + 100 * self.draws) // (2 * self.played) if self.played else 0

    def add(self, other: "Record") -> None:
        self.wins += other.wins
        self.draws += other.draws
        self.losses += other.losses

    def __str__(self) -> str:
        return f"{self.wins}-{self.draws}-{self.losses}"


def _play(args: tuple) -> tuple[str, dict]:
    game, tick_limit = args
    result, _, _ = play(MatchSpec(game.seed, 2, list(game.seating), tick_limit))
    return game.key(), result.to_dict()


@dataclass
class Ladder:
    seeds: list = field(default_factory=lambda: list(DEFAULT_SEEDS))
    steps: list = field(default_factory=lambda: list(zip(TIERS, TIERS[1:])))   # (lower tier, upper tier)
    tick_limit: int = data.MATCH_TICK_LIMIT
    results: dict = field(default_factory=dict)    # game key -> MatchResult
    tiers: dict = field(default_factory=suite)

    # ---------------------------------------------------------------- scheduling
    def games(self) -> list[Game]:
        """Every upper strategy against every lower one, on every seed, in both seats."""
        out = []
        for lower, upper in self.steps:
            for up in self.tiers[upper]:
                for low in self.tiers[lower]:
                    for seed in self.seeds:
                        out.append(Game(seed, (up.ref, low.ref)))
                        out.append(Game(seed, (low.ref, up.ref)))
        return out

    def todo(self) -> list[Game]:
        return [g for g in self.games() if g.key() not in self.results]

    def run(self, jobs: int = 0, progress=None, save=None) -> "Ladder":
        """Play every game not yet played, `jobs` at a time (0: one per processor). `progress(done, total,
        game, result)` is called as each finishes and `save(ladder)` after it, so an interrupted run loses
        nothing."""
        todo = self.todo()
        total = len(self.games())
        by_key = {g.key(): g for g in todo}
        work = [(g, self.tick_limit) for g in todo]
        jobs = jobs or os.cpu_count() or 1

        def finish(key, raw):
            result = MatchResult.from_dict(raw)
            self.results[key] = result
            if progress is not None:
                progress(len(self.results), total, by_key[key], result)
            if save is not None:
                save(self)

        if jobs == 1 or len(work) <= 1:
            for item in work:
                finish(*_play(item))
        else:
            with Pool(min(jobs, len(work))) as pool:
                for key, raw in pool.imap_unordered(_play, work):
                    finish(key, raw)
        return self

    # ---------------------------------------------------------------- results
    def record(self, a: str, b: str) -> Record:
        """`a`'s record against `b` over the games played so far."""
        rec = Record()
        for seed in self.seeds:
            for seating, seat in (((a, b), 0), ((b, a), 1)):
                result = self.results.get(Game(seed, seating).key())
                if result is None:
                    continue
                if result.winner == seat:
                    rec.wins += 1
                elif result.winner < 0:
                    rec.draws += 1
                else:
                    rec.losses += 1
        return rec

    def step_record(self, lower: str, upper: str) -> Record:
        total = Record()
        for up in self.tiers[upper]:
            for low in self.tiers[lower]:
                total.add(self.record(up.ref, low.ref))
        return total

    def failures(self) -> list[tuple[str, str, Record]]:
        """Every (upper, lower, record) where the upper strategy doesn't beat the lower one."""
        out = []
        for lower, upper in self.steps:
            for up in self.tiers[upper]:
                for low in self.tiers[lower]:
                    rec = self.record(up.ref, low.ref)
                    if rec.played and not rec.beats:
                        out.append((up.ref, low.ref, rec))
        return out

    def complete(self) -> bool:
        return not self.todo()

    def passed(self) -> bool:
        return self.complete() and not self.failures()

    def format_table(self) -> str:
        lines = []
        for lower, upper in self.steps:
            step = self.step_record(lower, upper)
            lines.append(f"{upper.capitalize()} against {lower.capitalize()}: {step} "
                         f"({step.percent}% of {step.played} games)")
            lows = self.tiers[lower]
            width = max(len(e.name) for e in self.tiers[upper]) + 2
            lines.append(" " * width + "".join(f"{e.name[:12]:>14}" for e in lows))
            for up in self.tiers[upper]:
                cells = []
                for low in lows:
                    rec = self.record(up.ref, low.ref)
                    mark = "" if not rec.played else (" " if rec.beats else "!")
                    cells.append(f"{str(rec) + mark:>14}")
                lines.append(f"{up.name:<{width}}" + "".join(cells))
            lines.append("")
        played = len(self.results)
        total = len(self.games())
        if not self.complete():
            lines.append(f"{played} of {total} games played so far.")
        elif self.failures():
            lines.append("Not a ladder yet: '!' marks a strategy that doesn't beat one below it.")
        else:
            lines.append(f"Every strategy beats every strategy in the tier below ({total} games).")
        lines.append(f"Results hash {self.table_hash()}")
        return "\n".join(lines)

    def table_hash(self) -> str:
        rows = sorted((key, r.winner, r.reason, r.ticks, r.final_hash) for key, r in self.results.items())
        return hashlib.sha256(json.dumps(rows).encode("utf-8")).hexdigest()[:16]

    # ---------------------------------------------------------------- files
    def to_dict(self) -> dict:
        return {"seeds": self.seeds, "steps": [list(s) for s in self.steps], "tick_limit": self.tick_limit,
                "results": {key: r.to_dict() for key, r in sorted(self.results.items())}}

    def save(self, path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(json.dumps(self.to_dict(), indent=1), encoding="utf-8")
        tmp.replace(path)
        return path

    def load_results(self, path) -> int:
        """Take the results of games this ladder would play from a saved file (same tick limit only).
        Returns how many were taken."""
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        if int(raw.get("tick_limit", data.MATCH_TICK_LIMIT)) != self.tick_limit:
            raise ValueError(f"{path} was played with a different tick limit")
        wanted = {g.key() for g in self.games()}
        taken = 0
        for key, result in raw.get("results", {}).items():
            if key in wanted:
                self.results[key] = MatchResult.from_dict(result)
                taken += 1
        return taken


@dataclass
class Gauntlet(Ladder):
    """One strategy (`ref`: a built-in name or a file) against all sixteen, in both seats on every seed."""
    ref: str = ""

    def games(self) -> list[Game]:
        return [Game(seed, seating) for entries in self.tiers.values() for e in entries for seed in self.seeds
                for seating in ((self.ref, e.ref), (e.ref, self.ref))]

    def tier_records(self) -> dict[str, list[tuple[Entry, Record]]]:
        return {tier: [(e, self.record(self.ref, e.ref)) for e in entries] for tier, entries in self.tiers.items()}

    def highest_tier_beaten(self) -> str | None:
        """The highest tier whose every strategy it beats, along with every strategy of every tier below."""
        best = None
        for tier, rows in self.tier_records().items():
            if not all(rec.beats for _, rec in rows):
                break
            best = tier
        return best


def make(seeds=DEFAULT_SEEDS, tiers: list[str] | None = None, tick_limit: int = data.MATCH_TICK_LIMIT) -> Ladder:
    """A ladder over `seeds`, climbing through `tiers` (default all four, Easy to Impossible)."""
    tiers = list(tiers or TIERS)
    unknown = [t for t in tiers if t not in TIERS]
    if unknown or len(tiers) < 2:
        raise ValueError(f"name at least two tiers from {', '.join(TIERS)}")
    tiers = sorted(set(tiers), key=TIERS.index)
    return Ladder(list(seeds), list(zip(tiers, tiers[1:])), tick_limit)
