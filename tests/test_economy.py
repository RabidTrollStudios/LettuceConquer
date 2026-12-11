import pytest

from lettuce_conquer.sim import data
from lettuce_conquer.sim.world import Building, World


def first(world, kind):
    return next(t for t in world.things if t.kind == kind)


M2_TREES = {"spud": "unit_gather", "planner": "planner_rally"}  # gathering only: no building or sprouting


def test_spuds_gather_all_three_resources():
    world = World(seed=7, teams=2, trees=M2_TREES)
    for _ in range(1500):
        world.step()
    for team in world.teams:
        assert team.stock["compost"] > 0 and team.stock["lumber"] > 0 and team.stock["stone"] > 0
        assert team.stock["water"] == 0  # water is what connected Watering Cans hold; nothing is connected yet


@pytest.mark.parametrize("seed", [1, 3, 4, 7, 11, 42])
def test_mirrored_two_army_game_stays_an_exact_mirror(seed):
    world = World(seed=seed, teams=2)
    size = world.width * data.TILE
    for _ in range(1500):
        world.step()
        blue = [u for u in world.units if u.team == 0]
        red = [u for u in world.units if u.team == 1]
        assert [u.kind for u in blue] == [u.kind for u in red], world.tick
        for b, r in zip(blue, red):  # every unit (sprouted ones too) stands where its mirrored twin does
            assert (size - b.x, size - b.y, b.carry) == (r.x, r.y, r.carry), (world.tick, b.kind)
        assert world.teams[0].stock == world.teams[1].stock, world.tick
    mirror = lambda x, y, w=1, h=1: (world.width - x - w, world.height - y - h)  # noqa: E731
    blue_b = sorted((b.kind, b.x, b.y, b.state, b.progress) for b in world.buildings if b.team == 0)
    red_b = sorted((b.kind, *mirror(b.x, b.y, b.w, b.h), b.state, b.progress) for b in world.buildings if b.team == 1)
    assert blue_b == red_b
    blue_c = sorted(((c.x, c.y), c.dug) for c in world.channels.values() if c.team == 0)
    red_c = sorted((mirror(c.x, c.y), c.dug) for c in world.channels.values() if c.team == 1)
    assert blue_c == red_c


def test_units_never_share_a_tile():
    world = World(seed=5, teams=4)
    for _ in range(800):
        world.step()
        tiles = [world.tile_of(u) for u in world.units]
        assert len(tiles) == len(set(tiles)), world.tick


def test_trees_turn_to_stumps_and_regrow():
    world = World(seed=2, demo_army=False)  # one Spud, on compost: nobody chops the tree again
    tree = first(world, "apple_tree")
    assert world.take(tree, 10) == 10 and tree.state == "half"
    assert world.take(tree, 999) == data.YIELDS["apple_tree"][1] - 10
    assert tree.state == "stump" and tree.amount == 0
    for _ in range(data.TREE_REGROW_TICKS):
        world.step()
    assert tree.state == "stump"  # regrows at the start of the next tick
    world.step()
    assert tree.state == "full" and tree.amount == tree.max_amount


def test_compost_heaps_shrink_through_their_frames_then_grow_back():
    world = World(seed=2, trees={"planner": "planner_rally", "spud": "unit_wander"})
    heap = first(world, "compost_heap")
    full = heap.max_amount
    world.take(heap, full // 3)
    assert heap.state == "full"  # still above two-thirds
    world.take(heap, 1)
    assert heap.state == "half"
    world.take(heap, full // 3)
    assert heap.state == "low"
    tile = (heap.x, heap.y)
    world.take(heap, full)
    assert heap in world.things and heap.amount == 0 and not world.walkable(*tile)  # emptied, not gone
    for _ in range(data.COMPOST_REGROW_TICKS * 10):
        world.step()
    assert heap.amount == 10  # one Compost every COMPOST_REGROW_TICKS


def test_every_quarter_has_three_compost_heaps_and_cans_start_a_quarter_full():
    world = World(seed=4, teams=4)
    heaps = [t for t in world.things if t.kind == "compost_heap"]
    assert len(heaps) == 12 and all((h.w, h.h) == (2, 1) for h in heaps)
    cans = [t for t in world.things if t.kind == "watering_can"]
    assert all(c.amount == data.CAN_START == data.CAN_CAPACITY // 4 and c.max_amount == data.CAN_CAPACITY
               for c in cans)


def test_rocks_are_used_up_for_good():
    world = World(seed=2)
    rocks = first(world, "rocks_a")
    world.take(rocks, rocks.max_amount)
    for _ in range(data.TREE_REGROW_TICKS + 10):
        world.step()
    assert rocks not in world.things


def test_root_cellars_compound_the_delivery_bonus():
    world = World(seed=2)
    team = world.teams[0]
    assert world.deposit(team, "lumber", 100) == 100
    world.buildings.append(Building(900, team.id, "root_cellar", 0, 0, 2, 2))
    assert world.deposit(team, "lumber", 100) == 110
    world.buildings.append(Building(901, team.id, "root_cellar", 0, 0, 2, 2, state="sprout"))  # not grown: no bonus
    assert world.deposit(team, "lumber", 100) == 110
    world.buildings.append(Building(902, team.id, "root_cellar", 0, 0, 2, 2))
    assert world.deposit(team, "lumber", 100) == 121
    assert world.deposit(world.teams[1], "lumber", 100) == 100  # only your own cellars count


def test_planner_gives_each_spud_a_job():
    world = World(seed=4, teams=2)
    world.step()
    jobs = sorted(u.bb["job"] for u in world.units if u.kind == "spud" and u.team == 0)
    assert jobs == ["compost", "lumber", "water"]  # the default order puts water before stone


def test_spud_jobs_interleave_in_the_given_order():
    from lettuce_conquer.sim import bt
    world = World(seed=4, teams=2, trees={"planner": "planner_rally"})
    team = world.teams[0]
    for _ in range(3):
        world._spawn(team, "spud", 1, 1)
    ctx = bt.Context(world, team, team, "team", path="t")
    args = dict(compost=2, lumber=2, stone=1, water=1, order="water,compost,lumber,stone")
    assert bt.NODES["assign_spud_jobs"].fn(ctx, **args) == bt.SUCCESS
    jobs = [u.bb["job"] for u in world.units if u.team == 0 and u.kind == "spud"]
    assert jobs == ["water", "compost", "lumber", "stone", "compost", "lumber"]
    bad = dict(args, order="water,water")
    assert bt.NODES["assign_spud_jobs"].fn(ctx, **bad) == bt.FAILURE
