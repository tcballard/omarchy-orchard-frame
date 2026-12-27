import errno
import hashlib
import http.client
import io
import os
import ssl
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import pillow_heif
from PIL import Image

os.environ["SDL_VIDEODRIVER"] = "dummy"
from frame import Frame, parse
from photos import MAX_FILE, Inbox, Light, active, safe, save, settings, work
from receiver import Receiver, private


class Cases(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.album = self.base / "Album"
        self.album.mkdir()
        self.state = self.base / "state"
        self.inbox = Inbox(self.state / "inbox")
        self.photo = self.album / "one.jpg"
        photo = Image.new("RGB", (80, 40), "red")
        photo.paste("blue", (40, 0, 80, 40))
        exif = Image.Exif()
        exif[274] = 6
        exif[34853] = {1: "N", 2: (51, 2, 3)}
        photo.save(self.photo, exif=exif, quality=95)
        self.data = self.photo.read_bytes()

    def test_jpeg_exif_and_fit(self):
        img = Image.frombytes(
            "RGB", (80, 80), work(self.photo, "render", 80, 80, "fit")
        )
        self.assertGreater(img.getpixel((40, 10))[0], 230)
        self.assertGreater(img.getpixel((40, 70))[2], 230)
        self.assertEqual(img.getpixel((10, 40)), (26, 25, 24))

    def test_png_alpha_and_crop(self):
        path = self.album / "wide.png"
        pic = Image.new("RGBA", (120, 40), "yellow")
        pic.paste((0, 0, 0, 0), (80, 0, 120, 40))
        pic.save(path)
        self.assertEqual(work(path, "render", 40, 40, 0, 0)[:3], bytes([255, 255, 0]))
        self.assertEqual(work(path, "render", 40, 40, 1, 0)[:3], bytes([27, 25, 24]))

    def test_heic(self):
        pillow_heif.register_heif_opener()
        path = self.album / "small.heic"
        Image.new("RGB", (640, 480), "red").save(path, format="HEIF")
        self.assertEqual(len(work(path, "render", 320, 240, "fit")), 320 * 240 * 3)

    def test_bad_files(self):
        for name, data in [
            ("bad.jpg", b"bad"),
            ("bad.png", self.data),
            ("short.jpg", self.data[:100]),
        ]:
            with self.assertRaises(ValueError):
                self.inbox.receive(name, io.BytesIO(data), len(data), os.rename)
        self.assertEqual(self.inbox.files(), [])

    def test_bounds(self):
        for name in [
            "../photo.jpg",
            "a/b.jpg",
            "x.jpg.exe",
            "..jpg",
            "x%00.jpg",
            r"C:\a.jpg",
            ".hidden.jpg",
            "a\n.png",
        ]:
            self.assertFalse(safe(name))
        self.assertTrue(safe("IMG_0110 (1).HEIC"))
        with self.assertRaises(ValueError):
            self.inbox.receive("ok.jpg", io.BytesIO(), MAX_FILE + 1, os.rename)
        p = self.album / "big.png"
        Image.new("1", (4100, 4100)).save(p)
        with self.assertRaises(ValueError):
            work(p, "render", 320, 240, "fit")

    def test_no_gps_and_original_kept(self):
        self.assertTrue(
            self.inbox.receive(
                "one.jpg", io.BytesIO(self.data), len(self.data), os.rename
            )
        )
        self.assertFalse(
            self.inbox.receive(
                "copy.jpg", io.BytesIO(self.data), len(self.data), os.rename
            )
        )
        (f,) = self.inbox.files()
        self.assertEqual((f.parent / "original.jpg").read_bytes(), self.data)
        self.assertEqual(self.photo.read_bytes(), self.data)
        with Image.open(f) as im:
            self.assertEqual((im.size, len(im.getexif())), ((40, 80), 0))

    def test_quota_and_disk_full(self):
        self.inbox.quota = 1
        with self.assertRaises(OSError):
            self.inbox.receive(
                "one.jpg", io.BytesIO(self.data), len(self.data), os.rename
            )
        self.inbox.quota = 100000
        with (
            patch("photos.os.fsync", side_effect=OSError(errno.ENOSPC, "full")),
            self.assertRaises(OSError),
        ):
            self.inbox.receive(
                "one.jpg", io.BytesIO(self.data), len(self.data), os.rename
            )
        self.assertFalse(list(self.inbox.path.iterdir()))
        path = self.state / "settings.json"
        save(path, {"clock": True})
        with (
            patch("photos.os.replace", side_effect=OSError(errno.ENOSPC, "full")),
            self.assertRaises(OSError),
        ):
            save(path, {"clock": False})
        self.assertTrue(settings(path)["clock"])

    def test_interrupt(self):
        with self.assertRaises(ValueError):
            self.inbox.receive(
                "one.jpg", io.BytesIO(self.data), len(self.data) + 1, os.rename
            )
        d = self.inbox.path / ".pending-interrupted"
        d.mkdir()
        (d / "original.jpg").write_bytes(b"partial")
        Inbox(self.inbox.path)
        self.assertFalse(d.exists())
        self.assertTrue(self.photo.is_file())

    def test_quiet_schedule(self):
        self.assertEqual(
            [active(m, 1320, 420) for m in (1319, 1320, 0, 419, 420)],
            [False, True, True, True, False],
        )
        self.assertEqual(
            [active(m, 60, 120) for m in (0, 60, 119, 120)], [False, True, True, False]
        )
        self.assertFalse(active(0, 0, 0))

    def test_backlight(self):
        f = self.base / "brightness"
        f.write_text("240")
        light = Light(f)
        self.assertEqual(light.apply(25), 100)
        self.assertEqual(f.read_text(), "60")
        light.apply(10)
        self.assertEqual(f.read_text(), "24")
        light.restore()
        self.assertEqual(f.read_text(), "240")
        self.assertEqual(Light().apply(10), 10)
        self.assertEqual(Light(self.base / "missing").apply(25), 25)

    def app(self):
        f = Frame(
            parse([str(self.album), "--window", "800x600", "--state", str(self.state)])
        )
        self.addCleanup(f.close)
        return f

    def wait(self, f, condition):
        deadline = time.monotonic() + 10
        while not condition():
            self.assertLess(time.monotonic(), deadline)
            f.step()

    def test_last_good_and_autohide(self):
        (self.album / "two.jpg").write_bytes(b"broken")
        f = self.app()
        self.wait(f, lambda: f.current and f.bad)
        first = f.current
        f.move(1)
        self.assertIs(f.current, first)
        self.assertIsNone(f.receiver)
        f.down((100, 100))
        f.up((100, 100))
        f.update()
        self.assertIn("pause", f.ui.hits)
        f.action("pause")
        f.hide = 0
        f.update()
        self.assertTrue(f.paused and not f.controls)

    def test_crop_persistence(self):
        f = self.app()
        self.wait(f, lambda: f.current)
        f.action("crop")
        f.update()
        f.down((400, 300))
        f.up((400, 50))
        f.action("done")
        self.wait(f, lambda: not f.goal)
        self.assertEqual(settings(f.path)["crops"][f.id()], [0.5, 1])
        f.action("crop")
        f.action("fit")
        self.assertFalse(settings(f.path)["crops"])

    def test_empty(self):
        self.photo.unlink()
        f = self.app()
        f.update()
        self.assertIn("add", f.ui.hits)

    def test_network_scope(self):
        self.assertTrue(private("192.168.1.2"))
        self.assertFalse(private("0.0.0.0"))
        self.assertFalse(private("8.8.8.8"))
        with self.assertRaises(ValueError):
            Receiver(self.inbox, None, "0.0.0.0", 0)

    def test_permissions(self):
        received = []
        r = Receiver(self.inbox, received.append, "127.0.0.1", 0)
        self.addCleanup(r.close)

        # Pin this ephemeral local test certificate before sending a token.
        def call(url, auth="", method="POST", data=b"", name="one.jpg"):
            c = http.client.HTTPSConnection(
                r.ip,
                r.server.server_port,
                timeout=5,
                context=ssl._create_unverified_context(),
            )
            c.connect()
            try:
                self.assertEqual(
                    hashlib.sha256(c.sock.getpeercert(binary_form=True))
                    .hexdigest()
                    .upper(),
                    r.fingerprint,
                )
                c.request(
                    method,
                    url,
                    data,
                    {"Authorization": "Bearer " + auth, "X-Filename": name},
                )
                response = c.getresponse()
                return response.status, response.read().decode()
            finally:
                c.close()

        self.assertEqual(call("/gallery", method="GET")[0], 404)
        self.assertEqual(call("/pair", "wrong")[0], 403)
        status, pair = call("/pair", r.invite)
        self.assertEqual(status, 200)
        token, code = pair.split()
        self.assertEqual(code, r.code)
        self.assertEqual(call("/pair", r.invite)[0], 403)
        self.assertEqual(call("/photo", token, data=self.data)[0], 403)
        r.approve()
        self.assertEqual(call("/photo", "wrong", data=self.data)[0], 403)
        self.assertEqual(
            call("/photo", token, data=self.data, name="..%2Fx.jpg")[0], 422
        )
        self.assertEqual(call("/photo", token, data=self.data)[0], 201)
        self.assertEqual(call("/photo", token, data=self.data)[0], 200)
        self.assertEqual(call("/photo", token, method="GET")[0], 404)
        self.assertEqual(len(received), 1)
        r.close()
        self.assertFalse(r.valid("Bearer " + token))
        with self.assertRaises(PermissionError):
            r.commit(None, None)

    def test_timeout(self):
        r = Receiver(self.inbox, None, "127.0.0.1", 0)
        self.addCleanup(r.close)
        r.until = time.monotonic() - 1
        r.state = "pending"
        r.approve()
        self.assertFalse(r.live())
        self.assertNotEqual(r.state, "paired")

    def test_revoke_during_import(self):
        r = Receiver(self.inbox, None, "127.0.0.1", 0)
        self.addCleanup(r.close)
        r.state = "pending"
        r.approve()

        def late(tmp, dest):
            r.close()
            r.commit(tmp, dest)

        with self.assertRaises(PermissionError):
            self.inbox.receive("one.jpg", io.BytesIO(self.data), len(self.data), late)
        self.assertEqual(list(self.inbox.path.iterdir()), [])

    def test_live_schedule_with_simulated_clock(self):
        f = self.app()
        self.wait(f, lambda: f.current)
        f.cfg.update(quiet=True, level=25)
        for hour, minute, shade in [
            (21, 59, 100),
            (22, 0, 25),
            (6, 59, 25),
            (7, 0, 100),
        ]:
            with patch(
                "frame.time.localtime",
                return_value=time.struct_time(
                    (2026, 12, 27, hour, minute, 0, 6, 361, 0)
                ),
            ):
                f.update()
                self.assertEqual(f.shade, shade)

    def test_portrait_display(self):
        f = Frame(
            parse([str(self.album), "--window", "768x1024", "--state", str(self.state)])
        )
        self.addCleanup(f.close)
        self.wait(f, lambda: f.current)
        f.action("settings")
        f.update()
        for rect in f.ui.hits.values():
            self.assertTrue(f.screen.get_rect().contains(rect))
        self.assertIn("preview", f.ui.hits)
