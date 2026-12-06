"""Matches: set one up, play it headless to the end, save it, and replay it exactly.

A match always ends. An army that loses its Greenhouse is out, and the last army standing wins (if the
last Greenhouses fall together, it's a draw). A match still undecided at its tick limit goes to the
army with the highest score (see scoring.py); a shared top score is a draw.

A match file holds the seed, the number of armies, the tick limit and every army's strategy with its
trees written out in full, so a replay doesn't depend on the trees installed today. It also holds the
result and the final state hash, so anyone can check a replay matches the original tick for tick.
"""
from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field
from pathlib import Path

from lettuce_conquer.sim import armies as army_lib
from lettuce_conquer.sim import data, scoring, stats
from lettuce_conquer.sim.world import World

FORMAT = "lettuce-conquer-match"
VERSION = 1
MAX_FILE_BYTES = 5_000_000
CHECKPOINT_EVERY = 1000   # ticks between the snapshots a replay keeps for jumping around


@dataclass
class MatchSpec:
    seed: int = 1
    teams: int = 2
    armies: list = field(default_factory=list)   # strategy refs, one per army (missing ones play the default)
    tick_limit: int = data.MATCH_TICK_LIMIT
    demo_army: bool = True

    def strategies(self) -> list:
        refs = list(self.armies) + ["default"] * (self.teams - len(self.armies))
        return [army_lib.load(r) for r in refs[:self.teams]]

    def to_dict(self) -> dict:
        """JSON-ready, with every strategy's trees written out in full."""
        return {"seed": self.seed, "teams": self.teams, "tick_limit": self.tick_limit,
                "demo_army": self.demo_army, "armies": [s.embedded() for s in self.strategies()]}

    @classmethod
    def from_dict(cls, raw) -> "MatchSpec":
        if not isinstance(raw, dict):
            raise ValueError("a match spec must be an object")
        try:
            seed, teams, limit = int(raw["seed"]), int(raw["teams"]), int(raw.get("tick_limit", data.MATCH_TICK_LIMIT))
        except (KeyError, TypeError, ValueError):
            raise ValueError("a match spec needs whole-number 'seed' and 'teams'") from None
        if teams not in (2, 3, 4):
            raise ValueError("a match has 2 to 4 armies")
        if not 1 <= limit <= 1_000_000:
            raise ValueError("'tick_limit' must be between 1 and 1,000,000")
        armies = raw.get("armies", [])
        if not isinstance(armies, list) or len(armies) > teams:
            raise ValueError("'armies' must be a list with at most one strategy per army")
        strategies = [army_lib.load(a) for a in armies]   # validates every tree now
        return cls(seed, teams, strategies, limit, bool(raw.get("demo_army", True)))


@dataclass
class MatchResult:
    winner: int                  # the winning army's index, or -1 for a draw
    reason: str                  # "knockout", "score", "mutual" (last Greenhouses fell together) or "tie"
    ticks: int
    scores: list                 # every army's final score
    strategies: list             # every army's strategy name
    fingerprints: list           # every army's strategy fingerprint (what it actually ran)
    final_hash: str
    summary: list = field(default_factory=list)   # per army headline numbers, when recorded

    def to_dict(self) -> dict:
        return {"winner": self.winner, "reason": self.reason, "ticks": self.ticks, "scores": self.scores,
                "strategies": self.strategies, "fingerprints": self.fingerprints, "final_hash": self.final_hash,
                "summary": self.summary}

    @classmethod
    def from_dict(cls, raw) -> "MatchResult":
        return cls(int(raw["winner"]), str(raw["reason"]), int(raw["ticks"]), list(raw["scores"]),
                   list(raw["strategies"]), list(raw.get("fingerprints", [])), str(raw["final_hash"]),
                   list(raw.get("summary", [])))

    def describe(self, colors=data.TEAM_COLORS) -> str:
        minutes, seconds = divmod(self.ticks // data.TICKS_PER_SECOND, 60)
        when = f"after {minutes}:{seconds:02d} ({self.ticks} ticks)"
        if self.winner < 0:
            how = "the last Greenhouses fell together" if self.reason == "mutual" else "the top scores were equal"
            return f"A draw {when}: {how}; scores {self.scores}"
        name = f"{colors[self.winner].capitalize()} ({self.strategies[self.winner]})"
        why = "knocked out every other army" if self.reason == "knockout" else "had the highest score at the limit"
        return f"{name} won {when}: {why}; scores {self.scores}"


def build_world(spec: MatchSpec) -> World:
    return World(seed=spec.seed, teams=spec.teams, demo_army=spec.demo_army, armies=spec.strategies())


def decided(world: World, tick_limit: int) -> bool:
    return world.winner is not None or world.tick >= tick_limit


def decide(world: World, tick_limit: int) -> tuple[int, str]:
    """(winner, reason) for a finished match (see the module docstring for the rule)."""
    if world.winner is not None:
        return world.winner, ("knockout" if world.winner >= 0 else "mutual")
    if world.tick < tick_limit:
        raise ValueError("the match isn't over yet")
    top = scoring.leader(world)
    return top, ("score" if top >= 0 else "tie")


def finish(world: World, spec: MatchSpec, recorder: stats.Recorder | None = None) -> MatchResult:
    winner, reason = decide(world, spec.tick_limit)
    strategies = spec.strategies()
    if recorder is not None:
        recorder.finish()
    return MatchResult(winner, reason, world.tick, [scoring.score(world, t).total for t in world.teams],
                       [s.name for s in strategies], [s.fingerprint() for s in strategies], world.state_hash(),
                       recorder.summary() if recorder is not None else [])


def play(spec: MatchSpec, record: bool = False, progress=None) -> tuple[MatchResult, World, stats.Recorder | None]:
    """Play a match headless to its end. `progress(world)` is called every 1,000 ticks if given."""
    world = build_world(spec)
    recorder = stats.Recorder(world) if record else None
    while not decided(world, spec.tick_limit):
        world.step()
        if recorder is not None:
            recorder.sample()
        if progress is not None and world.tick % 1000 == 0:
            progress(world)
    return finish(world, spec, recorder), world, recorder


# ---------------------------------------------------------------- match files
def save(path, spec: MatchSpec, result: MatchResult | None = None) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc = {"format": FORMAT, "version": VERSION, "spec": spec.to_dict(),
           "result": result.to_dict() if result is not None else None}
    path.write_text(json.dumps(doc, indent=1) + "\n", encoding="utf-8")
    return path


def load(path) -> tuple[MatchSpec, MatchResult | None]:
    """Read a match file. Raises ValueError (with the reason) for anything that isn't a valid match."""
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"no match file at {path}")
    if path.stat().st_size > MAX_FILE_BYTES:
        raise ValueError(f"{path} is too large to be a match file")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise ValueError(f"{path} is not valid JSON: {err}") from None
    if not isinstance(doc, dict) or doc.get("format") != FORMAT:
        raise ValueError(f"{path} is not a Lettuce Conquer match file")
    if doc.get("version") != VERSION:
        raise ValueError(f"{path} is match format version {doc.get('version')}; this game reads version {VERSION}")
    spec = MatchSpec.from_dict(doc.get("spec"))
    result = MatchResult.from_dict(doc["result"]) if doc.get("result") else None
    return spec, result


def verify(path) -> tuple[bool, str]:
    """Replay a saved match and check it ends exactly as recorded."""
    spec, expected = load(path)
    if expected is None:
        return False, "the file holds no result to check against"
    result, _, _ = play(spec)
    problems = []
    if result.final_hash != expected.final_hash:
        problems.append("the final state differs")
    if (result.winner, result.reason, result.ticks) != (expected.winner, expected.reason, expected.ticks):
        problems.append(f"the result differs ({result.describe()})")
    return (not problems, "replay matches the original exactly" if not problems else "; ".join(problems))


# ---------------------------------------------------------------- replays
class Replay:
    """A match that can be moved to any tick. Keeps a snapshot every CHECKPOINT_EVERY ticks, so jumping
    back only replays from the nearest snapshot instead of from the start."""

    def __init__(self, spec: MatchSpec, every: int = CHECKPOINT_EVERY, record: bool = True):
        self.spec = spec
        self.every = every
        self.world = build_world(spec)
        self.recorder = stats.Recorder(self.world) if record else None
        self.checkpoints = {0: self._snapshot()}

    def _snapshot(self):
        recorder = None
        if self.recorder is not None:  # copy the samples, not the world the recorder reads
            live, self.recorder.world = self.recorder.world, None
            recorder = copy.deepcopy(self.recorder)
            self.recorder.world = live
        return clone_world(self.world), recorder

    @property
    def over(self) -> bool:
        return decided(self.world, self.spec.tick_limit)

    def step(self) -> bool:
        """Advance one tick (until the match is over). Returns False once it's over."""
        if self.over:
            return False
        self.world.step()
        if self.recorder is not None:
            self.recorder.sample()
        if self.world.tick % self.every == 0 and self.world.tick not in self.checkpoints:
            self.checkpoints[self.world.tick] = self._snapshot()
        return True

    def seek(self, tick: int) -> World:
        """Move to `tick` (clamped to the match), replaying from the nearest snapshot at or before it."""
        tick = max(0, min(tick, self.spec.tick_limit))
        if tick < self.world.tick or tick - self.world.tick > self.every:
            start = max(t for t in self.checkpoints if t <= tick)
            if start > self.world.tick or tick < self.world.tick:
                world, recorder = self.checkpoints[start]
                self.world = clone_world(world)
                self.recorder = copy.deepcopy(recorder) if recorder is not None else None
                if self.recorder is not None:
                    self.recorder.world = self.world
                    self.recorder._last = -1
        while self.world.tick < tick and self.step():
            pass
        return self.world

    def result(self) -> MatchResult:
        return finish(self.world, self.spec, self.recorder)


def clone_world(world: World) -> World:
    """A deep copy of the world's game state. Trees are shared (they never change) and drawing caches
    kept on the world are left out."""
    memo = {id(world.trees): world.trees}
    for tree in world.trees.values():
        memo[id(tree)] = tree
    saved = {k: world.__dict__.pop(k) for k in list(world.__dict__) if k.startswith("_ground")}
    try:
        twin = copy.deepcopy(world, memo)
    finally:
        world.__dict__.update(saved)
    return twin
