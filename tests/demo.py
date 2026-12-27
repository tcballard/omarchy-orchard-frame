"""Exercise both ends over TLS on loopback. All saved frames come from SDL or Chromium."""

import base64
import hashlib
import os
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import zxingcpp
from PIL import Image
from playwright.sync_api import sync_playwright

from frame import ROOT, Frame, parse, pg

out = Path(sys.argv[1] if len(sys.argv) > 1 else "captures")
out.mkdir(exist_ok=True, parents=True)


def capture(name):
    app.update()
    pg.image.save(app.screen, str(out / ("Orchard-" + name + ".png")))


def until(fn, timeout=15):
    limit = time.monotonic() + timeout
    while not fn():
        assert time.monotonic() < limit, (app.panel, app.bad, app.index, app.message)
        app.step()
    app.update()


def touch(x, y, to=None):
    for kind, pos in [(pg.FINGERDOWN, (x, y)), (pg.FINGERUP, to or (x, y))]:
        app.event(pg.event.Event(kind, x=pos[0] / app.size[0], y=pos[1] / app.size[1]))
    app.update()


def tap(key):
    touch(*app.ui.hits[key].center)


def settle(index):
    until(lambda: app.index == index and not app.old and not app.goal)


with tempfile.TemporaryDirectory() as td:
    t = Path(td)
    album = t / "Summer"
    album.mkdir()
    photos = sorted((ROOT / "examples/Summer").glob("*.png"))
    for f in (photos[0], photos[2]):
        shutil.copy(f, album)
    cert = t / "cert.pem"
    key = t / "key.pem"
    subprocess.run(
        [
            "openssl",
            "req",
            "-newkey",
            "ec",
            "-pkeyopt",
            "ec_paramgen_curve:prime256v1",
            "-nodes",
            "-x509",
            "-days",
            "1",
            "-subj",
            "/CN=Orchard Frame",
            "-addext",
            "subjectAltName=IP:127.0.0.1",
            "-keyout",
            str(key),
            "-out",
            str(cert),
        ],
        check=True,
        stderr=subprocess.DEVNULL,
    )
    pubkey = subprocess.check_output(
        ["openssl", "x509", "-in", str(cert), "-pubkey", "-noout"]
    )
    der = subprocess.check_output(
        ["openssl", "pkey", "-pubin", "-outform", "DER"], input=pubkey
    )
    pin = base64.b64encode(hashlib.sha256(der).digest()).decode()
    opts = parse(
        [
            str(album),
            "--state",
            td,
            "--bind",
            "127.0.0.1",
            "--port",
            "0",
            "--window",
            "2048x1536",
            "--cert",
            str(cert),
            "--key",
            str(key),
        ]
    )
    app = Frame(opts)
    try:
        settle(0)
        touch(300, 300)
        tap("settings")
        tap("clock")
        tap("quiet")
        tap("close")
        capture("Coast")
        touch(300, 300)
        tap("settings")
        capture("Settings")
        tap("preview")
        capture("Night")
        tap("end")
        tap("quiet")
        tap("close")
        touch(300, 300)
        tap("add")
        r = app.receiver
        assert r
        # Decode the actual on-screen pairing code, never persist it.
        screen = Image.frombytes("RGB", app.size, pg.image.tobytes(app.screen, "RGB"))
        qr = zxingcpp.read_barcode(screen)
        assert qr and qr.text == r.url
        print("PASS decoded QR from running display")
        with sync_playwright() as pw:
            browser = pw.chromium.launch(
                executable_path=os.getenv("CHROMIUM"),
                args=["--no-sandbox", "--ignore-certificate-errors-spki-list=" + pin],
            )
            page = browser.new_page(
                viewport={"width": 393, "height": 852},
                device_scale_factor=2,
                is_mobile=True,
                has_touch=True,
            )
            page.set_default_timeout(12000)
            page.goto(qr.text)
            page.wait_for_selector("#code:not(:empty)")
            until(lambda: r.state == "pending")
            assert page.locator("#code").inner_text().replace(" ", "") == r.code
            assert not page.locator("#send").is_visible()
            tap("allow")
            page.wait_for_selector("#choose")
            page.set_input_files("#pick", photos[1])
            page.locator("#preview").evaluate("image => image.decode()")
            page.screenshot(path=str(out / "Orchard-Phone.png"))
            page.locator("#submit").tap()
            page.get_by_text("Sent to the frame").wait_for()
            settle(2)
            capture("Lake")
            print("PASS matched approval, TLS upload, immediate presentation")
            page.set_input_files("#pick", photos[1])
            page.locator("#submit").tap()
            page.get_by_text("Already on the frame").wait_for()
            assert len(app.files) == 3
            touch(250, 200)
            tap("heart")
            capture("Controls")
            tap("add")
            tap("stop")
            assert not r.live()
            browser.close()
        assert app.receiver is None
        touch(300, 500, (1600, 500))
        settle(1)
        if app.controls:
            touch(400, 400)
        app.action("clock")
        app.update()
        capture("Portrait")
        touch(1600, 500, (300, 500))
        settle(2)
        print("PASS duplicate, revoke, offline back and forward")
    finally:
        app.close()
    app = Frame(opts)
    try:
        settle(2)
        assert app.receiver is None and app.fav()
        assert app.files[2].is_file()
        print("PASS offline restart, retained upload and favourite")
    finally:
        app.close()
