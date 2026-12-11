"""The game world and its fixed-step update.

Each tick: stumps regrow, every team's planner tree runs, then every unit's tree (in id order), then
Scarecrows shoot, then every hit made this tick lands at once (so no army strikes first), then sprouting
buildings draw water and finish units, then units move. A unit only walks while one of its
tree's move actions is running. Units never share a tile: a unit reserves the next tile before
stepping into it, and waits (then re-plans) if it's taken.
"""
from __future__ import annotations

import hashlib
import json
from collections import deque
from dataclasses import asdict, dataclass, field
from math import isqrt

from lettuce_conquer.buildings import BUILDINGS
from lettuce_conquer.sim import armies as army_lib
from lettuce_conquer.sim import bt, data, mapgen, pathfind
from lettuce_conquer.sim.rng import Rng, seed_state

T = data.TILE
ORTHOGONAL = pathfind.STEPS[:4]
NEUTRAL = -1  # the team of channel tiles nobody owns (each Watering Can's outlet)


@dataclass
class Unit:
    id: int
    team: int
    kind: str
    x: int                  # feet position, world units
    y: int
    prev_x: int             # position at the start of the tick (for smooth drawing)
    prev_y: int
    tree: str               # behavior tree name
    path: list = field(default_factory=list)       # tiles still to walk, as [x, y]
    bb: dict = field(default_factory=dict)         # blackboard
    bt_state: dict = field(default_factory=dict)   # the tree's running memory
    carry_kind: str = ""                           # resource being carried
    carry: int = 0
    reserved: list | None = None                   # the tile it is stepping into
    wait_ticks: int = 0                            # ticks spent blocked by another unit
    stuck: bool = False                            # blocked long enough to re-plan around units
    trace: dict = field(default_factory=dict)      # node statuses from the last tick (inspection only)
    move_requested: bool = False
    hp: int = 0
    next_attack: int = 0                           # tick it can hit again
    battle_until: int = -1                         # in battle mode (and drawn so) until this tick
    shot: list | None = None                       # last hit: [target x, target y, tick] (for drawing)
    worked: int = -1                               # last tick it harvested, tended or dug (drawing only)


@dataclass
class Building:
    id: int
    team: int
    kind: str
    x: int      # top-left tile
    y: int
    w: int
    h: int
    state: str = "grown"     # planted -> sprout -> grown; "sprouting" while a unit grows inside
    progress: int = 0        # tending done, in points (data.PACE per Spud-tick, more on fertile ground)
    work: int = 0            # points of tending needed to be grown
    fertile: int = 0         # percent faster growing and sprouting, from field tiles under it
    can: int = 0             # the Watering Can its channel was planned from (0: none yet)
    sprout_kind: str = ""    # unit being sprouted
    sprout_left: int = 0     # points of sprouting left (data.PACE a tick, more on fertile ground)
    water_owed: int = 0      # water still to draw for it
    hp: int = 0
    next_attack: int = 0     # Scarecrows: tick the crow can strike again
    inlet: list | None = None  # the edge tile its irrigation channel ends on (chosen when the channel is planned)


@dataclass
class Thing:
    """Neutral map features: trees, rocks, lakes, compost heaps, watering cans."""
    id: int
    kind: str
    x: int
    y: int
    w: int = 1
    h: int = 1
    state: str = "full"
    amount: int = 0       # resource left (water, for a Watering Can)
    max_amount: int = 0
    regrow_at: int = -1   # tick a stump grows back (trees only)


@dataclass
class Channel:
    """One tile of irrigation ditch. Planned first, then dug by Spuds; water flows once dug."""
    x: int
    y: int
    team: int       # who planned it (and digs it); NEUTRAL for a can's ready-made outlet tile
    order: int      # digging order (planned routes are dug from the can outward)
    dug: bool = False
    progress: int = 0
    paid: bool = False


@dataclass
class Team:
    id: int
    color: str
    quadrant: int
    spawn: tuple
    tree: str                                       # the planner's behavior tree
    rng_state: int = 0                              # the team's own random stream (identical for every team)
    stock: dict = field(default_factory=lambda: {r: 0 for r in data.RESOURCES})
    bb: dict = field(default_factory=dict)
    bt_state: dict = field(default_factory=dict)
    trace: dict = field(default_factory=dict)
    alive: bool = True                              # out once its Greenhouse is destroyed


def _box_distance(tile, o) -> int:
    """Steps (diagonals count as one) from a tile to the nearest tile of o's base."""
    x, y = tile
    return max(abs(x - min(max(x, o.x), o.x + o.w - 1)), abs(y - min(max(y, o.y), o.y + o.h - 1)))


def new_tally() -> dict:
    """What one army has done so far. Kept for reports only: never read by the rules or hashed."""
    kinds = tuple(data.UNIT_SPEED)
    return {
        "delivered": {r: 0 for r in data.RESOURCES},   # resources handed in (after the Root Cellar bonus)
        "spent": {r: 0 for r in data.RESOURCES},       # resources paid for buildings, channels and sprouts
        "sprouted": {k: 0 for k in kinds},             # units grown
        "lost": {k: 0 for k in kinds},                 # its own units that fell
        "felled": {k: 0 for k in kinds},               # enemy units that fell to its hits
        "built": {k: 0 for k in data.BUILD_WORK},      # buildings that finished growing
        "wrecked": {k: 0 for k in data.BUILD_WORK},    # enemy buildings it destroyed
        "ruined": {k: 0 for k in data.BUILD_WORK},     # its own buildings destroyed
        "damage_dealt": 0,
        "damage_taken": 0,
    }


class World:
    def __init__(self, seed: int = 1, teams: int = 2, demo_army: bool = True, trees: dict | None = None,
                 armies: list | None = None):
        """A new game. `armies` gives each army a strategy (a built-in name, a file path, a strategy dict
        or a Strategy); armies without one play the default trees. `trees` overrides kinds for everyone."""
        if teams not in mapgen.TEAM_QUADRANTS:
            raise ValueError("2 to 4 teams")
        layout = mapgen.generate(seed)
        self.seed, self.tick = seed, 0
        self.rng = Rng(seed_state(seed ^ 0x5EED))  # its own stream, separate from map generation
        self.width, self.height, self.tiles = layout.width, layout.height, layout.tiles
        self.fields = layout.fields  # tilled plots as (x, y, w, h); their tiles are also marked in `tiles`
        self.trees: dict[str, dict] = {}      # tree key -> tree, for every tree any army runs
        self.army_trees: list[dict] = []     # per army: kind -> tree key
        self.strategies: list[str] = []      # per army: the strategy's name (display only)
        for i in range(teams):
            spec = armies[i] if armies and i < len(armies) and armies[i] is not None else None
            strategy = army_lib.load(spec) if spec is not None else army_lib.Strategy("Default")
            if trees:
                strategy = army_lib.Strategy(strategy.name, {**strategy.trees, **trees}, strategy.description)
            keys = {}
            for kind, (key, tree) in strategy.resolved().items():
                self.trees[key] = tree
                keys[kind] = key
            self.army_trees.append(keys)
            self.strategies.append(strategy.name)
        self.tally = [new_tally() for _ in range(teams)]
        self.events: list[tuple] = []   # (tick, what, team, detail) for reports; never read by the rules
        self.deaths: list[tuple] = []   # (tick, team, kind, tile x, tile y, armies that felled it); reports only
        self.sprouts: list[tuple] = []  # (tick, team, kind); reports only
        self._next_id = 1
        self.things: list[Thing] = []
        for f in layout.features:
            full = data.CAN_CAPACITY if f.kind == "watering_can" else data.YIELDS.get(f.kind, ("", 0))[1]
            amount = data.CAN_START if f.kind == "watering_can" else full  # cans start part full: fetch water early
            thing = Thing(self._new_id(), f.kind, f.x, f.y, f.w, f.h, amount=amount, max_amount=full)
            if f.kind == "watering_can":
                self._set_level(thing)
            self.things.append(thing)
        self.channels: dict[tuple[int, int], Channel] = {}
        self.winner: int | None = None   # once decided: the last team standing, or -1 for a draw
        self._hits: list = []            # hits made this tick, landing together at the end of it
        self._channel_order = 0
        self.teams: list[Team] = []
        self.buildings: list[Building] = []
        self.units: list[Unit] = []
        for i, q in enumerate(mapgen.TEAM_QUADRANTS[teams]):
            base = layout.bases[q]
            team = Team(i, data.TEAM_COLORS[i], q, tuple(base["spawn"]), self.army_trees[i]["planner"],
                        rng_state=seed_state(seed ^ 0x7EA4))
            self.teams.append(team)
            work = data.BUILD_WORK["greenhouse"] * data.PACE
            self.buildings.append(Building(self._new_id(), i, "greenhouse", *base["greenhouse"], work=work,
                                           progress=work, hp=data.BUILDING_HP["greenhouse"]))
            kinds = ("spud",) + (data.DEMO_ARMY if demo_army else ())
            for kind, tile in zip(kinds, [base["spawn"], *base["demo_spawns"]]):
                self._spawn(team, kind, *tile)
        self.blocked = {(o.x + i, o.y + j) for o in self.things + self.buildings for i in range(o.w) for j in range(o.h)}
        for can in self.things:  # each can's puddle comes with its first channel tile already dug, free and neutral
            out = self.outlet_tile(can) if can.kind == "watering_can" else None
            if out is not None and self.walkable(*out):
                self.channels[out] = Channel(out[0], out[1], NEUTRAL, self._channel_order, dug=True, paid=True)
                self._channel_order += 1

    # ------------------------------------------------------------ queries
    def walkable(self, x: int, y: int) -> bool:
        return 0 <= x < self.width and 0 <= y < self.height and (x, y) not in self.blocked

    def occupant(self, tile: tuple[int, int], ignore: Unit | None = None) -> Unit | None:
        """The unit standing on (or stepping into) `tile`, other than `ignore`."""
        tile = tuple(tile)
        index = self.__dict__.get("_occupancy")
        if index is not None:  # trees are running: nobody moves, so the tile index built for them holds
            for u in index.get(tile, ()):
                if u is not ignore:
                    return u
            return None
        for u in self.units:
            if u is not ignore and (self.tile_of(u) == tile or (u.reserved is not None and tuple(u.reserved) == tile)):
                return u
        return None

    def free(self, x: int, y: int, ignore: Unit | None = None) -> bool:
        """Walkable and nobody else on it."""
        return self.walkable(x, y) and self.occupant((x, y), ignore) is None

    @staticmethod
    def center(x: int, y: int) -> tuple[int, int]:
        return x * T + T // 2, y * T + T // 2

    @staticmethod
    def tile_of(unit: Unit) -> tuple[int, int]:
        return unit.x // T, unit.y // T

    @staticmethod
    def at_center(unit: Unit) -> bool:
        return unit.x % T == T // 2 and unit.y % T == T // 2

    def entity(self, eid) -> Thing | Building | None:
        for o in self.things:
            if o.id == eid:
                return o
        for b in self.buildings:
            if b.id == eid:
                return b
        return None

    @staticmethod
    def ring(o) -> list[tuple[int, int]]:
        """The tiles touching an object's footprint (diagonals too), in a fixed order."""
        x0, y0, x1, y1 = o.x - 1, o.y - 1, o.x + o.w, o.y + o.h
        top = [(x, y0) for x in range(x0, x1 + 1)]
        right = [(x1, y) for y in range(y0 + 1, y1 + 1)]
        bottom = [(x, y1) for x in range(x1 - 1, x0 - 1, -1)]
        left = [(x0, y) for y in range(y1 - 1, y0, -1)]
        return top + right + bottom + left

    # ------------------------------------------------------------ fairness: mirrored tie-breaks
    # Every army starts in a mirrored copy of the same quarter. Whenever a choice is a tie, it is broken
    # in the team's own mirrored view of the map, so mirrored teams always make mirrored choices.
    @staticmethod
    def flips(team: Team) -> tuple[int, int]:
        """(-1 or 1, -1 or 1): whether the team's quarter is mirrored left-right and top-bottom."""
        return (-1 if team.quadrant in (1, 3) else 1), (-1 if team.quadrant in (2, 3) else 1)

    def flips_at(self, o) -> tuple[int, int]:
        """The same, for whichever quarter of the map an object sits in."""
        return (1 if 2 * o.x + o.w <= self.width else -1), (1 if 2 * o.y + o.h <= self.height else -1)

    def local(self, team: Team, x: int, y: int) -> tuple[int, int]:
        """A tile as the team sees it: mapped back into the top-left quarter's orientation."""
        sx, sy = self.flips(team)
        return (x if sx > 0 else self.width - 1 - x), (y if sy > 0 else self.height - 1 - y)

    def local_corner(self, team: Team, o) -> tuple[int, int]:
        """An object's footprint corner as the team sees it (the mirror of its top-left)."""
        sx, sy = self.flips(team)
        return (o.x if sx > 0 else self.width - o.x - o.w), (o.y if sy > 0 else self.height - o.y - o.h)

    def roll(self, team: Team, lo: int, hi: int) -> int:
        """A random int in [lo, hi] from the team's own stream: mirrored teams roll the same numbers."""
        rng = Rng(team.rng_state)
        value = rng.randint(lo, hi)
        team.rng_state = rng.state
        return value

    def steps_for(self, team: Team, steps=pathfind.STEPS) -> tuple:
        sx, sy = self.flips(team)
        return tuple((dx * sx, dy * sy) for dx, dy in steps)

    def nearest_walkable(self, x: int, y: int, team: Team | None = None, ignore: Unit | None = None,
                         need_free: bool = False) -> tuple[int, int]:
        """The closest walkable (or, with need_free, unoccupied) tile to (x, y), searching outward in a
        fixed order (mirrored for `team`)."""
        x, y = min(max(x, 0), self.width - 1), min(max(y, 0), self.height - 1)
        sx, sy = self.flips(team) if team is not None else (1, 1)
        seen, queue = {(x, y)}, deque([(x, y)])
        while queue:
            here = queue.popleft()
            if self.free(*here, ignore) if need_free else self.walkable(*here):
                return here
            hx, hy = here
            for nxt in ((hx + sx, hy), (hx - sx, hy), (hx, hy + sy), (hx, hy - sy)):
                if 0 <= nxt[0] < self.width and 0 <= nxt[1] < self.height and nxt not in seen:
                    seen.add(nxt)
                    queue.append(nxt)
        raise RuntimeError("no walkable tile on the map")

    def team_of(self, unit: Unit) -> Team:
        return self.teams[unit.team]

    # ------------------------------------------------------------ economy
    def take(self, thing: Thing, n: int) -> int:
        """Remove up to n resource from a map feature; returns how much was taken."""
        if thing.kind in data.ENDLESS:
            return n
        n = min(n, thing.amount)
        thing.amount -= n
        if thing.kind in data.TREES:
            thing.state = "full" if thing.amount == thing.max_amount else ("half" if thing.amount else "stump")
            if thing.amount == 0:
                thing.regrow_at = self.tick + data.TREE_REGROW_TICKS
        elif thing.amount == 0 and thing.kind not in data.REFILLS:  # rocks and fallen-unit piles are used up for good
            self.things.remove(thing)
            self.blocked -= {(thing.x + i, thing.y + j) for i in range(thing.w) for j in range(thing.h)}
        elif not thing.kind.startswith("remains"):  # fallen-unit piles have one look
            self._set_level(thing)
        return n

    def pour(self, can: Thing, n: int) -> int:
        """Pour up to n water into a Watering Can; returns how much fit."""
        n = min(n, can.max_amount - can.amount)
        can.amount += n
        self._set_level(can)
        return n

    @staticmethod
    def _set_level(thing: Thing) -> None:
        third = thing.amount * 3
        thing.state = "full" if third > thing.max_amount * 2 else ("half" if third > thing.max_amount else "low")

    def deposit(self, team: Team, kind: str, amount: int) -> int:
        """Add a delivery to the team's stock, boosted 10% (compounding) per grown Root Cellar."""
        cellars = sum(1 for b in self.buildings if b.team == team.id and b.kind == "root_cellar" and b.state == "grown")
        for _ in range(cellars):
            amount = amount * data.ROOT_CELLAR_BONUS // 100
        team.stock[kind] += amount
        self.tally[team.id]["delivered"][kind] += amount
        return amount

    def can_pay(self, team: Team, cost: dict) -> bool:
        return all(team.stock[r] >= n for r, n in cost.items())

    def spend(self, team: Team, cost: dict) -> bool:
        """Pay `cost` ({resource: amount}) from the team's stock, or pay nothing and return False."""
        if not self.can_pay(team, cost):
            return False
        for r, n in cost.items():
            team.stock[r] -= n
            self.tally[team.id]["spent"][r] += n
        return True

    def log(self, what: str, team: int, detail: str = "") -> None:
        self.events.append((self.tick, what, team, detail))

    # ------------------------------------------------------------ building
    def find_site(self, team: Team, kind: str, anchor: tuple[int, int]) -> tuple[int, int] | None:
        """The first good top-left tile for a new `kind` near `anchor`, searching outward in the team's
        mirrored order (so mirrored teams build in mirrored spots)."""
        w, h = BUILDINGS[kind].base
        sx, sy = self.flips(team)
        ax, ay = self.local(team, *anchor)
        for r in range(1, data.BUILD_SITE_RANGE + 1):
            ring = [(dx, -r) for dx in range(-r, r + 1)] + [(r, dy) for dy in range(-r + 1, r + 1)]
            ring += [(dx, r) for dx in range(r - 1, -r - 1, -1)] + [(-r, dy) for dy in range(r - 1, -r, -1)]
            for dx, dy in ring:
                lx, ly = ax + dx, ay + dy
                x = lx if sx > 0 else self.width - lx - w
                y = ly if sy > 0 else self.height - ly - h
                if self._site_ok(team, kind, x, y, w, h):
                    return x, y
        return None

    def _reserved_tiles(self, skip: Building | None = None) -> set:
        """Tiles nothing may be built on: channels and the inlets buildings already have."""
        inlets = {tuple(b.inlet) for b in self.buildings if b.inlet is not None and b is not skip}
        return set(self.channels) | inlets

    def _site_ok(self, team: Team, kind: str, x: int, y: int, w: int, h: int) -> bool:
        reserved = self._reserved_tiles()
        for tx, ty in [(x + i, y + j) for i in range(w) for j in range(h)]:
            if (not self.walkable(tx, ty) or self.tiles[ty][tx] not in (mapgen.GRASS, mapgen.FIELD)
                    or (tx, ty) in reserved or self.occupant((tx, ty)) is not None):
                return False
        probe = Building(0, team.id, kind, x, y, w, h)
        return all(self.walkable(*t) for t in self.ring(probe))  # a walkway all round (and room for an inlet)

    def fertility(self, x: int, y: int, w: int, h: int) -> int:
        """How much faster (percent) a building with this footprint would grow and sprout: the full
        FERTILE_BONUS on all-field ground, scaled down by the share of its tiles that are field."""
        fields = sum(1 for i in range(w) for j in range(h) if self.tiles[y + j][x + i] == mapgen.FIELD)
        return data.FERTILE_BONUS * fields // (w * h)

    def place_building(self, team: Team, kind: str, x: int, y: int) -> Building:
        w, h = BUILDINGS[kind].base
        b = Building(self._new_id(), team.id, kind, x, y, w, h, state="planted",
                     work=data.BUILD_WORK[kind] * data.PACE, fertile=self.fertility(x, y, w, h),
                     hp=data.BUILDING_HP[kind])
        self.buildings.append(b)
        self.blocked |= {(x + i, y + j) for i in range(w) for j in range(h)}
        return b

    def tend(self, b: Building) -> None:
        """One Spud-tick of tending (faster on fertile ground): Planted -> Sprout at half way -> Grown."""
        was = b.state
        b.progress = min(b.work, b.progress + data.PACE * (100 + b.fertile) // 100)
        b.state = "grown" if b.progress >= b.work else ("sprout" if b.progress * 2 >= b.work else "planted")
        if b.state == "grown" and was != "grown" and 0 <= b.team < len(self.tally):
            self.tally[b.team]["built"][b.kind] += 1
            self.log("built", b.team, b.kind)

    # ------------------------------------------------------------ irrigation
    def inlet_tile(self, b: Building) -> tuple[int, int] | None:
        """Where b's channel ends: chosen when its channel is planned (None before that)."""
        return tuple(b.inlet) if b.inlet is not None else None

    @staticmethod
    def inlet_candidates(b) -> list[tuple[int, int]]:
        """Every tile beside an edge of b's base (not its corners): where an inlet can go. A 3x2 Greenhouse
        has 8 (3 in front, 3 behind, 2 on each side); a 2x1 bed has 6."""
        if b.kind not in data.SPROUTS:
            return []
        front = [(b.x + i, b.y + b.h) for i in range(b.w)]
        back = [(b.x + i, b.y - 1) for i in range(b.w)]
        left = [(b.x - 1, b.y + j) for j in range(b.h)]
        right = [(b.x + b.w, b.y + j) for j in range(b.h)]
        return front + back + left + right

    @staticmethod
    def inlet_side(b, tile) -> str:
        """Which edge of b's base an inlet tile is on: 'front', 'back', 'left' or 'right'."""
        x, y = tile
        if y == b.y + b.h:
            return "front"
        if y == b.y - 1:
            return "back"
        return "left" if x == b.x - 1 else "right"

    def outlet_tile(self, can: Thing) -> tuple[int, int]:
        """Where a Watering Can pours: in front of its spout, on the side facing the middle of the map."""
        sx, sy = self.flips_at(can)
        return (can.x + can.w - 1 if sx > 0 else can.x), (can.y + can.h if sy > 0 else can.y - 1)

    def plan_channel(self, team: Team, b: Building) -> bool:
        """Plan an unbroken channel (dug later by Spuds) from the nearest Watering Can to whichever free edge
        tile of b it reaches first; that tile becomes b's inlet."""
        reserved = {tuple(o.inlet) for o in self.buildings if o.inlet is not None and o is not b}
        goals = {t for t in self.inlet_candidates(b) if self.walkable(*t) and t not in reserved}
        if not goals:
            return False
        cans = [t for t in self.things if t.kind == "watering_can" and self.walkable(*self.outlet_tile(t))]
        cans.sort(key=lambda c: (_box_distance(self.outlet_tile(c), b), self.local_corner(team, c)))
        ok = lambda x, y: self.walkable(x, y) and (x, y) not in reserved  # noqa: E731
        for can in cans:
            route = self._channel_route(team, self.outlet_tile(can), goals, ok)
            if route is not None:
                for tile in route:
                    if tile not in self.channels:
                        self.channels[tile] = Channel(tile[0], tile[1], team.id, self._channel_order)
                        self._channel_order += 1
                b.can, b.inlet = can.id, list(route[-1])
                return True
        return False

    def _channel_route(self, team: Team, start: tuple, goals: set, ok) -> list | None:
        """The shortest straight-step route from `start` to the first of `goals` it reaches, exploring in the
        team's mirrored order (so mirrored armies dig mirrored channels)."""
        if start in goals:
            return [start]
        parent, queue = {start: None}, deque([start])
        steps = self.steps_for(team, ORTHOGONAL)
        while queue:
            x, y = queue.popleft()
            for dx, dy in steps:
                nxt = (x + dx, y + dy)
                if nxt in parent or not ok(*nxt):
                    continue
                parent[nxt] = (x, y)
                if nxt in goals:
                    route = [nxt]
                    while parent[route[-1]] is not None:
                        route.append(parent[route[-1]])
                    return route[::-1]
                queue.append(nxt)
        return None

    def dig(self, channel: Channel) -> None:
        channel.progress += 1
        if channel.progress >= data.CHANNEL_WORK:
            channel.dug = True

    def _reach(self, start: tuple[int, int], team: Team | None = None) -> dict:
        """Dug channel tiles connected to `start`, with their distance along the channel."""
        if start not in self.channels or not self.channels[start].dug:
            return {}
        sx, sy = self.flips(team) if team is not None else (1, 1)
        dist, queue = {start: 0}, deque([start])
        while queue:
            x, y = queue.popleft()
            for nxt in ((x + sx, y), (x - sx, y), (x, y + sy), (x, y - sy)):
                ch = self.channels.get(nxt)
                if ch is not None and ch.dug and nxt not in dist:
                    dist[nxt] = dist[(x, y)] + 1
                    queue.append(nxt)
        return dist

    def connected_can(self, b: Building) -> Thing | None:
        """The Watering Can whose water reaches b's inlet through dug channels (nearest along the channel)."""
        inlet = self.inlet_tile(b)
        if inlet is None:
            return None
        team = self.teams[b.team]
        reach = self._reach(inlet, team)
        cans = [(reach[self.outlet_tile(c)], self.local_corner(team, c), c.id, c) for c in self.things
                if c.kind == "watering_can" and self.outlet_tile(c) in reach]
        return min(cans)[3] if cans else None

    def wet_channels(self) -> set:
        """Dug channel tiles connected to a Watering Can that still holds water (for drawing)."""
        wet = set()
        for c in self.things:
            if c.kind == "watering_can" and c.amount > 0:
                wet |= set(self._reach(self.outlet_tile(c)))
        return wet

    # ------------------------------------------------------------ sprouting
    def start_sprout(self, team: Team, b: Building, kind: str) -> bool:
        cost = data.UNIT_COST[kind]
        if (b.state != "grown" or b.sprout_kind or data.SPROUTS.get(b.kind) != kind
                or team.stock["compost"] < cost["compost"] or self.connected_can(b) is None):
            return False
        self.spend(team, {"compost": cost["compost"]})
        b.sprout_kind, b.sprout_left, b.water_owed, b.state = kind, data.SPROUT_TICKS[kind] * data.PACE, cost["water"], "sprouting"
        return True

    def _grow_sprouts(self) -> None:
        for b in self.buildings:
            if not b.sprout_kind:
                continue
            pace = data.PACE * (100 + b.fertile) // 100
            ticks_left = -(-b.sprout_left // pace)
            draw = -(-b.water_owed // ticks_left)  # spread the water evenly over the sprouting time
            can = self.connected_can(b)
            if draw and (can is None or can.amount < draw):
                continue  # no water: sprouting pauses
            if draw:
                can.amount -= draw
                self._set_level(can)
                b.water_owed -= draw
            b.sprout_left = max(0, b.sprout_left - pace)
            if b.sprout_left == 0:
                team = self.teams[b.team]
                tile = self.nearest_walkable(*self.inlet_tile(b), team, need_free=True)
                self._spawn(team, b.sprout_kind, *tile)
                self.tally[team.id]["sprouted"][b.sprout_kind] += 1
                self.sprouts.append((self.tick, team.id, b.sprout_kind))
                self.tally[team.id]["spent"]["water"] += data.UNIT_COST[b.sprout_kind]["water"]
                b.sprout_kind, b.state = "", "grown"

    def _update_water_stock(self) -> None:
        """A team's Water is what its connected Watering Cans hold."""
        for team in self.teams:
            cans = {}
            for b in self.buildings:
                if b.team == team.id:
                    can = self.connected_can(b)
                    if can is not None:
                        cans[can.id] = can.amount
            team.stock["water"] = sum(cans.values())

    # ------------------------------------------------------------ combat
    def unit(self, uid) -> Unit | None:
        for u in self.units:
            if u.id == uid:
                return u
        return None

    def target(self, eid) -> Unit | Building | None:
        """A unit or building by id (what can be attacked)."""
        u = self.unit(eid)
        if u is not None:
            return u
        o = self.entity(eid)
        return o if isinstance(o, Building) else None

    def footprint(self, o) -> tuple[int, int, int, int]:
        """(x, y, w, h) in tiles, for a unit or a map object."""
        if isinstance(o, Unit):
            return (*self.tile_of(o), 1, 1)
        return o.x, o.y, o.w, o.h

    def tiles_between(self, unit: Unit, o) -> int:
        """Tiles from the unit to the nearest tile of o (diagonal steps count as one)."""
        x, y = self.tile_of(unit)
        ox, oy, w, h = self.footprint(o)
        return max(abs(x - min(max(x, ox), ox + w - 1)), abs(y - min(max(y, oy), oy + h - 1)))

    def is_enemy(self, team_id: int, o) -> bool:
        return getattr(o, "team", team_id) != team_id and self.teams[o.team].alive

    @staticmethod
    def damage(attacker: str, base: int, target) -> int:
        """Counters: double against the unit you beat, half against the unit that beats you."""
        if isinstance(target, Unit):
            if data.BEATS.get(attacker) == target.kind:
                return base * data.COUNTER_PERCENT // 100
            if data.BEATS.get(target.kind) == attacker:
                return base * data.COUNTERED_PERCENT // 100
        return base

    def strike(self, unit: Unit, target) -> bool:
        """Hit `target` if it's an enemy in reach and the unit is ready. The hit lands at the end of the tick."""
        stats = data.ATTACK.get(unit.kind)
        if (stats is None or target is None or not self.is_enemy(unit.team, target)
                or self.tiles_between(unit, target) > stats["range"] or self.tick < unit.next_attack):
            return False
        unit.next_attack = self.tick + stats["cooldown"]
        self._hits.append((target, self.damage(unit.kind, stats["damage"], target), unit.team))
        unit.battle_until = self.tick + data.BATTLE_LINGER
        if isinstance(target, Unit):
            unit.shot = [target.x, target.y, self.tick]
        else:
            unit.shot = [(target.x * 2 + target.w) * T // 2, (target.y * 2 + target.h) * T // 2, self.tick]
        return True

    def _scarecrows(self) -> None:
        """Grown Scarecrows: the crow strikes the nearest enemy unit in reach (ties broken in the team's view)."""
        stats = data.SCARECROW
        for b in self.buildings:
            if b.kind != "scarecrow" or b.progress < b.work or self.tick < b.next_attack:
                continue
            team = self.teams[b.team]
            foes = [(self.tiles_between(u, b), self.local(team, *self.tile_of(u)), u.id, u) for u in self.units
                    if self.is_enemy(b.team, u) and self.tiles_between(u, b) <= stats["range"]]
            if foes:
                foe = min(foes, key=lambda f: f[:2])[3]
                b.next_attack = self.tick + stats["cooldown"]
                self._hits.append((foe, stats["damage"], b.team))

    def _land_hits(self) -> None:
        """Every hit made this tick lands together; whatever drops to 0 falls at once."""
        hitters: dict[int, set] = {}   # target id -> armies that hit it this tick (for the tally only)
        for target, amount, *by in self._hits:
            target.hp -= amount
            if isinstance(target, Unit):
                target.battle_until = self.tick + data.BATTLE_LINGER
            if by and 0 <= target.team < len(self.tally):
                self.tally[by[0]]["damage_dealt"] += amount
                self.tally[target.team]["damage_taken"] += amount
                hitters.setdefault(target.id, set()).add(by[0])
        self._hits.clear()
        fallen = [u for u in self.units if u.hp <= 0]
        wrecked = [b for b in self.buildings if b.hp <= 0]
        for u in fallen:
            by = tuple(sorted(hitters.get(u.id, ())))
            for t in by:
                self.tally[t]["felled"][u.kind] += 1
            self.deaths.append((self.tick, u.team, u.kind, *self.tile_of(u), by))
            self._fall(u)
        for b in wrecked:
            for t in sorted(hitters.get(b.id, ())):
                self.tally[t]["wrecked"][b.kind] += 1
            self.tally[b.team]["ruined"][b.kind] += 1
            self.log("ruined", b.team, b.kind)
            self._wreck(b)
        for b in wrecked:
            if b.kind == "greenhouse" and self.teams[b.team].alive:
                self._eliminate(self.teams[b.team])
        if any(b.kind == "greenhouse" for b in wrecked) and self.winner is None:
            alive = [t.id for t in self.teams if t.alive]
            if len(alive) <= 1:
                self.winner = alive[0] if alive else -1

    def _fall(self, u: Unit) -> None:
        """A unit falls and leaves a Compost pile on its tile."""
        self.units.remove(u)
        self.tally[u.team]["lost"][u.kind] += 1
        x, y = self.tile_of(u)
        amount = data.YIELDS[f"remains_{u.kind}"][1]
        self.things.append(Thing(self._new_id(), f"remains_{u.kind}", x, y, amount=amount, max_amount=amount))
        self.blocked.add((x, y))

    def _wreck(self, b: Building) -> None:
        if b in self.buildings:
            self.buildings.remove(b)
            self.blocked -= {(b.x + i, b.y + j) for i in range(b.w) for j in range(b.h)}

    def _eliminate(self, team: Team) -> None:
        """A team whose Greenhouse is gone is out: its units fall and its buildings go with it."""
        team.alive = False
        self.log("out", team.id)
        for u in [u for u in self.units if u.team == team.id]:
            self._fall(u)
        for b in [b for b in self.buildings if b.team == team.id]:
            self._wreck(b)

    def _occupancy_index(self) -> dict:
        """tile -> units standing on or stepping into it, in the same order `occupant` scans them."""
        index: dict[tuple, list] = {}
        for u in self.units:
            index.setdefault(self.tile_of(u), []).append(u)
            if u.reserved is not None:
                index.setdefault(tuple(u.reserved), []).append(u)
        return index

    def _battle_modes(self) -> None:
        """Fighters with an enemy in sight are in battle mode (hitting or being hit also counts)."""
        spots = [(u.team, u.x // T, u.y // T) for u in self.units if self.teams[u.team].alive]
        sight = data.SIGHT
        for u in self.units:
            if u.kind not in data.ATTACK:
                continue
            x, y = u.x // T, u.y // T
            for team, ox, oy in spots:
                if team != u.team and abs(ox - x) <= sight and abs(oy - y) <= sight:
                    u.battle_until = self.tick + data.BATTLE_LINGER
                    break

    def in_battle(self, u: Unit) -> bool:
        return self.tick < u.battle_until

    # ------------------------------------------------------------ update
    def step(self) -> None:
        heaps_grow = self.tick % data.COMPOST_REGROW_TICKS == 0
        for thing in self.things:
            if thing.regrow_at >= 0 and self.tick >= thing.regrow_at:
                thing.amount, thing.state, thing.regrow_at = thing.max_amount, "full", -1
            elif heaps_grow and thing.kind == "compost_heap" and thing.amount < thing.max_amount:
                thing.amount += 1  # Compost Heaps slowly refill, so an army can always rebuild
                self._set_level(thing)
        self._occupancy = self._occupancy_index()  # valid while trees run: they never move a unit
        try:
            for team in self.teams:
                if team.alive:
                    bt.run(self.trees[team.tree], bt.Context(self, team, team, "team"))
            for unit in list(self.units):
                unit.prev_x, unit.prev_y = unit.x, unit.y
                unit.move_requested = False
                bt.run(self.trees[unit.tree], bt.Context(self, unit, self.team_of(unit), "unit"))
                if not unit.move_requested:
                    unit.path.clear()
        finally:
            self._occupancy = None
        self._scarecrows()
        self._land_hits()
        self._grow_sprouts()
        granted = self._grant_steps()
        for unit in self.units:
            self._move(unit, granted)
        self._battle_modes()
        self._update_water_stock()
        self.tick += 1

    def _grant_steps(self) -> set:
        """Which units may step into a new tile this tick. Everyone sees who stood (or was stepping) where
        at the start of the move, so no army moves first. Of several units wanting the same free tile, the
        one nearest it gets it (a teammate tie goes to the lower id); enemies exactly as near both wait.
        Distances look the same from every mirrored side, so mirrored armies get mirrored outcomes."""
        taken = {self.tile_of(u) for u in self.units} | {tuple(u.reserved) for u in self.units if u.reserved}
        claims: dict[tuple, list] = {}
        for u in self.units:
            if u.path:
                nxt = tuple(u.path[0])
                if nxt != self.tile_of(u) and u.reserved != list(nxt) and self.walkable(*nxt):
                    claims.setdefault(nxt, []).append(u)
        granted = set()
        for tile, units in claims.items():
            if tile in taken:
                continue
            cx, cy = self.center(*tile)
            ranked = sorted(((u.x - cx) ** 2 + (u.y - cy) ** 2, u.id, u) for u in units)
            best = ranked[0]
            if any(d == best[0] and u.team != best[2].team for d, _, u in ranked[1:]):
                continue  # enemies exactly as near: neither goes
            granted.add(best[2].id)
        return granted

    def _move(self, unit: Unit, granted: set) -> None:
        if not unit.path:
            unit.reserved = None
            return
        nxt = tuple(unit.path[0])
        if nxt != self.tile_of(unit) and not self.walkable(*nxt):  # something was planted in the way: re-plan
            unit.path.clear()
            unit.reserved = None
            return
        if nxt != self.tile_of(unit) and unit.reserved != list(nxt):
            if unit.id not in granted:  # someone's there (or got there first): wait, and re-plan if it lasts
                unit.wait_ticks += 1
                unit.stuck = unit.wait_ticks >= data.STUCK_TICKS
                return
            unit.reserved = list(nxt)
        cx, cy = self.center(*nxt)
        dx, dy = cx - unit.x, cy - unit.y
        dist = isqrt(dx * dx + dy * dy)
        speed = data.UNIT_SPEED[unit.kind]
        if dist <= speed:
            unit.x, unit.y = cx, cy
            unit.path.pop(0)
            unit.reserved, unit.wait_ticks, unit.stuck = None, 0, False
        else:  # round toward zero, so a step is the same size in every direction (mirror fairness)
            unit.x += (1 if dx >= 0 else -1) * (abs(dx) * speed // dist)
            unit.y += (1 if dy >= 0 else -1) * (abs(dy) * speed // dist)
            # Never rest exactly on a tile edge: rounding a position down to a tile isn't mirror-symmetric there
            # (a unit can stop anywhere, e.g. when an enemy comes into reach), so step one unit onward.
            if dx and unit.x % T == 0:
                unit.x += 1 if dx > 0 else -1
            if dy and unit.y % T == 0:
                unit.y += 1 if dy > 0 else -1

    # ------------------------------------------------------------ setup helpers
    def _new_id(self) -> int:
        self._next_id += 1
        return self._next_id - 1

    def _spawn(self, team: Team, kind: str, tx: int, ty: int) -> Unit:
        x, y = self.center(tx, ty)
        unit = Unit(self._new_id(), team.id, kind, x, y, x, y, self.army_trees[team.id][kind], bb={"home": [tx, ty]},
                    hp=data.UNIT_HP[kind])
        self.units.append(unit)
        return unit

    # ------------------------------------------------------------ saving and comparing
    def snapshot(self) -> dict:
        """Everything that defines the game state, as JSON-ready data (traces are display-only)."""
        def plain(obj, drop=()):
            return {k: v for k, v in asdict(obj).items() if k not in drop}
        return {
            "seed": self.seed, "tick": self.tick, "rng": self.rng.state, "winner": self.winner,
            "tiles": ["".join(row) for row in self.tiles],
            "teams": [plain(t, ("trace",)) for t in self.teams],
            "buildings": [plain(b) for b in self.buildings],
            "things": [plain(t) for t in self.things],
            "channels": [plain(c) for c in sorted(self.channels.values(), key=lambda c: c.order)],
            "units": [plain(u, ("trace", "move_requested", "worked")) for u in self.units],
        }

    def state_hash(self) -> str:
        text = json.dumps(self.snapshot(), sort_keys=True, separators=(",", ":"))
        return hashlib.sha256(text.encode("utf-8")).hexdigest()
