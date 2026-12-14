"""UAS video receiver — live view from any drone video link.

Run from the repo root:   python -m receiver            (feeds in config/feeds.yaml)
                          python -m receiver --feed analog58
                          python -m receiver --grid      (all feeds at once)
                          python -m receiver --list

Keys:
  Tab / Shift+Tab  next / previous feed     1-9  jump to feed
  G  grid of all feeds    R  record (stream copy, .mkv)    P  snapshot (.png)
  F  fullscreen           H  hide/show overlay             Esc  quit
"""

from __future__ import annotations
import argparse
import os
import sys
import time

import pygame

from .feeds import load_feeds
from .sources import make_source
from . import view

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REC_DIR = os.path.join(REPO, "recordings")
SNAP_DIR = os.path.join(REPO, "snapshots")


class Manager:
    """Owns the running sources. Single view runs only the active feed (feeds
    often share a port/device, and every decoder costs CPU); grid runs all."""

    def __init__(self, feeds, order):
        self.feeds = feeds
        self.order = order
        self.sources = {}

    def source(self, key):
        if key not in self.sources:
            f = self.feeds[key]
            try:
                src = make_source(f.source, **f.opts)
            except Exception as e:
                src = None
                print(f"[{key}] cannot create source: {e}", file=sys.stderr)
            self.sources[key] = src
            if src:
                src.start()
        return self.sources[key]

    def keep_only(self, keys):
        for k in list(self.sources):
            if k not in keys:
                s = self.sources.pop(k)
                if s:
                    s.stop()

    def close(self):
        self.keep_only(())


def _stamp():
    return time.strftime("%Y%m%d-%H%M%S")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="python -m receiver", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--feed", help="feed key to start on")
    ap.add_argument("--grid", action="store_true", help="start in grid view")
    ap.add_argument("--fullscreen", action="store_true")
    ap.add_argument("--config", help="path to a feeds.yaml")
    ap.add_argument("--list", action="store_true", help="list feeds and exit")
    args = ap.parse_args(argv)
    if argv is None:
        from .video_env import relaunch_with_video_env
        relaunch_with_video_env("receiver")

    feeds, order, active = load_feeds(args.config)
    if args.list:
        for k in order:
            f = feeds[k]
            print(f"{k:<14} {f.source:<6} {f.name}")
        return 0
    if args.feed:
        if args.feed not in feeds:
            print(f"unknown feed '{args.feed}', have: {', '.join(order)}", file=sys.stderr)
            return 2
        active = args.feed

    pygame.init()
    flags = pygame.RESIZABLE | (pygame.FULLSCREEN if args.fullscreen else 0)
    screen = pygame.display.set_mode((0, 0) if args.fullscreen else (960, 600), flags)
    pygame.display.set_caption("UAS Receiver")
    clock = pygame.time.Clock()

    mgr = Manager(feeds, order)
    idx = order.index(active)
    grid = args.grid
    overlay = True
    fullscreen = args.fullscreen
    flash = view.Flash()
    flash.show(f"feed: {feeds[order[idx]].name}")

    running = True
    while running:
        for ev in pygame.event.get():
            if ev.type == pygame.QUIT:
                running = False
            elif ev.type == pygame.VIDEORESIZE and not fullscreen:
                screen = pygame.display.set_mode(ev.size, pygame.RESIZABLE)
            elif ev.type == pygame.KEYDOWN:
                key = order[idx]
                src = mgr.sources.get(key)
                if ev.key == pygame.K_ESCAPE:
                    running = False
                elif ev.key == pygame.K_TAB:
                    step = -1 if ev.mod & pygame.KMOD_SHIFT else 1
                    idx = (idx + step) % len(order)
                    flash.show(f"feed: {feeds[order[idx]].name}")
                elif pygame.K_1 <= ev.key <= pygame.K_9:
                    n = ev.key - pygame.K_1
                    if n < len(order):
                        idx = n
                        grid = False
                        flash.show(f"feed: {feeds[order[idx]].name}")
                elif ev.key == pygame.K_g:
                    grid = not grid
                    flash.show("grid view" if grid else "single view")
                elif ev.key == pygame.K_h:
                    overlay = not overlay
                elif ev.key == pygame.K_f:
                    fullscreen = not fullscreen
                    screen = (pygame.display.set_mode((0, 0), pygame.FULLSCREEN)
                              if fullscreen else
                              pygame.display.set_mode((960, 600), pygame.RESIZABLE))
                elif ev.key == pygame.K_r and src:
                    if src.recording:
                        src.stop_recording()
                        flash.show(f"recording stopped: {os.path.relpath(src.record_path, REPO)}")
                    elif src.start_recording(os.path.join(REC_DIR, f"{key}_{_stamp()}.mkv")):
                        flash.show("recording (starts at next keyframe)")
                    else:
                        flash.show("this source can't record")
                elif ev.key == pygame.K_p and src:
                    fr = src.latest()
                    if fr:
                        os.makedirs(SNAP_DIR, exist_ok=True)
                        path = os.path.join(SNAP_DIR, f"{key}_{_stamp()}.png")
                        pygame.image.save(view.frame_surface(fr), path)
                        flash.show(f"snapshot: {os.path.relpath(path, REPO)}")
                    else:
                        flash.show("no picture to snapshot")

        # run exactly the sources the current view needs
        wanted = order if grid else [order[idx]]
        mgr.keep_only(wanted)
        for k in wanted:
            mgr.source(k)

        if grid:
            view.draw_grid(screen, [(feeds[k], mgr.sources.get(k)) for k in order],
                           order.index(order[idx]), overlay, flash.text())
        else:
            k = order[idx]
            view.draw_single(screen, feeds[k], mgr.sources.get(k), idx, len(order),
                             overlay, flash.text())
        pygame.display.flip()
        clock.tick(60)

    mgr.close()
    pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())
