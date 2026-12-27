"""Sample Linux RSS of the actual SDL app and its decoder children."""

import json
import os
import resource
import sys
import tempfile
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
from frame import Frame, parse


def rss(pid):
    try:
        return int(Path(f"/proc/{pid}/statm").read_text().split()[1]) * os.sysconf(
            "SC_PAGE_SIZE"
        )
    except (FileNotFoundError, ProcessLookupError):
        return 0


def samples(pid, stop, record):
    peak = 0
    while not stop.is_set():
        pids = set()
        for f in Path("/proc").glob("[0-9]*/stat"):
            try:
                if int(f.read_text().rsplit(")", 1)[1].split()[1]) == pid:
                    pids.add(f.parent.name)
            except (OSError, ValueError, IndexError):
                pass
        total = rss(pid) + sum(rss(p) for p in pids)
        peak = max(peak, total)
        stop.wait(0.05)
    record["sampled_tree_peak_MiB"] = round(peak / 1048576, 2)


def run(seconds, interval, size):
    result = {
        "size": size,
        "driver": os.environ["SDL_VIDEODRIVER"],
        "interval": interval,
    }
    with tempfile.TemporaryDirectory() as root:
        frame = Frame(parse(["--window", size, "--state", root]))
        frame.cfg["interval"] = interval
        stop = threading.Event()
        thread = threading.Thread(target=samples, args=(os.getpid(), stop, result))
        thread.start()
        start = time.monotonic()
        try:
            while time.monotonic() - start < seconds:
                frame.step()
            result.update(
                duration_s=round(time.monotonic() - start, 2),
                presentations=frame.changes,
                bad=len(frame.bad),
            )
            frame.paused = True
            while frame.old or frame.job:
                frame.step()
            stop.set()
            thread.join()
            result.update(
                main_peak_MiB=round(
                    resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024, 2
                ),
                child_peak_MiB=round(
                    resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss / 1024, 2
                ),
                idle_RSS_MiB=round(rss(os.getpid()) / 1048576, 2),
            )
            tm = time.monotonic()
            cpu = time.process_time()
            while time.monotonic() - tm < 15:
                frame.step()
            result.update(
                idle_s=round(time.monotonic() - tm, 2),
                idle_one_core_percent=round(
                    100 * (time.process_time() - cpu) / (time.monotonic() - tm), 3
                ),
            )
            print(json.dumps(result, indent=2))
            assert frame.changes >= max(2, 0.75 * seconds / interval) and not frame.bad
        finally:
            stop.set()
            thread.join()
            frame.close()


if __name__ == "__main__":
    run(
        float(sys.argv[1]) if len(sys.argv) > 1 else 180,
        float(sys.argv[2]) if len(sys.argv) > 2 else 2,
        sys.argv[3] if len(sys.argv) > 3 else "2048x1536",
    )
