"""Touch layout in logical points. Only draw when the display changes."""

import time
from datetime import datetime
from functools import lru_cache
from io import BytesIO
from pathlib import Path

import pygame as pg
import segno

from photos import hhmm

ASSETS = Path(__file__).parent / "assets"
WHITE = "#fffaf2"
SOFT = "#c6c4be"
PEACH = "#f9cfa4"
INK = "#1c1d1d"
RAISED = "#353636"
LINE = "#3c3d3c"
ICONS = {
    "heart": "M12 21C9 18 2 14 2 8A5.4 5.4 0 0 1 12 5A5.4 5.4 0 0 1 22 8C22 14 15 18 12 21Z",
    "prev": "M15.5 4L7.5 12L15.5 20",
    "next": "M8.5 4L16.5 12L8.5 20",
    "play": "M6 3L21 12L6 21Z",
    "pause": "M6 4H9V20H6ZM15 4H18V20H15Z",
    "crop": "M6 2V16Q6 18 8 18H22M2 6H16Q18 6 18 8V22",
    "add": "M20 13V18Q20 21 17 21H5Q2 21 2 18V6Q2 3 5 3H12M3 17L9 11L18 20M16 6H23M19.5 2.5V9.5M12 14L15 11L20 16",
    "settings": "M2 7H5M11 7H22M2 17H13M19 17H22M11 7a3 3 0 1 1 -6 0a3 3 0 1 1 6 0M19 17a3 3 0 1 1 -6 0a3 3 0 1 1 6 0",
    "close": "M5 5L19 19M5 19L19 5",
    "moon": "M20 16A9 9 0 0 1 8 4A9.1 9.1 0 1 0 20 16Z",
    "minus": "M6 12H18",
    "plus": "M6 12H18M12 6V18",
    "phone": "M8 2H16Q19 2 19 5V19Q19 22 16 22H8Q5 22 5 19V5Q5 2 8 2ZM10 18H14",
    "check": "M3 12L9 18L21 5",
}


@lru_cache(maxsize=40)
def glyph(name, size, color, solid):
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" width="{size}" height="{size}" viewBox="0 0 24 24"><path d="{ICONS[name]}" stroke="{color}" stroke-width="1.7" fill="{color if solid else "none"}" stroke-linecap="round" stroke-linejoin="round"/></svg>'
    return pg.image.load(BytesIO(svg.encode()), "icon.svg")


@lru_cache(maxsize=24)
def font(size, face):
    name = {
        "light": "OpenSans-Light",
        "regular": "DMSans_400Regular",
        "bold": "DMSans_700Bold",
    }[face]
    return pg.font.Font(str(ASSETS / (name + ".ttf")), size)


@lru_cache(maxsize=1)
def qr(url, side):
    out = BytesIO()
    code = segno.make(url, micro=False)
    code.save(out, kind="png", scale=max(1, side // code.symbol_size()[0]), border=4)
    out.seek(0)
    return pg.image.load(out, "qr.png").convert()


class UI:
    def __init__(self, screen):
        self.s = screen
        W, H = screen.get_size()
        self.k = min(W / 760, H / 700, max(W, H) / 1024)
        self.w, self.h = W / self.k, H / self.k
        self.hits = {}
        self.gradient = pg.Surface((W, round(H * 0.30)), pg.SRCALPHA)
        h = self.gradient.get_height()
        for i in range(h):
            self.gradient.fill((0, 0, 0, round(95 * (i / h) ** 1.5)), (0, i, W, 1))

    def pt(self, *values):
        return tuple(round(x * self.k) for x in values)

    def rect(self, x, y, w, h, color, r=0, outline=0):
        pg.draw.rect(
            self.s,
            color,
            self.pt(x, y, w, h),
            round(outline * self.k),
            border_radius=round(r * self.k),
        )

    def pill(self, x, y, w, h, color=INK):
        self.rect(x - w / 2, y - h / 2, w, h, color, h / 2)

    def label(
        self, text, x, y, size=17, color=WHITE, face="regular", align="left", spacing=0
    ):
        f = font(round(size * self.k), face)
        if spacing:
            parts = [f.render(c, True, color) for c in text]
            width = sum(p.get_width() for p in parts) + round(spacing * self.k) * (
                len(parts) - 1
            )
            surf = pg.Surface((width, f.get_height()), pg.SRCALPHA)
            offset = 0
            for p in parts:
                surf.blit(p, (offset, 0))
                offset += p.get_width() + round(spacing * self.k)
        else:
            surf = f.render(str(text), True, color)
        dest = surf.get_rect()
        setattr(
            dest,
            {"left": "midleft", "right": "midright", "center": "center"}[align],
            self.pt(x, y),
        )
        self.s.blit(surf, dest)

    def icon(self, name, x, y, size=23, color=WHITE, solid=False):
        img = glyph(name, round(size * self.k), color, solid)
        self.s.blit(img, img.get_rect(center=self.pt(x, y)))

    def hit(self, key, x, y, w=52, h=52):
        self.hits[key] = pg.Rect(self.pt(x - w / 2, y - h / 2, w, h))

    def button(self, key, text, x, y, w, primary=False):
        self.pill(x, y, w, 48, PEACH if primary else RAISED)
        self.label(text, x, y, 16, INK if primary else WHITE, "bold", "center")
        self.hit(key, x, y, w, 48)

    def shade(self, percent):
        if percent < 100:
            # Use a flat black surface with one per-surface alpha.
            if not hasattr(self, "black"):
                self.black = pg.Surface(self.s.get_size())
            self.black.set_alpha(round(255 * (100 - percent) / 100))
            self.s.blit(self.black, (0, 0))

    def draw(self, a):
        self.hits.clear()
        w, h = self.w, self.h
        cx = w / 2
        if not a.current:
            self.s.fill(INK)
            self.label("Orchard Frame", cx, h / 2 - 40, 34, WHITE, "regular", "center")
            self.label(
                "Add a photo from your phone" if a.empty else "Opening album…",
                cx,
                h / 2 + 7,
                18,
                SOFT,
                "regular",
                "center",
            )
            if a.empty:
                self.button("add", "Add photos", cx, h / 2 + 80, 166, True)
                self.button("quit", "Exit frame", cx, h / 2 + 144, 166)
        elif a.cfg["clock"] and not a.panel and not a.controls:
            now = datetime.now()
            self.s.blit(
                self.gradient, (0, self.s.get_height() - self.gradient.get_height())
            )
            self.label(now.strftime("%H:%M"), 37, h - 94, 72, WHITE, "light")
            date = now.strftime("%A  %d %B").replace("  0", "  ").upper()
            self.label(date, 43, h - 43, 14, WHITE, "bold", spacing=2.1)
        if a.panel == "preview":
            self.shade(a.cfg["level"])
            self.pill(cx, 61, 396, 54)
            self.icon("moon", cx - 168, 61, 22, PEACH)
            self.label(
                f"Quiet hours preview   ·   {a.cfg['level']}%",
                cx - 144,
                61,
                17,
                WHITE,
                "bold",
            )
            self.label("End", cx + 151, 61, 16, PEACH, "bold", "center")
            self.hit("end", cx, 61, 396, 54)
            return
        if not a.panel and not a.controls:
            self.shade(a.shade)
        if a.panel in ("settings", "pair"):
            self.hits.clear()
            self.shade(75)
            self.drawer(a)
        elif a.panel == "crop":
            self.pill(cx, 57, 332, 46)
            self.label(
                "Drag the photo to adjust the crop",
                cx,
                57,
                16,
                WHITE,
                "regular",
                "center",
            )
            self.pill(cx, h - 74, 402, 68)
            self.button("cancel", "Cancel", cx - 130, h - 74, 112)
            self.button("fit", "Fit photo", cx, h - 74, 122)
            self.button("done", "Done", cx + 130, h - 74, 112, True)
        elif a.controls and a.current:
            y = h - 71
            self.pill(cx, y, 512, 76)
            self.rect(cx - 256, y - 38, 512, 76, "#494844", 38, 1)
            for i, name in enumerate(
                [
                    "heart",
                    "crop",
                    "prev",
                    "play" if a.paused else "pause",
                    "next",
                    "add",
                    "settings",
                ]
            ):
                x = cx + (i - 3) * 69
                central = i == 3
                fav = name == "heart" and a.fav()
                if central:
                    self.pill(x, y, 54, 54, WHITE)
                self.icon(
                    name,
                    x,
                    y,
                    20 if central else 24,
                    INK if central else PEACH if fav else WHITE,
                    central or fav,
                )
                if name == "add" and a.receiver:
                    self.pill(x + 14, y - 13, 7, 7, PEACH)
                self.hit(name, x, y, 64, 68)
            for x in (cx - 103, cx + 103):
                self.rect(x, y - 13, 1.2, 26, LINE)
            self.pill(cx, y - 66, 90, 32)
            self.label(
                f"{a.index + 1}  /  {len(a.files)}",
                cx,
                y - 66,
                14,
                WHITE,
                "bold",
                "center",
            )
        if a.message:
            self.pill(cx, 55, 420, 48)
            self.label(a.message, cx, 55, 16, WHITE, "regular", "center")

    def drawer(self, a):
        w, h = self.w, self.h
        left = w - 424
        x = left + 32
        mid = left + 212
        right = w - 32
        y = (h - 660) / 2
        self.rect(left, 0, 424, h, INK)
        self.label(
            "Frame settings" if a.panel == "settings" else "Add photos",
            x,
            y + 29,
            29,
            WHITE,
            "bold",
        )
        self.pill(right - 16, y + 28, 38, 38, RAISED)
        self.icon("close", right - 16, y + 28, 19)
        self.hit("close", right - 16, y + 28)
        if a.panel == "pair":
            r = a.receiver
            seconds = max(0, int(r.until - time.monotonic()))
            if r.state == "waiting":
                self.label(
                    "Scan with your phone on the same Wi-Fi.", x, y + 86, 17, SOFT
                )
                img = qr(r.url, round(266 * self.k))
                self.rect(mid - 135, y + 129, 270, 270, "white", 18)
                self.s.blit(img, img.get_rect(center=self.pt(mid, y + 264)))
                self.label(
                    f"{r.ip}    ·    {seconds // 60}:{seconds % 60:02d} left",
                    mid,
                    y + 435,
                    17,
                    PEACH,
                    "bold",
                    "center",
                )
                self.label(
                    "Verify the certificate before sending.",
                    mid,
                    y + 484,
                    16,
                    SOFT,
                    "regular",
                    "center",
                )
                for i in range(2):
                    self.label(
                        r.fingerprint[32 * i : 32 * (i + 1)],
                        mid,
                        y + 519 + i * 22,
                        14,
                        SOFT,
                        "regular",
                        "center",
                    )
                self.button("stop", "Cancel pairing", mid, y + 621, 354)
            elif r.state == "pending":
                self.icon("phone", mid, y + 174, 54, PEACH)
                self.label(
                    "Allow this phone?", mid, y + 262, 26, WHITE, "bold", "center"
                )
                self.label(
                    "Check both screens show the same code.",
                    mid,
                    y + 305,
                    16,
                    SOFT,
                    "regular",
                    "center",
                )
                self.label(
                    r.code[:3] + " " + r.code[3:],
                    mid,
                    y + 375,
                    53,
                    PEACH,
                    "light",
                    "center",
                    3,
                )
                self.label(
                    "Upload only   ·   10 minutes",
                    mid,
                    y + 447,
                    17,
                    SOFT,
                    "regular",
                    "center",
                )
                self.button("stop", "Decline", mid - 94, y + 600, 166)
                self.button("allow", "Allow", mid + 94, y + 600, 166, True)
            else:
                self.icon("check", mid, y + 182, 58, PEACH)
                self.label("Phone connected", mid, y + 275, 26, WHITE, "bold", "center")
                self.label(
                    "Choose a photo on your phone.",
                    mid,
                    y + 322,
                    18,
                    SOFT,
                    "regular",
                    "center",
                )
                self.label(
                    f"Uploads close in {seconds // 60}:{seconds % 60:02d}",
                    mid,
                    y + 372,
                    17,
                    PEACH,
                    "regular",
                    "center",
                )
                self.button("close", "Back to photos", mid, y + 543, 354, True)
                self.button("stop", "Disconnect phone", mid, y + 609, 354)
            return
        c = a.cfg

        def heading(name, dy):
            self.label(name, x, y + dy, 13, PEACH, "bold", spacing=2)

        def switch(key, text, dy):
            self.label(text, x, y + dy, 18)
            self.pill(right - 24, y + dy, 48, 28, PEACH if c[key] else "#525250")
            self.pill(
                right - (14 if c[key] else 34), y + dy, 21, 21, INK if c[key] else WHITE
            )
            self.hit(key, mid, y + dy, 360, 52)

        def step(key, text, value, dy):
            self.label(text, x, y + dy, 18)
            self.label(value, right - 80, y + dy, 18, WHITE, "bold", "center")
            for sign, px in [("-", right - 142), ("+", right - 18)]:
                self.pill(px, y + dy, 36, 36, RAISED)
                self.icon("minus" if sign == "-" else "plus", px, y + dy, 18)
                self.hit(key + sign, px, y + dy, 51, 50)

        heading("SLIDESHOW", 94)
        switch("clock", "Show clock", 142)
        i = c["interval"]
        step(
            "interval", "Change photo", f"{i} sec" if i < 60 else f"{i // 60} min", 201
        )
        self.rect(x, y + 244, 360, 1, LINE)
        heading("QUIET HOURS", 283)
        switch("quiet", "Dim at night", 329)
        step("start", "From", hhmm(c["start"]), 384)
        step("end", "Until", hhmm(c["end"]), 438)
        step("level", "Brightness", str(c["level"]) + "%", 492)
        self.button("preview", "Preview quiet hours", mid, y + 562, 360)
        self.label("Exit frame", mid, y + 629, 16, SOFT, "regular", "center")
        self.hit("quit", mid, y + 629, 160, 48)
