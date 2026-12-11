"""The building catalog. Data only for now: no costs, build times or behaviour yet."""
from __future__ import annotations

from dataclasses import dataclass

# Building and unit art share one scale: a grid tile is 120 art pixels, so a Spud is about one tile wide.
TILE = 120

# Every building SVG drawn at the same size shares one frame (viewBox x, y, width, height); the
# building's ground point is (0, 0), so in frame pixels it sits at (-x, -y). The ground point is the
# middle of the front edge of the building's base (the tiles it stands on), and the drawing rises
# above and behind that base.
FRAMES = {1: (-130, -250, 260, 280), 2: (-170, -270, 340, 300), 3: (-250, -380, 500, 410)}

GROWTH_STATES = ("planted", "sprout", "grown", "wilted")
RESOURCE_LEVELS = ("full", "half", "low")

# The irrigation inlet is drawn separately from the building, on whichever edge the inlet is:
# a sluice gate once the building has grown (seen from the front, or from the side on a side edge),
# a water-drop sign before that. Anchor (0, 0) is the middle of the inlet tile's edge where it meets
# the building (for a side gate, the front end of that edge).
INLET_ART = ("inlet_gate", "inlet_gate_side", "inlet_sign")
INLET_FRAME = (-60, -90, 120, 110)
INLET_FRAMES = {"inlet_gate": INLET_FRAME, "inlet_sign": INLET_FRAME, "inlet_gate_side": (-50, -170, 80, 180)}


@dataclass(frozen=True)
class BuildingType:
    key: str            # art file prefix: assets/buildings/<key>_<state>.svg
    name: str
    frame: int          # art size: which frame its drawings use (see FRAMES)
    owned: bool         # team-owned (team colours, flag) or a neutral resource
    sprouts: str | None = None  # unit key this building sprouts, if any
    base: tuple = (1, 1)  # (width, height) in tiles: the ground it stands on and blocks

    @property
    def states(self) -> tuple[str, ...]:
        if not self.owned:
            return RESOURCE_LEVELS
        return GROWTH_STATES + (("sprouting",) if self.sprouts else ())

    @property
    def needs_water(self) -> bool:
        """Buildings that sprout units need an irrigation inlet (on any edge of their base)."""
        return self.sprouts is not None


CATALOG: tuple[BuildingType, ...] = (
    BuildingType("greenhouse", "Greenhouse", 3, True, "spud", (3, 2)),
    BuildingType("root_cellar", "Root Cellar", 2, True, base=(2, 1)),
    BuildingType("cabbage_patch", "Cabbage Patch", 2, True, "cabbage", (2, 1)),
    BuildingType("pea_trellis", "Pea Trellis", 2, True, "pea", (2, 1)),
    BuildingType("carrot_bed", "Carrot Bed", 2, True, "carrot", (2, 1)),
    BuildingType("scarecrow", "Scarecrow Watchtower", 1, True, base=(1, 1)),
    BuildingType("compost_heap", "Compost Heap", 2, False, base=(2, 1)),
    BuildingType("watering_can", "Watering Can", 2, False, base=(2, 1)),
)

BUILDINGS: dict[str, BuildingType] = {b.key: b for b in CATALOG}
