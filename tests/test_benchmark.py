import json

import pytest

from lettuce_conquer import benchmark as cli
from lettuce_conquer.sim import armies, benchmark as bench
from lettuce_conquer.sim.match import MatchResult


def test_the_suite_has_four_tiers_of_four_valid_strategies_made_of_trees_only():
    tiers = bench.suite()
    assert list(tiers) == list(bench.TIERS) and all(len(entries) == 4 for entries in tiers.values())
    names = set()
    for entries in tiers.values():
        for e in entries:
            strategy = armies.load(e.ref)
            assert armies.warnings(strategy) == [] and e.description
            assert set(strategy.trees) <= set(armies.KINDS)  # trees, nothing else: no extra stock or vision
            names.add(e.name)
    assert len(names) == 16


def test_a_ladder_plays_each_tier_against_the_one_below_in_both_seats():
    ladder = bench.make([1, 2])
    games = ladder.games()
    assert len(games) == 3 * 16 * 2 * 2 and len({g.key() for g in games}) == len(games)
    for g in games:
        tiers = [bench.tier_of(ref) for ref in g.seating]
        assert abs(bench.TIERS.index(tiers[0]) - bench.TIERS.index(tiers[1])) == 1
    assert bench.make([1], ["impossible", "easy"]).steps == [("easy", "impossible")]
    with pytest.raises(ValueError):
        bench.make([1], ["easy"])


def _result(winner):
    return MatchResult(winner, "score" if winner >= 0 else "tie", 100, [1, 1], ["a", "b"], [], "h")


def test_records_and_the_verdict_count_both_seats():
    ladder = bench.make([1], ["easy", "medium"])
    up, low = ladder.tiers["medium"][0].ref, ladder.tiers["easy"][0].ref
    ladder.results[bench.Game(1, (up, low)).key()] = _result(0)     # the upper strategy wins in seat 0
    ladder.results[bench.Game(1, (low, up)).key()] = _result(-1)    # and draws in seat 1
    rec = ladder.record(up, low)
    assert (rec.wins, rec.draws, rec.losses, rec.percent) == (1, 1, 0, 75) and rec.beats
    assert str(ladder.record(low, up)) == "0-1-1"
    assert not ladder.complete() and not ladder.passed() and ladder.failures() == []
    for g in ladder.todo():  # every other upper strategy loses every game
        ladder.results[g.key()] = _result(1 if g.seating[0] == up or bench.tier_of(g.seating[0]) == "medium" else 0)
    assert ladder.complete() and not ladder.passed()
    assert len(ladder.failures()) == 15 and "Not a ladder yet" in ladder.format_table()


def test_a_ladder_saves_resumes_and_hashes_the_same(tmp_path):
    ladder = bench.make([1], ["easy", "medium"], tick_limit=30)
    seen = []
    ladder.run(jobs=1, progress=lambda done, total, game, result: seen.append(done),
               save=lambda lad: lad.save(tmp_path / "ladder.json"))
    assert seen == list(range(1, 33)) and ladder.complete()
    again = bench.make([1], ["easy", "medium"], tick_limit=30)
    assert again.load_results(tmp_path / "ladder.json") == 32 and again.todo() == []
    assert again.table_hash() == ladder.table_hash()
    assert bench.make([1, 2], ["easy", "medium"], tick_limit=30).load_results(tmp_path / "ladder.json") == 32
    with pytest.raises(ValueError):
        bench.make([1], ["easy", "medium"]).load_results(tmp_path / "ladder.json")  # another tick limit


def test_parallel_and_serial_runs_agree():
    serial = bench.make([2], ["hard", "impossible"], tick_limit=40).run(jobs=1)
    parallel = bench.make([2], ["hard", "impossible"], tick_limit=40).run(jobs=4)
    assert serial.table_hash() == parallel.table_hash()


def test_a_gauntlet_finds_the_highest_tier_beaten():
    g = bench.Gauntlet([1], [], ref="mine")
    assert len(g.games()) == 16 * 2
    for game in g.games():
        tier = bench.tier_of(game.seating[0] if game.seating[1] == "mine" else game.seating[1])
        mine = game.seating.index("mine")
        g.results[game.key()] = _result(mine if tier in ("easy", "medium") else 1 - mine)
    assert g.highest_tier_beaten() == "medium"
    first = next(game for game in g.games() if bench.tier_of(game.seating[1]) == "easy")
    g.results[first.key()] = _result(1)  # loses one of its two games to an Easy strategy: no longer beats it
    assert g.highest_tier_beaten() is None


def test_the_command_lists_and_climbs(capsys, tmp_path):
    assert cli.main(["--list"]) == 0
    out = capsys.readouterr().out
    assert all(t.capitalize() in out for t in bench.TIERS)
    code = cli.main(["--tiers", "easy,medium", "--seeds", "1", "--limit", "30", "--jobs", "1", "--quiet",
                     "--resume", str(tmp_path / "l.json")])
    out = capsys.readouterr().out
    assert code in (0, 1) and "Medium against Easy" in out and "Results hash" in out
    assert len(json.loads((tmp_path / "l.json").read_text())["results"]) == 32
    assert cli.main(["--tiers", "easy", "--seeds", "1"]) == 2
