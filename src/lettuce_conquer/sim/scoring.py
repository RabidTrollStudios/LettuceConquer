"""Scores: how much an army is worth right now, used to decide a match still undecided at its tick limit.

An army's score is what its standing assets cost: every living unit at its sprouting cost, every
building at its planting cost (a building still growing counts for the share it has grown), and the
Compost, Lumber and Stone in stock. Water isn't counted: it stays in the Watering Cans, which are
neutral and shared. An army that's out scores 0. Mirrored armies always have equal scores, so a
mirror match that reaches the limit is a draw.
"""
from __future__ import annotations

from dataclasses import dataclass

from lettuce_conquer.sim import data

STOCK_COUNTED = ("compost", "lumber", "stone")


@dataclass(frozen=True)
class Score:
    units: int
    buildings: int
    stock: int

    @property
    def total(self) -> int:
        return self.units + self.buildings + self.stock


def unit_value(kind: str) -> int:
    return sum(data.UNIT_COST[kind].values())


def building_value(b) -> int:
    full = sum(data.BUILD_COST.get(b.kind, {}).values())
    if b.work <= 0 or b.progress >= b.work:
        return full
    return full * b.progress // b.work


def score(world, team) -> Score:
    if not team.alive:
        return Score(0, 0, 0)
    units = sum(unit_value(u.kind) for u in world.units if u.team == team.id)
    buildings = sum(building_value(b) for b in world.buildings if b.team == team.id)
    stock = sum(team.stock[r] for r in STOCK_COUNTED)
    return Score(units, buildings, stock)


def army_value(world, team) -> int:
    """What the army's fighters cost (Spuds left out): a measure of fighting strength."""
    return sum(unit_value(u.kind) for u in world.units if u.team == team.id and u.kind in data.ATTACK)


def leader(world) -> int:
    """The team with the highest score, or -1 if the top is shared (a draw)."""
    totals = [(score(world, t).total, t.id) for t in world.teams]
    best = max(totals)[0]
    top = [tid for total, tid in totals if total == best]
    return top[0] if len(top) == 1 else -1
