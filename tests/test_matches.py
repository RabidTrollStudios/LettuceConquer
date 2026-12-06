"""Strategies per army, the match runner, match files and replays, tournaments, series and reports."""
import json

import pygame
import pytest

from lettuce_conquer.sim import armies, data, scoring, stats
from lettuce_conquer.sim import match as sim_match
from lettuce_conquer.sim import series as sim_series
from lettuce_conquer.sim import tournament as sim_tournament
from lettuce_conquer.sim.world import World

SHORT = 900   # ticks: long enough for economies to differ, short enough for a fast test


# ---------------------------------------------------------------- strategies
def test_builtin_strategies_load_and_differ():
    names = armies.builtin_names()
    assert {"default", "blitz", "boom", "turtle"} <= set(names)
    prints = {armies.load(n).fingerprint() for n in names}
    assert len(prints) == len(names)  # each runs different trees


def test_an_inline_copy_of_a_strategy_runs_the_same_trees():
    blitz = armies.load("blitz")
    copy = armies.load(blitz.embedded())
    assert copy.fingerprint() == blitz.fingerprint()
    assert {k: key for k, (key, _) in copy.resolved().items()} == {k: key for k, (key, _) in blitz.resolved().items()}


@pytest.mark.parametrize("raw,message", [
    ([], "must be a JSON object"),
    ({"trees": {"tank": "unit_worker"}}, "unknown kinds"),
    ({"trees": {"planner": "unit_worker"}}, "needs to be a team tree"),
    ({"trees": {"spud": "planner_blitz"}}, "needs to be a unit tree"),
    ({"trees": {"spud": {"root": {"type": "selector", "children": []}}}}, "inline tree is invalid"),
    ({"trees": {"spud": "no_such_tree"}}, "no built-in tree named 'no_such_tree'"),
])
def test_bad_strategies_are_refused_with_a_reason(raw, message):
    with pytest.raises(ValueError, match=message):
        armies.from_dict(raw)


def test_strategy_files_that_are_not_json_are_refused(tmp_path):
    bad = tmp_path / "bad.json"
    bad.write_text("{not json", encoding="utf-8")
    with pytest.raises(ValueError, match="not valid JSON"):
        armies.load(str(bad))
    with pytest.raises(ValueError, match="no strategy"):
        armies.load(str(tmp_path / "missing.json"))


def test_warnings_flag_actions_a_kind_cannot_do():
    odd = armies.load({"name": "Odd", "trees": {"cabbage": "unit_worker", "spud": "unit_fighter"}})
    text = " ".join(armies.warnings(odd))
    assert "cabbage tree uses 'tend'" in text and "spud tree uses 'attack'" in text
    assert armies.warnings(armies.load("default")) == []


def test_each_army_runs_its_own_trees():
    world = World(seed=2, teams=2, armies=["blitz", "turtle"])
    blitz, turtle = armies.load("blitz").resolved(), armies.load("turtle").resolved()
    assert world.teams[0].tree == blitz["planner"][0] and world.teams[1].tree == turtle["planner"][0]
    assert world.strategies == ["Blitz", "Turtle"]
    for _ in range(SHORT):
        world.step()
    assert world.state_hash() != World(seed=2, teams=2, armies=["blitz", "blitz"]).state_hash()


def test_different_strategies_on_one_seed_replay_identically():
    a = World(seed=3, teams=2, armies=["boom", "blitz"])
    b = World(seed=3, teams=2, armies=["boom", "blitz"])
    for _ in range(SHORT):
        a.step()
        b.step()
    assert a.state_hash() == b.state_hash()


def test_same_strategy_armies_stay_mirrors():
    world = World(seed=4, teams=2, armies=["turtle", "turtle"])
    size = world.width * data.TILE
    for _ in range(SHORT):
        world.step()
    blue = [u for u in world.units if u.team == 0]
    red = [u for u in world.units if u.team == 1]
    assert [(size - u.x, size - u.y) for u in blue] == [(u.x, u.y) for u in red]


# ---------------------------------------------------------------- tally and scores
def test_the_tally_counts_what_armies_do_but_never_changes_the_hash():
    world = World(seed=1, teams=2)
    for _ in range(1500):
        world.step()
    tally = world.tally[0]
    assert sum(tally["delivered"].values()) > 0 and sum(tally["spent"].values()) > 0
    assert tally["built"]["cabbage_patch"] + tally["built"]["carrot_bed"] >= 1
    before = world.state_hash()
    world.tally[0]["delivered"]["lumber"] += 999
    world.events.append((0, "x", 0, ""))
    assert world.state_hash() == before


def test_score_counts_units_buildings_and_stock_and_out_armies_score_nothing():
    world = World(seed=1, teams=2)
    team = world.teams[0]
    s = scoring.score(world, team)
    units = sum(scoring.unit_value(u.kind) for u in world.units if u.team == 0)
    assert s.units == units and s.buildings == sum(data.BUILD_COST["greenhouse"].values()) and s.stock == 0
    team.stock["lumber"] = 50
    assert scoring.score(world, team).total == s.total + 50
    team.alive = False
    assert scoring.score(world, team).total == 0


def test_a_half_grown_building_scores_half():
    world = World(seed=1, teams=2)
    b = world.place_building(world.teams[0], "cabbage_patch", 0, 0)
    b.progress = b.work // 2
    assert scoring.building_value(b) == sum(data.BUILD_COST["cabbage_patch"].values()) // 2


def test_leader_is_the_top_score_or_a_draw():
    world = World(seed=1, teams=2)
    assert scoring.leader(world) == -1   # mirrored start: equal scores
    world.teams[1].stock["stone"] = 10
    assert scoring.leader(world) == 1


# ---------------------------------------------------------------- matches
def test_matches_always_end_and_say_why():
    spec = sim_match.MatchSpec(seed=1, teams=2, armies=["blitz", "boom"], tick_limit=SHORT)
    result, world, _ = sim_match.play(spec)
    assert result.ticks == SHORT and result.reason in ("score", "tie")
    assert result.scores == [scoring.score(world, t).total for t in world.teams]
    mirror, _, _ = sim_match.play(sim_match.MatchSpec(1, 2, ["blitz", "blitz"], SHORT))
    assert (mirror.winner, mirror.reason) == (-1, "tie")   # a mirror match can only tie at the limit


def test_a_knockout_ends_a_match_early():
    spec = sim_match.MatchSpec(seed=1, teams=2, tick_limit=SHORT)
    world = sim_match.build_world(spec)
    world.buildings[1].hp = 0   # red's Greenhouse
    world._land_hits()
    assert sim_match.decided(world, spec.tick_limit)
    assert sim_match.decide(world, spec.tick_limit) == (0, "knockout")


def test_match_files_round_trip_and_verify(tmp_path):
    spec = sim_match.MatchSpec(seed=2, teams=2, armies=["turtle", "blitz"], tick_limit=SHORT)
    result, _, _ = sim_match.play(spec, record=True)
    path = sim_match.save(tmp_path / "m.json", spec, result)
    spec2, result2 = sim_match.load(path)
    assert spec2.to_dict() == spec.to_dict() and result2.to_dict() == result.to_dict()
    assert result.summary and result.summary[0]["strategy"] == "Turtle"
    ok, message = sim_match.verify(path)
    assert ok, message
    doc = json.loads(path.read_text(encoding="utf-8"))
    doc["result"]["final_hash"] = "0" * 64   # a tampered result no longer verifies
    path.write_text(json.dumps(doc), encoding="utf-8")
    assert not sim_match.verify(path)[0]


@pytest.mark.parametrize("content,message", [
    ("nope", "not valid JSON"),
    (json.dumps({"format": "something else"}), "not a Lettuce Conquer match"),
    (json.dumps({"format": "lettuce-conquer-match", "version": 99}), "version"),
    (json.dumps({"format": "lettuce-conquer-match", "version": 1, "spec": {"seed": 1, "teams": 7}}), "2 to 4"),
])
def test_bad_match_files_are_refused(tmp_path, content, message):
    path = tmp_path / "bad.json"
    path.write_text(content, encoding="utf-8")
    with pytest.raises(ValueError, match=message):
        sim_match.load(path)


def test_replay_jumps_back_and_forth_to_identical_states():
    replay = sim_match.Replay(sim_match.MatchSpec(seed=3, teams=2, tick_limit=2600), every=500)
    at_1700 = replay.seek(1700).state_hash()
    replay.seek(2500)
    assert replay.seek(1700).state_hash() == at_1700
    assert replay.seek(99999).tick == 2600 and replay.over and not replay.step()
    fresh = sim_match.build_world(replay.spec)
    for _ in range(1700):
        fresh.step()
    assert fresh.state_hash() == at_1700


def test_clone_world_is_independent():
    world = World(seed=1, teams=2)
    twin = sim_match.clone_world(world)
    twin.step()
    assert world.tick == 0 and twin.tick == 1 and twin.trees is world.trees


# ---------------------------------------------------------------- recorder and key moments
def test_recorder_samples_and_exports_rows():
    spec = sim_match.MatchSpec(seed=1, teams=2, tick_limit=SHORT)
    _, world, recorder = sim_match.play(spec, record=True)
    ticks = [s.tick for s in recorder.armies[0].samples]
    assert ticks[0] == 0 and ticks[-1] == SHORT and all(t % stats.SAMPLE_EVERY == 0 for t in ticks[:-1])
    rows = recorder.to_rows()
    assert len(rows) == 2 * len(ticks) and {"score", "units_spud", "stock_lumber", "spent_lumber"} <= set(rows[0])
    assert recorder.armies[0].income("compost")[-1][1] >= 0


def test_key_moments_and_milestones_come_from_recorded_events():
    spec = sim_match.MatchSpec(seed=1, teams=3, armies=["blitz", "turtle", "boom"], tick_limit=5000)
    _, world, recorder = sim_match.play(spec, record=True)
    moments = stats.key_moments(world, recorder)
    assert moments and [t for t, _ in moments] == sorted(t for t, _ in moments)
    assert any("First blood" in text or "fight" in text for _, text in moments)
    marks = stats.milestones(world, recorder)
    assert len(marks) == 3 and all(m["first sprout"] is not None for m in marks)
    assert world.deaths and all(d[0] <= world.tick for d in world.deaths)


# ---------------------------------------------------------------- tournaments
def test_every_strategy_takes_every_seat_equally():
    cup = sim_tournament.make(["default", "blitz", "turtle"], [1, 2], armies=3, tick_limit=SHORT)
    fixtures = cup.fixtures()
    assert len(fixtures) == 6 * 2   # one group of three, six seatings, two seeds
    for strategy in range(3):
        seats = [f.seating.index(strategy) for f in fixtures]
        assert sorted(seats) == [0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2]


def test_tournament_tables_are_reproducible_and_complete():
    a = sim_tournament.make(["blitz", "boom"], [1], tick_limit=SHORT).run()
    b = sim_tournament.make(["blitz", "boom"], [1], tick_limit=SHORT).run()
    assert a.table_hash() == b.table_hash()
    rows = a.standings()
    assert sum(r.played for r in rows) == 2 * len(a.played)
    assert sum(r.wins for r in rows) == sum(1 for p in a.played if p.result.winner >= 0)
    assert "table hash" in a.format_table() and set(a.ratings()) == {"Blitz", "Boom"}


def test_tournaments_resume_and_reload_from_their_results(tmp_path):
    full = sim_tournament.make(["blitz", "turtle"], [1], tick_limit=SHORT).run()
    path = full.write_json(tmp_path / "cup.json")
    again = sim_tournament.make(["blitz", "turtle"], [1], tick_limit=SHORT)
    assert again.resume_from(path) == 2 and again.table_hash() == full.table_hash()
    loaded = sim_tournament.load_results(path)
    assert loaded.table_hash() == full.table_hash() and loaded.format_table() == full.format_table()
    other = sim_tournament.make(["blitz", "boom"], [1], tick_limit=SHORT)
    with pytest.raises(ValueError, match="different tournament"):
        other.resume_from(path)
    csv_text = full.write_csv(tmp_path / "m.csv").read_text(encoding="utf-8")
    assert csv_text.count("\n") == 3   # header and two matches
    assert full.write_standings_csv(tmp_path / "s.csv").read_text(encoding="utf-8").startswith("rank,strategy")


@pytest.mark.parametrize("text,seeds", [("1-3", [1, 2, 3]), ("2,5-6", [2, 5, 6]), (" 4 ", [4])])
def test_seed_lists(text, seeds):
    assert sim_tournament.parse_seeds(text) == seeds


def test_bad_seed_lists_are_refused():
    for bad in ("", "5-1", "x"):
        with pytest.raises(ValueError):
            sim_tournament.parse_seeds(bad)


def test_series_bands_hold_their_averages():
    run = sim_series.make(["blitz", "turtle"], [1], tick_limit=SHORT).run()
    assert len(run.games) == 2
    for idx in range(2):
        mean, low, high = run.band(idx, "score")
        assert mean and all(lo[1] <= m[1] <= hi[1] for m, lo, hi in zip(mean, low, high))


# ---------------------------------------------------------------- reports and the command line
@pytest.fixture(scope="module")
def played():
    spec = sim_match.MatchSpec(seed=1, teams=3, armies=["blitz", "turtle", "boom"], tick_limit=3000)
    return sim_match.play(spec, record=True)


def test_every_report_page_draws(tmp_path, played):
    from lettuce_conquer.game import report
    result, world, recorder = played
    first = report.save_report(tmp_path / "r.png", world, recorder, result)
    files = sorted(p.name for p in tmp_path.glob("r_*.png"))
    assert first.exists() and files == sorted(f"r_{p.lower()}.png" for p in report.PAGES)
    image = pygame.image.load(str(tmp_path / "r_battlefield.png"))
    assert image.get_size() == report.REPORT_SIZE


def test_tournament_and_series_reports_draw(tmp_path):
    from lettuce_conquer.game import tournament_report
    cup = sim_tournament.make(["blitz", "boom"], [1], tick_limit=SHORT).run()
    assert tournament_report.save_tournament_report(tmp_path / "t.png", cup).exists()
    run = sim_series.make(["blitz", "boom"], [1], tick_limit=SHORT).run()
    assert tournament_report.save_series_report(tmp_path / "s.png", run).exists()


def test_match_command_line(tmp_path, capsys):
    from lettuce_conquer import match as cli
    path = tmp_path / "m.json"
    assert cli.main(["play", "--army", "blitz", "--army", "turtle", "--limit", str(SHORT), "--quiet",
                     "--save", str(path), "--csv", str(tmp_path / "m.csv"), "--verify"]) == 0
    assert cli.main(["verify", str(path)]) == 0
    assert cli.main(["show", str(path)]) == 0
    assert cli.main(["compare", str(path), str(path)]) == 0
    assert cli.main(["summarize", str(tmp_path)]) == 0
    assert cli.main(["export", "boom", "--out", str(tmp_path / "s.json")]) == 0
    assert cli.main(["check", str(tmp_path / "s.json")]) == 0
    assert cli.main(["check", str(tmp_path / "missing.json")]) == 1
    out = capsys.readouterr().out
    assert "Verified" in out and "Same final state." in out and "Boom" in out


def test_tournament_command_line(tmp_path, capsys):
    from lettuce_conquer import tournament as cli
    results = tmp_path / "cup.json"
    assert cli.main(["blitz", "boom", "--seeds", "1", "--limit", str(SHORT), "--quiet",
                     "--resume", str(results), "--save-matches", str(tmp_path / "matches")]) == 0
    assert len(list((tmp_path / "matches").glob("*.json"))) == 2
    assert cli.main(["--from", str(results)]) == 0
    assert cli.main(["blitz", "--seeds", "1"]) == 2   # one strategy can't make a tournament
    assert "Rating" in capsys.readouterr().out


def test_game_opens_a_match_with_strategies_and_its_report(tmp_path):
    from lettuce_conquer.game.app import main as game_main
    out = tmp_path / "g.png"
    game_main(["--teams", "2", "--army", "blitz", "--army", "turtle", "--ticks", "300", "--report", "4",
               "--screenshot", str(out)])
    assert out.exists() and out.stat().st_size > 50_000
    spec = sim_match.MatchSpec(seed=2, teams=2, armies=["boom"], tick_limit=400)
    result, _, _ = sim_match.play(spec)
    saved = sim_match.save(tmp_path / "m.json", spec, result)
    game_main(["--match", str(saved), "--ticks", "400", "--screenshot", str(out)])
    assert out.exists()
