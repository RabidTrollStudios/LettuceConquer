"""Climb the benchmark ladder from the command line: do the tiers really beat each other?

    python -m lettuce_conquer.benchmark --list
    python -m lettuce_conquer.benchmark --seeds 1-3 --resume out/ladder.json
    python -m lettuce_conquer.benchmark --tiers hard,impossible --seeds 1-5 --jobs 8
    python -m lettuce_conquer.benchmark --against my_strategy.json --seeds 1-3

The ladder plays every strategy of each tier against every strategy of the tier below, in both seats,
on every seed, several matches at once. It prints each step's table and exits with 0 only if every
strategy beats every strategy below it. `--against` instead measures one strategy against all sixteen
and reports the highest tier it beats.
"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from lettuce_conquer.sim import armies as army_lib
from lettuce_conquer.sim import benchmark as bench
from lettuce_conquer.sim import data
from lettuce_conquer.sim.tournament import parse_seeds


def _clock(seconds: float) -> str:
    minutes, seconds = divmod(int(seconds), 60)
    return f"{minutes}:{seconds:02d}"


def list_suite() -> None:
    for tier, entries in bench.suite().items():
        print(f"{tier.capitalize()}")
        for e in entries:
            print(f"  {e.ref:<26} {e.name}: {e.description}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lettuce_conquer.benchmark", description=__doc__.split("\n")[0])
    parser.add_argument("--list", action="store_true", help="list the sixteen benchmark strategies and stop")
    parser.add_argument("--seeds", default="1-3", help="seeds to play, like '1-4,7' (default 1-3)")
    parser.add_argument("--tiers", default=",".join(bench.TIERS),
                        help="tiers to climb, lowest first (default easy,medium,hard,impossible)")
    parser.add_argument("--against", help="measure this strategy (a built-in name or a JSON file) against the suite")
    parser.add_argument("--jobs", type=int, default=0, help="matches to play at once (default: one per processor)")
    parser.add_argument("--limit", type=int, default=data.MATCH_TICK_LIMIT, help="tick limit per match")
    parser.add_argument("--resume", help="keep results in this JSON file as games finish, and skip any already in it")
    parser.add_argument("--quiet", action="store_true", help="no line per game")
    args = parser.parse_args(argv)

    try:
        if args.list:
            list_suite()
            return 0
        seeds = parse_seeds(args.seeds)
        if args.against:
            return measure(args, seeds)
        ladder = bench.make(seeds, [t.strip() for t in args.tiers.split(",") if t.strip()], args.limit)
        if args.resume and Path(args.resume).is_file():
            print(f"Resuming: {ladder.load_results(args.resume)} games already played")
    except (ValueError, OSError) as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    started = time.monotonic()

    def progress(done, total, game, result):
        if args.quiet:
            return
        a, b = game.seating
        who = "draw" if result.winner < 0 else game.seating[result.winner]
        elapsed = time.monotonic() - started
        print(f"[{done}/{total} {_clock(elapsed)}] seed {game.seed}: {a} v {b} -> {who} "
              f"({result.reason}, {result.ticks} ticks)", flush=True)

    save = (lambda lad: lad.save(args.resume)) if args.resume else None
    ladder.run(args.jobs, progress, save)
    print()
    print(ladder.format_table())
    print(f"\nPlayed in {_clock(time.monotonic() - started)}.")
    return 0 if ladder.passed() else 1


def measure(args, seeds) -> int:
    """One strategy against every benchmark strategy: its record per tier, and the highest tier it beats."""
    strategy = army_lib.load(args.against)
    gauntlet = bench.Gauntlet(seeds, [], args.limit, ref=args.against)
    if args.resume and Path(args.resume).is_file():
        print(f"Resuming: {gauntlet.load_results(args.resume)} games already played")
    started = time.monotonic()
    gauntlet.run(args.jobs, None if args.quiet else lambda d, t, g, r: print(
        f"[{d}/{t}] seed {g.seed}: {' v '.join(g.seating)} -> {'draw' if r.winner < 0 else g.seating[r.winner]}",
        flush=True), (lambda lad: lad.save(args.resume)) if args.resume else None)
    print(f"\n{strategy.name} against the benchmark suite:")
    for tier, rows in gauntlet.tier_records().items():
        total = bench.Record()
        for _, rec in rows:
            total.add(rec)
        cells = ", ".join(f"{e.name} {rec}{'' if rec.beats else '!'}" for e, rec in rows)
        print(f"  {tier.capitalize():<11}{str(total):>9} ({total.percent}%)   {cells}")
    best = gauntlet.highest_tier_beaten()
    print(f"\nBeats every strategy up to: {best.capitalize() if best else 'none yet (start with the Easy tier)'}")
    print(f"Played in {_clock(time.monotonic() - started)}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
