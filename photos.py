"""Storage, schedule, and disposable image worker. No display or network dependencies."""

import hashlib
import json
import os
import re
import resource
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

MIB = 1 << 20
MAX_FILE = 24 * MIB
MAX_ALBUM = 5000
MAX_IMPORTS = 1000
FORMATS = {
    ".jpg": "JPEG",
    ".jpeg": "JPEG",
    ".png": "PNG",
    ".heif": "HEIF",
    ".heic": "HEIF",
}
DEFAULTS = {
    "clock": False,
    "interval": 60,
    "quiet": False,
    "start": 22 * 60,
    "end": 7 * 60,
    "level": 25,
    "favourites": [],
    "crops": {},
    "last": "",
}


def active(minute, start, end):
    return (minute - start) % 1440 < (end - start) % 1440


def hhmm(minute):
    return f"{minute // 60:02d}:{minute % 60:02d}"


class Light:
    """Only touch a user-specified, writable backlight. Otherwise shade in-app."""

    def __init__(self, path=None):
        self.path = path
        self.original = None
        self.value = None

    def apply(self, percent):
        if not self.path:
            return percent
        try:
            if percent == 100:
                self.restore()
                return 100
            if self.original is None:
                self.original = int(self.path.read_text().strip())
                if self.original <= 0:
                    self.original = None
                    return percent
            target = max(1, round(self.original * percent / 100))
            if target != self.value:
                self.path.write_text(str(target))
                self.value = target
            return 100
        except (ValueError, OSError):
            self.restore()
            return percent

    def restore(self):
        if self.original is not None:
            try:
                self.path.write_text(str(self.original))
            except OSError:
                print("Could not restore brightness to", self.original, file=sys.stderr)
                return
            self.original = self.value = None


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def save(path, data):
    tmp = path.with_suffix(".partial")
    try:
        with tmp.open("wb") as f:
            f.write(json.dumps(data).encode())
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
        sync_dir(path.parent)
    finally:
        tmp.unlink(missing_ok=True)


def settings(path):
    d = json.loads(json.dumps(DEFAULTS))
    try:
        stored = json.loads(path.read_text())
        if isinstance(stored, dict):
            for k, v in d.items():
                if type(stored.get(k)) is type(v):
                    d[k] = stored[k]
    except (OSError, ValueError):
        pass
    for k, choices in {
        "interval": [10, 30, 60, 300, 900, 3600],
        "level": [10, 25, 40, 60],
        "start": range(1440),
        "end": range(1440),
    }.items():
        if d[k] not in choices:
            d[k] = DEFAULTS[k]
    d["crops"] = {
        k: v
        for k, v in d["crops"].items()
        if type(v) == list
        and len(v) == 2
        and all(type(n) in (int, float) and 0 <= n <= 1 for n in v)
    }
    return d


def album(folder):
    result = []
    for f in folder.iterdir():
        if (
            f.suffix.lower() in FORMATS
            and not f.name.startswith(".")
            and not f.is_symlink()
            and f.is_file()
        ):
            result.append(f)
            if len(result) == MAX_ALBUM:
                break
    return sorted(result, key=lambda p: p.name.casefold())


def safe(name):
    return (
        bool(
            re.fullmatch(r"[\w][\w .()_-]{0,114}\.(?:jpe?g|png|heic|heif)", name, re.IGNORECASE)
        )
        and ".." not in name
    )


def work(path, *args):
    cmd = [sys.executable, str(Path(__file__).resolve()), str(path), *map(str, args)]
    try:
        return subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=30,
        ).stdout
    except (subprocess.SubprocessError, OSError) as e:
        raise ValueError("Image cannot be decoded within limits") from e


class Inbox:
    def __init__(self, path, quota=512 * MIB):
        self.path = path
        self.quota = quota
        path.mkdir(parents=True, exist_ok=True, mode=0o700)
        for p in path.glob(".pending-*"):
            if p.is_dir() and not p.is_symlink():
                shutil.rmtree(p)

    def files(self):
        return sorted(
            (
                d / "display.jpg"
                for d in self.path.iterdir()
                if re.fullmatch("[0-9a-f]{64}", d.name)
                and (d / "display.jpg").is_file()
            ),
            key=lambda p: p.stat().st_mtime_ns,
        )

    def receive(self, name, stream, size, commit):
        if not safe(name) or not 0 < size <= MAX_FILE:
            raise ValueError("Use a simple JPEG, PNG or HEIC filename under 24 MiB")
        if shutil.disk_usage(self.path).free < size + 32 * MIB:
            raise OSError("Storage low")
        tmp = Path(tempfile.mkdtemp(prefix=".pending-", dir=self.path))
        try:
            src = tmp / ("original" + Path(name).suffix.lower())
            digest = hashlib.sha256()
            with src.open("xb") as out:
                while size:
                    buf = stream.read(min(size, 65536))
                    if not buf:
                        raise ValueError("Incomplete file")
                    out.write(buf)
                    size -= len(buf)
                    digest.update(buf)
                out.flush()
                os.fsync(out.fileno())
            target = self.path / digest.hexdigest()
            if target.exists():
                return False
            work(src, "import")
            if not (tmp / "display.jpg").is_file():
                raise ValueError("Invalid photo")
            used = sum(f.stat().st_size for f in self.path.glob("*/*") if f.is_file())
            if used > self.quota or len(self.files()) >= MAX_IMPORTS:
                raise OSError("Inbox full")
            sync_dir(tmp)
            commit(tmp, target)
            sync_dir(self.path)
            return True
        finally:
            if tmp.exists():
                shutil.rmtree(tmp)


def decode(path, mode, *args):
    # Even native codec allocations are confined to a short-lived child.
    resource.setrlimit(resource.RLIMIT_AS, (448 * MIB, 448 * MIB))
    resource.setrlimit(resource.RLIMIT_CPU, (18, 20))
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    from PIL import Image, ImageOps

    fmt = FORMATS[path.suffix.lower()]
    if fmt == "HEIF":
        import pillow_heif

        pillow_heif.register_heif_opener(
            thumbnails=False, depth_images=False, decode_threads=1
        )
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    st = os.fstat(fd)
    if not stat.S_ISREG(st.st_mode) or not 0 < st.st_size <= MAX_FILE:
        raise ValueError()
    with os.fdopen(fd, "rb") as src, Image.open(src, formats=[fmt]) as im:
        w, h = im.size
        if max(w, h) > 16000 or w * h > (52_000_000 if fmt == "JPEG" else 16_000_000):
            raise ValueError()
        if getattr(im, "n_frames", 1) != 1:
            raise ValueError()
        if mode == "import":
            W, H = 2048, 1536
        else:
            W, H = map(int, args[:2])
        if fmt == "JPEG":
            if mode == "import" or args[2] == "fit":
                ratio = min(max(W, H) / max(w, h), 1)
            else:
                ratio = min(max(W, H) / min(w, h), 1)
            im.draft("RGB", (max(1, round(w * ratio)), max(1, round(h * ratio))))
        im.load()
        ImageOps.exif_transpose(im, in_place=True)
        if im.has_transparency_data:
            rgba = im.convert("RGBA")
            pic = Image.new("RGB", im.size, "#1b1918")
            pic.paste(rgba, mask=rgba.getchannel("A"))
        else:
            pic = im if im.mode == "RGB" else im.convert("RGB")
        pic.info.clear()
        if mode == "import":
            pic.thumbnail((2048, 2048), Image.Resampling.LANCZOS)
            with (path.parent / "display.jpg").open("xb") as f:
                pic.save(f, "JPEG", quality=93, subsampling=0)
                f.flush()
                os.fsync(f.fileno())
            return
        if args[2] == "fit":
            small = ImageOps.contain(pic, (W, H), Image.Resampling.LANCZOS)
            result = Image.new("RGB", (W, H), (26, 25, 24))
            result.paste(small, ((W - small.width) // 2, (H - small.height) // 2))
        else:
            result = ImageOps.fit(
                pic,
                (W, H),
                Image.Resampling.LANCZOS,
                centering=tuple(map(float, args[2:])),
            )
        sys.stdout.buffer.write(result.tobytes())


if __name__ == "__main__":
    decode(Path(sys.argv[1]), *sys.argv[2:])
