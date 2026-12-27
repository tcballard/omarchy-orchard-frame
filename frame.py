#!/usr/bin/env python3
"""Orchard Frame v0.0.1"""

import argparse
import fcntl
import hashlib
import os
import queue
import signal
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
os.environ["SDL_VIDEO_ALLOW_SCREENSAVER"] = "0"
import pygame as pg

from photos import Inbox, Light, active, album, save, settings, work
from receiver import Receiver
from ui import UI, font, glyph, qr

VERSION = "0.0.1"
ROOT = Path(__file__).resolve().parent


def parse(args=None):
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("album", type=Path, nargs="?", default=ROOT / "examples/Summer")
    p.add_argument(
        "--state",
        type=Path,
        default=Path(os.getenv("XDG_DATA_HOME", Path.home() / ".local/share"))
        / "orchard-frame",
    )
    p.add_argument("--window", metavar="WIDTHxHEIGHT")
    p.add_argument("--bind", help="Specific LAN IPv4 for on-demand pairing")
    p.add_argument("--port", type=int, default=8443)
    p.add_argument("--cert", type=Path)
    p.add_argument("--key", type=Path)
    p.add_argument(
        "--backlight", type=Path, help="Writable /sys/class/backlight/NAME/brightness"
    )
    p.add_argument("--version", action="version", version=VERSION)
    a = p.parse_args(args)
    if bool(a.cert) != bool(a.key):
        p.error("Supply both --cert and --key")
    if not a.album.is_dir():
        p.error("Select an existing album directory")
    if a.backlight and (
        a.backlight.parent.parent != Path("/sys/class/backlight")
        or a.backlight.name != "brightness"
    ):
        p.error("Expected /sys/class/backlight/NAME/brightness")
    return a


class Frame:
    def __init__(self, opts):
        self.opts = opts
        opts.state.mkdir(mode=0o700, parents=True, exist_ok=True)
        self.lock = (opts.state / "frame.lock").open("a")
        try:
            fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise SystemExit("This frame is already running")
        self.path = opts.state / "settings.json"
        self.cfg = settings(self.path)
        self.inbox = Inbox(opts.state / "inbox")
        self.files = album(opts.album.resolve()) + self.inbox.files()
        self.light = Light(opts.backlight)
        self.shade = 100
        self.incoming = queue.SimpleQueue()
        self.receiver = None
        self.last_rx = None
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.job = self.ready = self.current = self.old = None
        self.index = -1
        self.bad = set()
        self.goal = None
        self.paused = self.controls = False
        self.panel = self.message = ""
        self.press = None
        self.dirty = self.running = True
        self.deadline = self.hide = self.expire = self.fade = 0
        self.clockminute = None
        self.changes = 0
        pg.display.init()
        pg.font.init()
        pg.display.set_caption("Orchard Frame")
        self.saver = pg.display.get_allow_screensaver()
        if opts.window:
            size = tuple(map(int, opts.window.lower().split("x")))
            self.screen = pg.display.set_mode(size)
        else:
            self.screen = pg.display.set_mode((0, 0), pg.FULLSCREEN)
            pg.mouse.set_visible(False)
        pg.display.set_allow_screensaver(False)
        self.size = self.screen.get_size()
        if self.size[0] * self.size[1] > 4200000:
            raise SystemExit("Use --window 2048x1536 or a smaller output")
        self.ui = UI(self.screen)
        if self.files:
            idx = next(
                (i for i, p in enumerate(self.files) if self.id(p) == self.cfg["last"]),
                0,
            )
            self.want(idx)

    @property
    def empty(self):
        return not self.files or len(self.bad) >= len(self.files)

    def id(self, path=None):
        p = path or self.files[self.index]
        return hashlib.sha256(os.fsencode(p)).hexdigest()

    def fav(self):
        return self.id() in self.cfg["favourites"]

    def persist(self):
        try:
            save(self.path, self.cfg)
        except OSError:
            self.toast("Could not save settings. Check storage.")

    def toast(self, text):
        self.message = text
        self.expire = time.monotonic() + 3
        self.dirty = True

    def target(self, i):
        return (i, tuple(self.cfg["crops"].get(self.id(self.files[i]), ["fit"])))

    def want(self, i):
        self.goal = self.target(i)
        self.load()

    def neighbour(self, i, delta=1):
        for n in range(len(self.files)):
            i = (i + delta) % len(self.files)
            if i not in self.bad:
                return i
        return None

    def move(self, delta):
        i = self.neighbour(self.goal[0] if self.goal else self.index, delta)
        if i is not None and i != self.index:
            self.want(i)
        elif i == self.index:
            self.goal = None
        self.reset()

    def reset(self):
        self.deadline = time.monotonic() + self.cfg["interval"]
        self.hide = time.monotonic() + 5
        self.dirty = True

    def load(self):
        if self.job or self.empty:
            return
        key = self.goal
        if key is None:
            if self.panel == "crop" or self.old or self.index < 0:
                return
            i = self.neighbour(self.index)
            if i == self.index or i is None:
                return
            key = self.target(i)
        if self.ready and self.ready[0] == key:
            if self.goal:
                self.present(*self.ready)
            return
        self.ready = None
        i, crop = key
        self.job = (
            key,
            self.pool.submit(work, self.files[i], "render", *self.size, *crop),
        )

    def finish(self):
        key, future = self.job
        self.job = None
        try:
            data = future.result()
            if len(data) != self.size[0] * self.size[1] * 3:
                raise ValueError()
            surf = pg.image.frombuffer(data, self.size, "RGB").convert()
        except (ValueError, pg.error, MemoryError):
            i = key[0]
            if i != self.index:
                self.bad.add(i)
            if self.goal == key:
                self.goal = None
                nxt = self.neighbour(i)
                if nxt is not None and nxt != self.index:
                    self.goal = self.target(nxt)
            self.dirty = True
            return
        if self.goal == key:
            self.present(key, surf)
        elif self.goal is None:
            self.ready = (key, surf)

    def present(self, key, surf):
        i = key[0]
        self.old = self.current if self.index != i else None
        if self.old:
            self.old.set_alpha(None)
        self.current = surf
        self.index = i
        self.ready = self.goal = None
        self.fade = time.monotonic()
        self.changes += 1
        self.reset()

    def pair(self):
        if not self.receiver:
            o = self.opts
            try:
                self.receiver = Receiver(
                    self.inbox, self.incoming.put, o.bind, o.port, o.cert, o.key
                )
            except (OSError, ValueError, subprocess.SubprocessError):
                self.toast("Cannot pair. Check Wi-Fi, port and certificate.")
                return
        self.panel = "pair"

    def stop(self):
        if self.receiver:
            self.receiver.close()
        qr.cache_clear()
        self.receiver = None
        if self.panel == "pair":
            self.panel = ""
        self.reset()

    def crop(self):
        self.cfg["crops"][self.id()] = list(self.pos)
        self.want(self.index)

    def action(self, key):
        self.reset()
        self.message = ""
        c = self.cfg
        if key in ("play", "pause"):
            self.paused = not self.paused
        elif key in ("prev", "next"):
            self.move(1 if key == "next" else -1)
        elif key == "heart":
            if self.fav():
                c["favourites"].remove(self.id())
            else:
                c["favourites"].append(self.id())
            self.persist()
        elif key == "settings":
            self.panel = "settings"
        elif key == "add":
            self.pair()
        elif key == "allow" and self.receiver:
            self.receiver.approve()
        elif key == "stop":
            self.stop()
        elif key == "close":
            if (
                self.panel == "pair"
                and self.receiver
                and self.receiver.state != "paired"
            ):
                self.stop()
            self.panel = ""
            self.controls = False
        elif key == "crop":
            self.goal = None
            self.saved_crop = c["crops"].get(self.id())
            self.pos = list(self.saved_crop or [0.5, 0.5])
            self.panel = "crop"
            self.crop()
        elif key in ("fit", "cancel", "done"):
            if key == "cancel" and self.saved_crop:
                c["crops"][self.id()] = self.saved_crop
            elif key != "done":
                c["crops"].pop(self.id(), None)
            self.panel = ""
            self.controls = False
            self.want(self.index)
            self.persist()
        elif key == "quit":
            self.running = False
        elif key in ("clock", "quiet"):
            c[key] = not c[key]
            self.persist()
        elif key == "preview":
            self.panel = "preview"
            self.hide = time.monotonic() + 12
        elif key == "end":
            self.panel = "settings"
        elif key.endswith(("+", "-")):
            field = key[:-1]
            values = {
                "interval": [10, 30, 60, 300, 900, 3600],
                "level": [10, 25, 40, 60],
            }.get(field)
            d = 1 if key[-1] == "+" else -1
            if values:
                c[field] = values[(values.index(c[field]) + d) % len(values)]
            else:
                c[field] = (c[field] + 30 * d) % 1440
                if c["start"] == c["end"]:
                    c[field] = (c[field] + 30 * d) % 1440
            self.persist()

    def down(self, p):
        key = next((k for k, r in self.ui.hits.items() if r.collidepoint(p)), None)
        self.press = p, key
        self.drop_press = time.monotonic() + 15
        if self.panel == "crop":
            self.anchor = self.pos.copy()

    def drag(self, p):
        if (
            self.press
            and self.panel == "crop"
            and not self.press[1]
            and hasattr(self, "anchor")
        ):
            self.pos = [
                round(min(1, max(0, v - (end - start) * 1.6 / dim)), 3)
                for v, start, end, dim in zip(self.anchor, self.press[0], p, self.size)
            ]
            self.crop()

    def up(self, p):
        if not self.press:
            return
        start, key = self.press
        self.drag(p)
        self.press = None
        dx, dy = (v - u for u, v in zip(start, p))
        if key:
            if key in self.ui.hits and self.ui.hits[key].collidepoint(p):
                self.action(key)
        elif self.panel == "preview":
            self.action("end")
        elif (
            self.panel in ("settings", "pair") and p[0] < (self.ui.w - 424) * self.ui.k
        ):
            self.action("close")
        elif not self.panel:
            if abs(dx) > max(40, self.size[0] * 0.07) and abs(dx) > abs(dy):
                self.move(1 if dx < 0 else -1)
            elif abs(dx) + abs(dy) < 35 * self.ui.k:
                self.controls = not self.controls
                self.reset()

    def event(self, e):
        if e.type == pg.QUIT:
            self.running = False
        elif e.type == pg.WINDOWEXPOSED:
            self.dirty = True
        elif e.type == pg.KEYDOWN:
            if e.key == pg.K_ESCAPE:
                if self.panel:
                    self.action(
                        {"crop": "cancel", "preview": "end"}.get(self.panel, "close")
                    )
                else:
                    self.running = False
            elif not self.panel and self.current:
                k = {
                    pg.K_SPACE: "pause",
                    pg.K_LEFT: "prev",
                    pg.K_RIGHT: "next",
                    pg.K_h: "heart",
                    pg.K_c: "clock",
                    pg.K_s: "settings",
                    pg.K_a: "add",
                }.get(e.key)
                if k:
                    self.action(k)
        elif e.type in (pg.FINGERDOWN, pg.FINGERMOTION, pg.FINGERUP):
            pt = (round(e.x * self.size[0]), round(e.y * self.size[1]))
            {
                pg.FINGERDOWN: self.down,
                pg.FINGERMOTION: self.drag,
                pg.FINGERUP: self.up,
            }[e.type](pt)
        elif e.type in (
            pg.MOUSEBUTTONDOWN,
            pg.MOUSEBUTTONUP,
            pg.MOUSEMOTION,
        ) and not getattr(e, "touch", False):
            if e.type == pg.MOUSEMOTION:
                self.drag(e.pos)
            elif e.button == 1:
                (self.down if e.type == pg.MOUSEBUTTONDOWN else self.up)(e.pos)

    def update(self):
        now = time.monotonic()
        if self.message and now >= self.expire:
            self.toast("")
        if self.receiver:
            r = self.receiver
            if not r.live():
                self.stop()
            elif (r.state, int(r.until - now)) != self.last_rx:
                self.last_rx = r.state, int(r.until - now)
                if self.panel == "pair":
                    self.dirty = True
        if not self.incoming.empty() and self.panel not in (
            "settings",
            "crop",
            "preview",
        ):
            self.files.append(self.incoming.get())
            self.panel = ""
            self.controls = False
            self.press = None
            self.want(len(self.files) - 1)
        if self.panel == "preview" and now >= self.hide:
            self.action("end")
        if self.panel == "settings" and now >= self.hide + 55:
            self.action("close")
        if self.controls and not self.panel and now >= self.hide:
            self.controls = False
            self.dirty = True
        if self.job and self.job[1].done():
            self.finish()
        if self.press and now > self.drop_press:
            self.press = None
        if (
            self.current
            and not (
                self.panel or self.controls or self.paused or self.goal or self.press
            )
            and now >= self.deadline
        ):
            self.move(1)
        self.load()
        local = time.localtime()
        minute = local.tm_hour * 60 + local.tm_min
        if minute != self.clockminute or self.dirty:
            c = self.cfg
            night = c["quiet"] and active(minute, c["start"], c["end"])
            dim = night and not (self.panel or self.controls or not self.current)
            self.shade = self.light.apply(c["level"] if dim else 100)
            self.clockminute = minute
            self.dirty = True
        if self.old or self.dirty:
            if self.current:
                if self.old:
                    t = min(1, max(0, (now - self.fade) / 0.9))
                    if t >= 1:
                        self.old = None
                        self.current.set_alpha(None)
                    else:
                        self.screen.blit(self.old, (0, 0))
                        self.current.set_alpha(round(255 * t * t * (3 - 2 * t)))
                self.screen.blit(self.current, (0, 0))
            self.ui.draw(self)
            pg.display.flip()
            self.dirty = False

    def step(self):
        # Some SDL backends implement wait(timeout) as a 1 ms polling loop.
        # Sleep until the next animation frame or touch sample instead.
        time.sleep(0.04 if self.old else 0.05)
        for e in pg.event.get():
            self.event(e)
        self.update()

    def close(self):
        self.light.restore()
        self.stop()
        pg.display.set_allow_screensaver(self.saver)
        font.cache_clear()
        qr.cache_clear()
        glyph.cache_clear()
        pg.quit()
        if self.current:
            self.cfg["last"] = self.id()
            if self.panel == "crop":
                if self.saved_crop:
                    self.cfg["crops"][self.id()] = self.saved_crop
                else:
                    self.cfg["crops"].pop(self.id(), None)
            self.persist()
        self.pool.shutdown()
        self.lock.close()


def main():
    os.umask(0o077)
    frame = Frame(parse())
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, lambda *_: setattr(frame, "running", False))
    try:
        while frame.running:
            frame.step()
    finally:
        frame.close()


if __name__ == "__main__":
    main()
