"""Play, save, check and inspect matches from the command line, without a window.

    python -m lettuce_conquer.match play --army blitz --army turtle --seed 3 --save matches/m.json --report r.png
    python -m lettuce_conquer.match verify matches/m.json
    python -m lettuce_conquer.match show matches/m.json
    python -m lettuce_conquer.match report matches/m.json --out report.png
    python -m lettuce_conquer.match series blitz turtle --seeds 1-3 --report series.png
    python -m lettuce_conquer.match strategies
    python -m lettuce_conquer.match check my_strategy.json
    python -m lettuce_conquer.match compare matches/a.json matches/b.json
    python -m lettuce_conquer.match summarize out/matches
    python -m lettuce_conquer.match export blitz --out my_strategy.json

Strategies are built-in names (see `strategies`) or paths to strategy JSON files.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
import time
from pathlib import Path

from lettuce_conquer.sim import armies as army_lib
from lettuce_conquer.sim import data
from lettuce_conquer.sim import match as sim_match


def _print_summary(summary: list) -> None:
    for army in summary:
        units = ", ".join(f"{k} {v}" for k, v in army["sprouted"].items() if v)
        lost = sum(army["lost"].values())
        felled = sum(army["felled"].values())
        delivered = ", ".join(f"{k} {v}" for k, v in army["delivered"].items() if v)
        print(f"  {army['color']:7} {army['strategy']:10} score {army['score']:6}  "
              f"sprouted [{units or 'none'}]  lost {lost}  felled {felled}  delivered [{delivered or 'none'}]")


def cmd_play(args) -> int:
    spec = sim_match.MatchSpec(args.seed, args.teams, args.army, args.limit)
    names = [s.name for s in spec.strategies()]
    print(f"Seed {args.seed}, {args.teams} armies: " + " vs ".join(
        f"{data.TEAM_COLORS[i]} {n}" for i, n in enumerate(names)), flush=True)
    start = time.perf_counter()

    def progress(world):
        if not args.quiet:
            print(f"  tick {world.tick}", flush=True)

    result, world, recorder = sim_match.play(spec, record=True, progress=progress)
    elapsed = time.perf_counter() - start
    print(result.describe())
    _print_summary(result.summary)
    print(f"Played {result.ticks} ticks in {elapsed:.1f}s ({result.ticks / max(elapsed, 1e-9):.0f} ticks/s).")
    if args.save:
        print(f"Saved {sim_match.save(args.save, spec, result)}")
    if args.report:
        from lettuce_conquer.game import report
        print(f"Report {report.save_report(args.report, world, recorder, result)}")
    if args.csv:
        print(f"CSV {write_samples(args.csv, recorder)}")
    if args.verify:
        replayed, _, _ = sim_match.play(spec)
        same = replayed.final_hash == result.final_hash
        print("Verified: a replay ends in exactly the same state." if same else "MISMATCH: a replay ended differently!")
        return 0 if same else 1
    return 0


def cmd_export(args) -> int:
    """Write a strategy as one self-contained JSON file, every tree written out, ready to edit."""
    strategy = army_lib.load(args.strategy)
    doc = strategy.embedded()
    if args.name:
        doc["name"] = args.name
    path = Path(args.out)
    if path.exists() and not args.force:
        print(f"error: {path} already exists (use --force to overwrite it)", file=sys.stderr)
        return 2
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(doc, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {path}: {doc['name']}, every tree included. Edit it, then try it with "
          f"`python -m lettuce_conquer.match check {path}`.")
    return 0


def write_samples(path, recorder) -> Path:
    """Every army's samples over the match (score, units, stock, deliveries...) as CSV rows."""
    rows = recorder.to_rows()
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        out = csv.DictWriter(f, fieldnames=list(rows[0]))
        out.writeheader()
        out.writerows(rows)
    return path


def cmd_series(args) -> int:
    from lettuce_conquer.sim import series as sim_series
    from lettuce_conquer.sim import tournament as sim_tournament
    run = sim_series.make(args.strategies, sim_tournament.parse_seeds(args.seeds), args.teams, args.limit)
    total = len(run.cup.fixtures())
    print(f"{total} games: " + " vs ".join(s.name for s in run.cup.strategies) + f", seeds {run.cup.seeds}", flush=True)
    start = time.perf_counter()

    def progress(done, total, game):
        names = [run.cup.strategies[i].name for i in game.seating]
        won = names[game.result.winner] if game.result.winner >= 0 else "draw"
        print(f"  [{done}/{total}] seed {game.seed}: {' vs '.join(names)} -> {won} ({game.result.reason})", flush=True)

    run.run(None if args.quiet else progress)
    print()
    print(run.cup.format_table())
    print(f"\nPlayed in {time.perf_counter() - start:.0f}s.")
    if args.report:
        from lettuce_conquer.game import tournament_report
        print(f"Report {tournament_report.save_series_report(args.report, run)}")
    if args.csv:
        print(f"CSV {write_bands(args.csv, run)}")
    return 0


def write_bands(path, run) -> Path:
    """Each strategy's average, lowest and highest curve over the series, one row per strategy and tick."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8") as f:
        out = csv.writer(f)
        out.writerow(["strategy", "measure", "tick", "mean", "low", "high"])
        for idx, strategy in enumerate(run.cup.strategies):
            for measure in ("score", "army_value", "income"):
                mean, low, high = run.band(idx, measure)
                for (tick, m), (_, lo), (_, hi) in zip(mean, low, high):
                    out.writerow([strategy.name, measure, tick, m, lo, hi])
    return path


def cmd_summarize(args) -> int:
    """Average each strategy's numbers over a folder of saved matches, from their recorded summaries."""
    files = sorted(Path(args.folder).glob("*.json"))
    totals: dict[str, dict] = {}
    skipped = 0
    for path in files:
        try:
            _, result = sim_match.load(path)
        except ValueError:
            skipped += 1
            continue
        if result is None or not result.summary:
            skipped += 1
            continue
        for seat, army in enumerate(result.summary):
            row = totals.setdefault(army["strategy"], {"games": 0, "wins": 0, "score": 0, "delivered": 0,
                                                       "sprouted": 0, "felled": 0, "lost": 0, "damage": 0,
                                                       "raids": 0})
            row["raids"] += army.get("raids", 0)
            row["games"] += 1
            row["wins"] += result.winner == seat
            row["score"] += army["score"]
            row["delivered"] += sum(v for k, v in army["delivered"].items() if k != "water")
            row["sprouted"] += sum(army["sprouted"].values())
            row["felled"] += sum(army["felled"].values())
            row["lost"] += sum(army["lost"].values())
            row["damage"] += army["damage_dealt"]
    if not totals:
        print(f"No match files with recorded summaries in {args.folder}")
        return 1
    header = ("Strategy", "Games", "Won", "Score", "Delivered", "Sprouted", "Felled", "Lost", "Damage", "Raids")
    rows = [header]
    for name, row in sorted(totals.items(), key=lambda kv: (-kv[1]["wins"], kv[0])):
        n = row["games"]
        rows.append((name, str(n), str(row["wins"])) + tuple(str(row[k] // n) for k in
                                                              ("score", "delivered", "sprouted", "felled", "lost",
                                                               "damage", "raids")))
    width = [max(len(r[c]) for r in rows) for c in range(len(header))]
    for r in rows:
        print("  ".join(c.ljust(w) if i == 0 else c.rjust(w) for i, (c, w) in enumerate(zip(r, width))))
    print(f"Averages per game over {len(files) - skipped} matches" + (f" ({skipped} files skipped)" if skipped else ""))
    return 0


def cmd_compare(args) -> int:
    """Two saved matches side by side: settings, strategies and results."""
    loaded = [sim_match.load(path) for path in (args.first, args.second)]
    rows = [("", Path(args.first).name, Path(args.second).name)]
    rows.append(("seed", *(str(spec.seed) for spec, _ in loaded)))
    rows.append(("armies", *(str(spec.teams) for spec, _ in loaded)))
    rows.append(("tick limit", *(str(spec.tick_limit) for spec, _ in loaded)))
    for i in range(max(spec.teams for spec, _ in loaded)):
        cells = []
        for spec, result in loaded:
            if i >= spec.teams:
                cells.append("-")
                continue
            s = spec.strategies()[i]
            score = f", score {result.scores[i]}" if result is not None else ""
            cells.append(f"{s.name} ({s.fingerprint()}){score}")
        rows.append((data.TEAM_COLORS[i], *cells))
    rows.append(("result", *((r.describe() if r is not None else "not recorded") for _, r in loaded)))
    same = [spec.to_dict() == loaded[0][0].to_dict() for spec, _ in loaded]
    width = [max(len(r[c]) for r in rows) for c in range(3)]
    for row in rows:
        print("  ".join(cell.ljust(w) for cell, w in zip(row, width)))
    print("Same match setup." if all(same) else "Different setups.")
    if all(same) and all(r is not None for _, r in loaded):
        print("Same final state." if loaded[0][1].final_hash == loaded[1][1].final_hash else "Different final states.")
    return 0


def cmd_verify(args) -> int:
    start = time.perf_counter()
    ok, message = sim_match.verify(args.file)
    print(f"{'OK' if ok else 'MISMATCH'}: {message} ({time.perf_counter() - start:.1f}s)")
    return 0 if ok else 1


def cmd_show(args) -> int:
    spec, result = sim_match.load(args.file)
    print(f"Seed {spec.seed}, {spec.teams} armies, tick limit {spec.tick_limit}")
    for i, s in enumerate(spec.strategies()):
        print(f"  {data.TEAM_COLORS[i]:7} {s.name} ({s.fingerprint()})")
    if result is None:
        print("No result recorded.")
    else:
        print(result.describe())
        _print_summary(result.summary)
    return 0


def cmd_report(args) -> int:
    from lettuce_conquer.game import report
    spec, _ = sim_match.load(args.file)
    result, world, recorder = sim_match.play(spec, record=True)
    print(result.describe())
    pages = [args.page - 1] if args.page else None
    print(f"Report {report.save_report(args.out, world, recorder, result, pages=pages)}")
    return 0


def cmd_check(args) -> int:
    """Check strategy files: every tree is valid and in the right scope, and show what each kind runs."""
    failed = 0
    for ref in args.strategies:
        try:
            strategy = army_lib.load(ref)
        except ValueError as err:
            failed += 1
            print(f"{ref}: NOT OK")
            for line in str(err).splitlines():
                print(f"  {line.strip()}")
            continue
        print(f"{ref}: OK, {strategy.name} ({strategy.fingerprint()})")
        for kind, (key, tree) in strategy.resolved().items():
            source = "own tree" if kind in strategy.trees and not isinstance(strategy.trees[kind], str) else (
                strategy.trees.get(kind) or f"default ({data.DEFAULT_TREES[kind]})")
            print(f"  {kind:8} {tree.get('name', key)}  [{source}]")
        for warning in army_lib.warnings(strategy):
            print(f"  warning: {warning}")
    return 1 if failed else 0


def cmd_strategies(args) -> int:
    for name in army_lib.builtin_names():
        s = army_lib.load(name)
        print(f"{name:10} {s.name:10} {s.description}")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m lettuce_conquer.match", description=__doc__.split("\n")[0])
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("play", help="play a match headless and print the result")
    p.add_argument("--seed", type=int, default=1)
    p.add_argument("--teams", type=int, choices=(2, 3, 4), default=2)
    p.add_argument("--army", action="append", default=[], metavar="STRATEGY",
                   help="a strategy per army, in seat order (built-in name or file); missing armies play the default")
    p.add_argument("--limit", type=int, default=data.MATCH_TICK_LIMIT, help="tick limit (10 ticks = 1 second)")
    p.add_argument("--save", help="write the match file here")
    p.add_argument("--report", help="draw the match report to PNGs (one per page, named after this one)")
    p.add_argument("--csv", help="write every army's samples over the match to this CSV file")
    p.add_argument("--verify", action="store_true", help="replay the match afterwards and check it ends the same")
    p.add_argument("--quiet", action="store_true", help="no progress lines")
    p.set_defaults(func=cmd_play)

    p = sub.add_parser("export", help="write a strategy as a self-contained JSON file to edit")
    p.add_argument("strategy", help="a built-in strategy name or a strategy file")
    p.add_argument("--out", required=True)
    p.add_argument("--name", help="a new name for the copy")
    p.add_argument("--force", action="store_true", help="overwrite the file if it exists")
    p.set_defaults(func=cmd_export)

    p = sub.add_parser("series", help="play strategies over several seeds and every seating, and compare curves")
    p.add_argument("strategies", nargs="+", help="built-in strategy names or strategy JSON files")
    p.add_argument("--seeds", default="1-2", help="seeds to play, like '1-4,7'")
    p.add_argument("--teams", type=int, choices=(2, 3, 4), default=2, help="armies per game")
    p.add_argument("--limit", type=int, default=data.MATCH_TICK_LIMIT, help="tick limit per game")
    p.add_argument("--report", help="draw the series report to this PNG")
    p.add_argument("--csv", help="write each strategy's average, lowest and highest curves to this CSV file")
    p.add_argument("--quiet", action="store_true", help="no line per game")
    p.set_defaults(func=cmd_series)

    p = sub.add_parser("summarize", help="average each strategy's numbers over a folder of saved matches")
    p.add_argument("folder")
    p.set_defaults(func=cmd_summarize)

    p = sub.add_parser("compare", help="show two saved matches side by side")
    p.add_argument("first")
    p.add_argument("second")
    p.set_defaults(func=cmd_compare)

    p = sub.add_parser("verify", help="replay a saved match and check it ends exactly as recorded")
    p.add_argument("file")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("show", help="print what a saved match holds")
    p.add_argument("file")
    p.set_defaults(func=cmd_show)

    p = sub.add_parser("report", help="replay a saved match and draw its report")
    p.add_argument("file")
    p.add_argument("--out", default="screenshots/report.png")
    p.add_argument("--page", type=int, choices=range(1, 6), help="draw only this page (1-5)")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("check", help="check strategy files and show which tree each kind runs")
    p.add_argument("strategies", nargs="+")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("strategies", help="list the built-in strategies")
    p.set_defaults(func=cmd_strategies)

    args = parser.parse_args(argv)
    if args.command == "play" and len(args.army) > args.teams:
        parser.error(f"{len(args.army)} strategies for {args.teams} armies")
    try:
        return args.func(args)
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
