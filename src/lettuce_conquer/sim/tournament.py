"""Tournaments: play strategies against each other and rank them fairly.

Seats are not equal. With three armies, the one in the corner between the other two is attacked by
both. So a tournament plays every group of strategies in every seating: each strategy takes each seat
equally often, and whatever a seat is worth cancels out of the standings. A strategy never plays
itself (two identical armies on a mirrored map can only draw).

Results are plain data. The same strategies, seeds and settings always give the same table, and
`table_hash()` proves it.
"""
from __future__ import annotations

import csv
import hashlib
import itertools
import json
from dataclasses import dataclass, field
from pathlib import Path

from lettuce_conquer.sim import armies as army_lib
from lettuce_conquer.sim import data
from lettuce_conquer.sim.match import MatchResult, MatchSpec, play

POINTS = {"win": 3, "draw": 1, "loss": 0}
RATING_START, RATING_K = 1000, 24   # Elo-style ratings, for display: how strategies compare match by match


@dataclass(frozen=True)
class Fixture:
    seed: int
    seating: tuple   # strategy index in each seat (army 0, army 1, ...)


@dataclass
class Played:
    fixture: Fixture
    result: MatchResult


@dataclass
class Standing:
    strategy: str
    played: int = 0
    wins: int = 0
    draws: int = 0
    losses: int = 0
    knockouts: int = 0          # wins by knocking every other army out
    score_share: int = 0        # its final score as a percent of the match total, summed over matches
    ticks_to_win: int = 0       # summed over wins (for the average)

    @property
    def points(self) -> int:
        return self.wins * POINTS["win"] + self.draws * POINTS["draw"]

    @property
    def win_rate(self) -> int:
        return 100 * self.wins // self.played if self.played else 0

    @property
    def mean_share(self) -> int:
        return self.score_share // self.played if self.played else 0

    @property
    def mean_win_ticks(self) -> int:
        return self.ticks_to_win // self.wins if self.wins else 0


@dataclass
class Tournament:
    strategies: list                         # Strategy objects, in the order given
    seeds: list
    armies: int = 2
    tick_limit: int = data.MATCH_TICK_LIMIT
    played: list = field(default_factory=list)

    # ---------------------------------------------------------------- scheduling
    def fixtures(self) -> list[Fixture]:
        """Every group of `armies` different strategies, in every seating, on every seed."""
        if len(self.strategies) < self.armies:
            raise ValueError(f"a {self.armies}-army tournament needs at least {self.armies} strategies")
        out = []
        for group in itertools.combinations(range(len(self.strategies)), self.armies):
            for seating in itertools.permutations(group):
                for seed in self.seeds:
                    out.append(Fixture(seed, seating))
        return out

    def run(self, progress=None, record: bool = False) -> "Tournament":
        """Play every fixture not yet played. `progress(done, total, played)` is called after each. With
        `record`, each result also carries its armies' headline numbers (slower)."""
        done = {p.fixture for p in self.played}
        todo = [f for f in self.fixtures() if f not in done]
        total = len(done) + len(todo)
        for fixture in todo:
            spec = MatchSpec(fixture.seed, self.armies, [self.strategies[i] for i in fixture.seating], self.tick_limit)
            result, _, _ = play(spec, record=record)
            entry = Played(fixture, result)
            self.played.append(entry)
            if progress is not None:
                progress(len(self.played), total, entry)
        return self

    # ---------------------------------------------------------------- results
    def standings(self) -> list[Standing]:
        """Ranked by points, then wins, then score share, then name (a fixed order for ties)."""
        table = {i: Standing(s.name) for i, s in enumerate(self.strategies)}
        for p in self.played:
            r = p.result
            total = sum(r.scores) or 1
            for seat, idx in enumerate(p.fixture.seating):
                row = table[idx]
                row.played += 1
                row.score_share += 100 * r.scores[seat] // total
                if r.winner == seat:
                    row.wins += 1
                    row.ticks_to_win += r.ticks
                    row.knockouts += r.reason == "knockout"
                elif r.winner < 0:
                    row.draws += 1
                else:
                    row.losses += 1
        return sorted(table.values(), key=lambda s: (-s.points, -s.wins, -s.score_share, s.strategy))

    def head_to_head(self) -> dict:
        """(a, b) -> [a's wins, draws, b's wins] over every match the two strategies both played in."""
        names = [s.name for s in self.strategies]
        out = {(a, b): [0, 0, 0] for a in names for b in names if a != b}
        for p in self.played:
            seats = [names[i] for i in p.fixture.seating]
            for i, a in enumerate(seats):
                for j, b in enumerate(seats):
                    if i == j:
                        continue
                    if p.result.winner == i:
                        out[(a, b)][0] += 1
                    elif p.result.winner == j:
                        out[(a, b)][2] += 1
                    elif p.result.winner < 0:
                        out[(a, b)][1] += 1
        return out

    def seat_wins(self) -> list[int]:
        """Wins by seat, whoever sat there: shows how much the seats themselves are worth."""
        wins = [0] * self.armies
        for p in self.played:
            if p.result.winner >= 0:
                wins[p.result.winner] += 1
        return wins

    def ratings(self) -> dict:
        """Elo-style ratings from every match in the order played. In a match of three or four armies, each
        pair of armies counts as a game between them (the winner beats each loser; everyone else draws)."""
        rating = {s.name: float(RATING_START) for s in self.strategies}
        for p in sorted(self.played, key=lambda p: (p.fixture.seed, p.fixture.seating)):
            names = [self.strategies[i].name for i in p.fixture.seating]
            change = {n: 0.0 for n in names}
            for i in range(len(names)):
                for j in range(i + 1, len(names)):
                    a, b = names[i], names[j]
                    expected = 1 / (1 + 10 ** ((rating[b] - rating[a]) / 400))
                    actual = 1.0 if p.result.winner == i else 0.0 if p.result.winner == j else 0.5
                    change[a] += RATING_K * (actual - expected)
                    change[b] -= RATING_K * (actual - expected)
            for n, delta in change.items():
                rating[n] += delta
        return {n: round(r) for n, r in rating.items()}

    def reasons(self) -> dict:
        out = {}
        for p in self.played:
            out[p.result.reason] = out.get(p.result.reason, 0) + 1
        return out

    def table_hash(self) -> str:
        """A fingerprint of every result: equal for any two runs with the same inputs."""
        rows = sorted((p.fixture.seed, p.fixture.seating, p.result.winner, p.result.reason, p.result.ticks,
                       tuple(p.result.scores), p.result.final_hash) for p in self.played)
        text = json.dumps([self.settings(), rows], separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]

    def settings(self) -> dict:
        return {"armies": self.armies, "tick_limit": self.tick_limit, "seeds": list(self.seeds),
                "strategies": [{"name": s.name, "fingerprint": s.fingerprint()} for s in self.strategies]}

    # ---------------------------------------------------------------- output
    def format_table(self) -> str:
        """The standings as an aligned text table, followed by the seat and head-to-head summaries."""
        rows = [("#", "Strategy", "P", "W", "D", "L", "Pts", "Win%", "KO", "Score%", "Avg win", "Rating")]
        ratings = self.ratings()
        for rank, s in enumerate(self.standings(), 1):
            avg = _clock(s.mean_win_ticks) if s.wins else "-"
            rows.append((str(rank), s.strategy, str(s.played), str(s.wins), str(s.draws), str(s.losses),
                         str(s.points), f"{s.win_rate}%", str(s.knockouts), f"{s.mean_share}%", avg,
                         str(ratings[s.strategy])))
        widths = [max(len(r[i]) for r in rows) for i in range(len(rows[0]))]
        lines = ["  ".join(c.ljust(w) if i == 1 else c.rjust(w) for i, (c, w) in enumerate(zip(r, widths)))
                 for r in rows]
        lines.insert(1, "-" * len(lines[0]))
        lines.append("")
        lines.append("Wins by seat (whoever sat there): " + ", ".join(
            f"{data.TEAM_COLORS[i]} {w}" for i, w in enumerate(self.seat_wins())))
        lines.append("How matches ended: " + ", ".join(f"{k} {v}" for k, v in sorted(self.reasons().items())))
        if self.armies == 2:
            lines.append("")
            lines.append("Head to head (row's wins-draws-losses against column):")
            names = [s.name for s in self.strategies]
            width = max(len(n) for n in names)
            lines.append(" " * width + "  " + "  ".join(n[:9].rjust(9) for n in names))
            h2h = self.head_to_head()
            for a in names:
                cells = ["-".rjust(9) if a == b else "-".join(map(str, h2h[(a, b)])).rjust(9) for b in names]
                lines.append(a.ljust(width) + "  " + "  ".join(cells))
        lines.append("")
        lines.append(f"{len(self.played)} matches, table hash {self.table_hash()}")
        return "\n".join(lines)

    def write_csv(self, path) -> Path:
        """Every match as a row: seed, seating, winner, how it ended, length, scores."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["seed"] + [f"army{i}" for i in range(self.armies)] +
                         ["winner", "winning_strategy", "reason", "ticks"] + [f"score{i}" for i in range(self.armies)])
            for p in self.played:
                names = [self.strategies[i].name for i in p.fixture.seating]
                r = p.result
                out.writerow([p.fixture.seed] + names + [r.winner, names[r.winner] if r.winner >= 0 else "",
                                                         r.reason, r.ticks] + list(r.scores))
        return path

    def write_standings_csv(self, path) -> Path:
        """The standings table as CSV: one row per strategy, best first."""
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        ratings = self.ratings()
        with path.open("w", newline="", encoding="utf-8") as f:
            out = csv.writer(f)
            out.writerow(["rank", "strategy", "played", "wins", "draws", "losses", "points", "win_rate",
                          "knockouts", "mean_score_share", "mean_win_ticks", "rating"])
            for rank, s in enumerate(self.standings(), 1):
                out.writerow([rank, s.strategy, s.played, s.wins, s.draws, s.losses, s.points, s.win_rate,
                              s.knockouts, s.mean_share, s.mean_win_ticks, ratings[s.strategy]])
        return path

    def to_dict(self) -> dict:
        return {
            "settings": self.settings(),
            "standings": [{"strategy": s.strategy, "played": s.played, "wins": s.wins, "draws": s.draws,
                           "losses": s.losses, "points": s.points, "knockouts": s.knockouts,
                           "mean_score_share": s.mean_share, "mean_win_ticks": s.mean_win_ticks}
                          for s in self.standings()],
            "seat_wins": self.seat_wins(),
            "matches": [{"seed": p.fixture.seed, "seating": list(p.fixture.seating), **p.result.to_dict()}
                        for p in self.played],
            "table_hash": self.table_hash(),
        }

    def write_json(self, path) -> Path:
        path = Path(path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(self.to_dict(), indent=1) + "\n", encoding="utf-8")
        return path

    def resume_from(self, path) -> int:
        """Take the results already played from a tournament JSON file written for the same strategies,
        seeds and settings (by --resume or --json). Returns how many matches it took."""
        doc = _read_json(path)
        if doc.get("settings") != self.settings():
            raise ValueError(f"{path} is from a different tournament (strategies, seeds or settings differ)")
        wanted = set(self.fixtures())
        have = {p.fixture for p in self.played}
        taken = 0
        for m in doc.get("matches", []):
            fixture = Fixture(int(m["seed"]), tuple(m["seating"]))
            if fixture in wanted and fixture not in have:
                self.played.append(Played(fixture, MatchResult.from_dict(m)))
                have.add(fixture)
                taken += 1
        return taken


class _Named:
    """A strategy known only by name and fingerprint (a tournament loaded from its results file)."""

    def __init__(self, name: str, fingerprint: str):
        self.name = name
        self._fingerprint = fingerprint

    def fingerprint(self) -> str:
        return self._fingerprint


def _read_json(path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise ValueError(f"no file at {path}")
    try:
        doc = json.loads(path.read_text(encoding="utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as err:
        raise ValueError(f"{path} is not valid JSON: {err}") from None
    if not isinstance(doc, dict) or "settings" not in doc:
        raise ValueError(f"{path} is not a tournament results file")
    return doc


def load_results(path) -> Tournament:
    """A finished tournament rebuilt from its JSON results file, without replaying anything."""
    doc = _read_json(path)
    settings = doc["settings"]
    strategies = [_Named(s["name"], s["fingerprint"]) for s in settings["strategies"]]
    cup = Tournament(strategies, list(settings["seeds"]), int(settings["armies"]), int(settings["tick_limit"]))
    for m in doc.get("matches", []):
        cup.played.append(Played(Fixture(int(m["seed"]), tuple(m["seating"])), MatchResult.from_dict(m)))
    return cup


def _clock(ticks: int) -> str:
    minutes, seconds = divmod(ticks // data.TICKS_PER_SECOND, 60)
    return f"{minutes}:{seconds:02d}"


def parse_seeds(text: str) -> list[int]:
    """'1-4,7,9' -> [1, 2, 3, 4, 7, 9]."""
    seeds = []
    for part in text.split(","):
        part = part.strip()
        if not part:
            continue
        if "-" in part:
            lo, hi = (int(x) for x in part.split("-", 1))
            if hi < lo:
                raise ValueError(f"seed range {part!r} runs backwards")
            seeds.extend(range(lo, hi + 1))
        else:
            seeds.append(int(part))
    if not seeds:
        raise ValueError("no seeds given")
    return seeds


def make(refs, seeds, armies: int = 2, tick_limit: int = data.MATCH_TICK_LIMIT) -> Tournament:
    """A tournament from strategy refs (built-in names, file paths or dicts). Duplicate names get a number."""
    strategies = [army_lib.load(r) for r in refs]
    seen = {}
    for s in strategies:
        seen[s.name] = seen.get(s.name, 0) + 1
        if seen[s.name] > 1:
            s.name = f"{s.name} {seen[s.name]}"
    return Tournament(strategies, list(seeds), armies, tick_limit)
