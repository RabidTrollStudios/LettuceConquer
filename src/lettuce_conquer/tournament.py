"""Run a tournament between strategies from the command line, without a window.

    python -m lettuce_conquer.tournament default blitz boom turtle --seeds 1-3
    python -m lettuce_conquer.tournament blitz turtle my_strategy.json --armies 3 --seeds 1-2 --csv out/t.csv
    python -m lettuce_conquer.tournament default blitz boom turtle --seeds 1-8 --resume out/cup.json
    python -m lettuce_conquer.tournament --from out/cup.json --report out/cup.png

Every group of strategies plays in every seating on every seed, so no strategy gains from its corner.
Prints the standings, wins by seat and (for 2 armies) head-to-head results, plus a hash that is the same
every time the same tournament is run.
"""
from __future__ import annotations

import argparse
import math
import sys
import time
from pathlib import Path

from lettuce_conquer.sim import data
from lettuce_conquer.sim import match as sim_match
from lettuce_conquer.sim import tournament as sim_tournament


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lettuce_conquer.tournament", description=__doc__.split("\n")[0])
    parser.add_argument("strategies", nargs="*", help="built-in strategy names or strategy JSON files")
    parser.add_argument("--seeds", default="1-2", help="seeds to play, like '1-4,7' (default 1-2)")
    parser.add_argument("--armies", type=int, choices=(2, 3, 4), default=2, help="armies per match (default 2)")
    parser.add_argument("--limit", type=int, default=data.MATCH_TICK_LIMIT, help="tick limit per match")
    parser.add_argument("--csv", help="write every match as a CSV row here")
    parser.add_argument("--standings-csv", help="write the standings table as CSV here")
    parser.add_argument("--json", help="write the whole tournament as JSON here")
    parser.add_argument("--report", help="draw the tournament report to this PNG")
    parser.add_argument("--quiet", action="store_true", help="no line per match")
    parser.add_argument("--dry-run", action="store_true", help="list the fixtures and stop")
    parser.add_argument("--resume", help="keep results in this JSON file as matches finish, and skip any already "
                                         "in it (an interrupted tournament carries on where it stopped)")
    parser.add_argument("--save-matches", help="save every match as a match file in this folder")
    parser.add_argument("--from", dest="from_file", help="don't play: load a finished tournament's JSON results "
                                                          "and print (and with --report, draw) them")
    args = parser.parse_args(argv)

    if args.from_file:
        try:
            cup = sim_tournament.load_results(args.from_file)
        except (ValueError, KeyError, TypeError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        print(cup.format_table())
        if args.report:
            from lettuce_conquer.game import tournament_report
            print(f"Report {tournament_report.save_tournament_report(args.report, cup)}")
        return 0
    if not args.strategies:
        parser.error("name at least two strategies (or use --from)")

    try:
        seeds = sim_tournament.parse_seeds(args.seeds)
        cup = sim_tournament.make(args.strategies, seeds, args.armies, args.limit)
        fixtures = cup.fixtures()
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2

    print(f"{len(fixtures)} matches: {len(cup.strategies)} strategies, {args.armies} armies a match, "
          f"seeds {seeds}, tick limit {args.limit}", flush=True)
    if len(fixtures) > 100 and not args.dry_run:
        seatings = math.factorial(args.armies)
        print(f"  (that's a lot: every group of {args.armies} plays in all {seatings} seatings on every seed; "
              "consider fewer strategies or seeds, and --resume to keep progress)", flush=True)
    if args.dry_run:
        for f in fixtures:
            print(f"  seed {f.seed}: " + " vs ".join(cup.strategies[i].name for i in f.seating))
        return 0

    if args.resume and Path(args.resume).is_file():
        try:
            taken = cup.resume_from(args.resume)
        except (ValueError, KeyError, TypeError) as err:
            print(f"error: {err}", file=sys.stderr)
            return 2
        print(f"Resuming: {taken} matches already played in {args.resume}", flush=True)
    start = time.perf_counter()

    def progress(done, total, played):
        if args.resume:
            cup.write_json(args.resume)
        if args.save_matches:
            names = "_vs_".join(cup.strategies[i].name.replace(" ", "-") for i in played.fixture.seating)
            spec = sim_match.MatchSpec(played.fixture.seed, cup.armies,
                                       [cup.strategies[i] for i in played.fixture.seating], cup.tick_limit)
            sim_match.save(Path(args.save_matches) / f"seed{played.fixture.seed}_{names}.json", spec, played.result)
        if args.quiet:
            return
        r = played.result
        names = [cup.strategies[i].name for i in played.fixture.seating]
        won = names[r.winner] if r.winner >= 0 else "draw"
        elapsed = time.perf_counter() - start
        eta = elapsed / done * (total - done)
        print(f"  [{done}/{total}] seed {played.fixture.seed}: {' vs '.join(names)} -> {won} "
              f"({r.reason}, {r.ticks} ticks)  eta {eta:.0f}s", flush=True)

    cup.run(progress, record=bool(args.save_matches))
    print()
    print(cup.format_table())
    print(f"\nPlayed in {time.perf_counter() - start:.0f}s.")
    if args.csv:
        print(f"CSV  {cup.write_csv(args.csv)}")
    if args.standings_csv:
        print(f"CSV  {cup.write_standings_csv(args.standings_csv)}")
    if args.json:
        print(f"JSON {cup.write_json(args.json)}")
    if args.report:
        from lettuce_conquer.game import tournament_report
        print(f"Report {tournament_report.save_tournament_report(args.report, cup)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
