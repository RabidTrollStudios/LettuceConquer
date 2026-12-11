"""Run a match: behavior trees drive every army; you watch, pan, zoom, inspect and replay.

The game opens full screen (F11 switches to a window and back; `--windowed` starts in one). Every game
is a match: it ends when one army is left, or at the tick limit on score. Give each army a strategy
with `--army` (in seat order), or open a saved match with `--match`. `,` and `.` jump 30 seconds back
or ahead, and G shows the match report.

`--screenshot PATH` runs headlessly to `--ticks`, draws one frame and saves it.
"""
from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

from lettuce_conquer.sim import data
from lettuce_conquer.sim import match as sim_match
from lettuce_conquer.sim.data import TICKS_PER_SECOND, TILE

WINDOW_SIZE = (1280, 720)  # windowed size, and the size of headless screenshots
SPEEDS = (1, 2, 4, 8, 16)
PAN_SPEED = 900  # screen pixels per second
JUMP_TICKS = 300  # how far `,` and `.` jump (30 game seconds)
SAVE_DIR = Path("screenshots")  # where P saves the match file and its report
REPORT_REFRESH = 50  # ticks between redraws of an open report while the match plays


def parse_args(argv):
    parser = argparse.ArgumentParser(description="Lettuce Conquer: watch behavior-tree armies on a farm.")
    parser.add_argument("--seed", type=int, default=1, help="map seed")
    parser.add_argument("--teams", type=int, choices=(2, 3, 4), default=4, help="number of armies")
    parser.add_argument("--army", action="append", default=[], metavar="STRATEGY",
                        help="a strategy per army, in seat order: a built-in name (default, blitz, boom, turtle) "
                             "or a strategy JSON file; armies without one play the default")
    parser.add_argument("--limit", type=int, default=data.MATCH_TICK_LIMIT, help="tick limit (10 ticks = 1 second)")
    parser.add_argument("--match", type=Path, help="open a saved match file (its seed, armies and strategies)")
    parser.add_argument("--save", type=Path, help="save the match to this file when you quit")
    parser.add_argument("--one-worker", action="store_true",
                        help="start each army with one Spud only (the real rule) instead of the demo army")
    parser.add_argument("--ticks", type=int, default=0, help="jump to this tick before showing anything")
    parser.add_argument("--zoom", type=float, help="start at this zoom (default: the whole map, fitted between the panels)")
    parser.add_argument("--inspect", type=int, help="select the unit with this id at the start")
    parser.add_argument("--inspect-team", type=int, help="select this team's planner at the start")
    parser.add_argument("--report", type=int, nargs="?", const=1, default=0, metavar="PAGE",
                        help="start with the match report open (optionally at page 1-5)")
    parser.add_argument("--windowed", action="store_true", help="start in a window instead of full screen")
    parser.add_argument("--screenshot", type=Path, help="draw one frame to this PNG and exit")
    args = parser.parse_args(argv)
    if len(args.army) > args.teams:
        parser.error(f"{len(args.army)} strategies for {args.teams} armies")
    return args


def make_spec(args) -> sim_match.MatchSpec:
    if args.match:
        spec, _ = sim_match.load(args.match)
        return spec
    return sim_match.MatchSpec(args.seed, args.teams, args.army, args.limit, demo_army=not args.one_worker)


def main(argv: list[str] | None = None) -> None:
    args = parse_args(argv)
    try:
        spec = make_spec(args)
    except ValueError as err:
        print(f"error: {err}", file=sys.stderr)
        raise SystemExit(2)

    if args.screenshot:
        os.environ["SDL_VIDEODRIVER"] = "dummy"
    import pygame
    from lettuce_conquer.game import render, report

    replay = sim_match.Replay(spec)
    replay.seek(args.ticks)

    if sys.platform == "win32" and not args.screenshot:
        try:  # draw at the screen's real resolution instead of letting Windows scale (and blur) the game
            import ctypes
            ctypes.windll.user32.SetProcessDPIAware()
        except (AttributeError, OSError):
            pass

    def open_display(fullscreen: bool):
        if fullscreen:
            return pygame.display.set_mode((0, 0), pygame.FULLSCREEN)  # the desktop's own resolution
        return pygame.display.set_mode(WINDOW_SIZE, pygame.RESIZABLE)

    pygame.init()
    try:
        fullscreen = not (args.windowed or args.screenshot)
        screen = open_display(fullscreen)
        pygame.display.set_caption("Lettuce Conquer: Leaf No One Behind")
        font, small = pygame.font.Font(None, 26), pygame.font.Font(None, 22)
        steps = render.zoom_steps(screen, replay.world)
        zoom = steps[0] if args.zoom is None else min(steps, key=lambda z: abs(z - args.zoom))
        cam = render.Camera(0, 0, zoom)
        cam.center_on(*replay.world.center(*replay.world.teams[0].spawn), screen)

        def refit(old_steps):
            """After the screen changes size: stay fully zoomed out if we were, and never go past the new fit."""
            new = render.zoom_steps(screen, replay.world)
            if cam.zoom == old_steps[0] or cam.zoom < new[0]:
                cam.zoom = new[0]
            return new
        selected = None
        if args.inspect is not None:
            selected = next((u for u in replay.world.units if u.id == args.inspect), None)
        elif args.inspect_team is not None:
            selected = replay.world.teams[args.inspect_team]
        speed_i, paused = 0, False
        show_report = bool(args.report)
        report_page = max(0, args.report - 1)
        report_cache = {"tick": None, "size": None, "surface": None, "page": None, "tabs": []}

        def outcome():
            return sim_match.decide(replay.world, spec.tick_limit) if replay.over else None

        def draw_report_overlay():
            size = screen.get_size()
            tick = replay.world.tick
            stale = (report_cache["size"] != size or report_cache["tick"] is None or report_cache["page"] != report_page
                     or abs(tick - report_cache["tick"]) >= REPORT_REFRESH or (replay.over and report_cache["tick"] != tick))
            if stale:
                surface = pygame.Surface(size, pygame.SRCALPHA)
                margin = max(20, min(size) // 30)
                rect = pygame.Rect(margin, margin, size[0] - 2 * margin, size[1] - 2 * margin)
                result = replay.result() if replay.over else None
                tabs = report.draw_report(surface, replay.world, replay.recorder, result, rect, report_page)
                report_cache.update(tick=tick, size=size, surface=surface, page=report_page, tabs=tabs)
            screen.blit(report_cache["surface"], (0, 0))

        def draw(alpha):
            world = replay.world
            cam.clamp(world.width * TILE, world.height * TILE, screen)
            render.draw_world(screen, world, cam, alpha, selected)
            render.draw_hud(screen, small, world, SPEEDS[speed_i], paused, outcome())
            if selected is not None:
                render.draw_inspector(screen, font, small, world, selected)
            if show_report:
                draw_report_overlay()

        def save_now():
            """P: save the match so far (a match file that replays to this moment) and every report page."""
            world = replay.world
            stem = SAVE_DIR / f"match_seed{spec.seed}_tick{world.tick}"
            saved = sim_match.save(stem.with_suffix(".json"), spec, replay.result() if replay.over else None)
            report.save_report(stem.with_name(stem.name + "_report.png"), world, replay.recorder,
                               replay.result() if replay.over else None)
            print(f"Saved {saved} and its report pages next to it", flush=True)

        def jump(tick):
            """Move the match to `tick`, keeping the map drawing cache and what's selected."""
            nonlocal selected
            old = replay.world
            ground = old.__dict__.get("_ground")
            world = replay.seek(tick)
            if world is not old and ground is not None:
                world.__dict__["_ground"] = ground
            if selected is not None and hasattr(selected, "kind"):
                selected = next((u for u in world.units if u.id == selected.id), None)
            elif selected is not None:
                selected = world.teams[selected.id]
            report_cache["tick"] = None

        if args.screenshot:
            draw(1.0)
            args.screenshot.parent.mkdir(parents=True, exist_ok=True)
            pygame.image.save(screen, str(args.screenshot))
            return

        clock = pygame.time.Clock()
        carry = 0.0
        dragging = None
        running = True
        while running:
            dt = clock.tick(60) / 1000
            world = replay.world
            for event in pygame.event.get():
                if event.type == pygame.QUIT:
                    running = False
                elif event.type == pygame.KEYDOWN:
                    if event.key == pygame.K_ESCAPE:
                        if show_report:
                            show_report = False
                        else:
                            running = False
                    elif event.key == pygame.K_F11:
                        fullscreen = not fullscreen
                        screen = open_display(fullscreen)
                        steps = refit(steps)
                    elif event.key == pygame.K_SPACE:
                        paused = not paused
                    elif event.key == pygame.K_g:
                        show_report = not show_report
                        report_cache["tick"] = None
                    elif event.key == pygame.K_p:
                        save_now()
                    elif show_report and event.key in (pygame.K_LEFT, pygame.K_RIGHT):
                        report_page = (report_page + (1 if event.key == pygame.K_RIGHT else -1)) % len(report.PAGES)
                    elif show_report and pygame.K_1 <= event.key < pygame.K_1 + len(report.PAGES):
                        report_page = event.key - pygame.K_1
                    elif event.key == pygame.K_RIGHTBRACKET:
                        speed_i = min(speed_i + 1, len(SPEEDS) - 1)
                    elif event.key == pygame.K_LEFTBRACKET:
                        speed_i = max(speed_i - 1, 0)
                    elif event.key == pygame.K_COMMA:
                        jump(world.tick - JUMP_TICKS)
                        world = replay.world
                    elif event.key == pygame.K_PERIOD:
                        jump(world.tick + JUMP_TICKS)
                        world = replay.world
                    elif event.key == pygame.K_TAB and world.units:
                        ids = [u.id for u in world.units]
                        nxt = ids[(ids.index(selected.id) + 1) % len(ids)] if selected in world.units else ids[0]
                        selected = next(u for u in world.units if u.id == nxt)
                        cam.center_on(selected.x, selected.y, screen)
                elif event.type == pygame.VIDEORESIZE:
                    screen = pygame.display.get_surface()
                    steps = refit(steps)
                elif show_report:
                    if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:  # a click on a page tab
                        for i, tab in enumerate(report_cache["tabs"]):
                            if tab is not None and tab.collidepoint(event.pos):
                                report_page = i
                    continue  # the report covers the map: map clicks and drags wait until it's closed
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:  # an army's panel, or the map
                    selected = render.panel_at(screen, world, event.pos) or render.pick(
                        world, cam, event.pos, carry * TICKS_PER_SECOND * SPEEDS[speed_i])
                elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 3:
                    dragging = event.pos
                elif event.type == pygame.MOUSEBUTTONUP and event.button == 3:
                    dragging = None
                elif event.type == pygame.MOUSEMOTION and dragging:
                    cam.x -= (event.pos[0] - dragging[0]) / cam.zoom
                    cam.y -= (event.pos[1] - dragging[1]) / cam.zoom
                    dragging = event.pos
                elif event.type == pygame.MOUSEWHEEL:
                    i = min(range(len(steps)), key=lambda n: abs(steps[n] - cam.zoom))
                    new = steps[min(max(i + event.y, 0), len(steps) - 1)]
                    mx, my = pygame.mouse.get_pos()
                    wx, wy = cam.to_world(mx, my)
                    cam.zoom = new
                    cam.x, cam.y = wx - mx / new, wy - my / new  # keep the point under the mouse still
            keys = pygame.key.get_pressed()
            step = 0 if show_report else PAN_SPEED * dt / cam.zoom  # the arrow keys turn report pages instead
            cam.x += step * ((keys[pygame.K_RIGHT] or keys[pygame.K_d]) - (keys[pygame.K_LEFT] or keys[pygame.K_a]))
            cam.y += step * ((keys[pygame.K_DOWN] or keys[pygame.K_s]) - (keys[pygame.K_UP] or keys[pygame.K_w]))

            interval = 1 / (TICKS_PER_SECOND * SPEEDS[speed_i])
            if not paused and not replay.over:
                carry += dt
                while carry >= interval and replay.step():
                    carry -= interval
            if replay.over:
                carry = 0.0
            draw(min(carry / interval, 1.0) if not paused and not replay.over else 1.0)
            pygame.display.flip()
    finally:
        if args.save:
            path = sim_match.save(args.save, spec, replay.result() if replay.over else None)
            print(f"Saved {path}")
        pygame.quit()


if __name__ == "__main__":
    main()
