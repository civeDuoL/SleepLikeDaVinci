"""Follow new task_complete records in local Codex sessions while the window is open."""
import json
import socket
import sqlite3
import time
import threading
from contextlib import closing
from datetime import datetime
from pathlib import Path

import sld


def sessions():
    db = max(sld.CODEX.glob("state_*.sqlite"), key=lambda file: file.stat().st_mtime, default=None)
    if db is None:
        raise FileNotFoundError("Codex state unavailable")
    with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True, timeout=1)) as con:
        return con.execute("""
            SELECT id,cwd,rollout_path FROM threads WHERE archived=0
            AND coalesce(lower(source),'') NOT LIKE '%subagent%'
            AND rollout_path IS NOT NULL
        """).fetchall()


def local_address(host):
    """Query the outbound IPv4 route for this phone without sending a packet."""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
            sock.connect((sld.local_ip(host), sld.PORT))
            return sock.getsockname()[0]
    except (OSError, ValueError):
        return ""


class Watcher:
    def __init__(self):
        self.since = time.time()
        self.offsets = {}
        self.root = sld.normalize(str((sld.CODEX / "sessions").resolve())) + "\\"

    def poll(self):
        events = []
        for thread, cwd, raw in sessions():
            path = Path(raw)
            if path.suffix != ".jsonl" or not path.name.startswith("rollout-"):
                continue
            try:
                if not sld.normalize(str(path.resolve())).startswith(self.root):
                    continue
                stat = path.stat()
                if raw not in self.offsets and stat.st_mtime < self.since - 1:
                    self.offsets[raw] = stat.st_size
                    continue
                start = self.offsets.get(raw)
                if start == stat.st_size:
                    continue
                if start is None or start > stat.st_size:
                    start = max(0, stat.st_size - 4*1024*1024)
                with path.open("rb") as f:
                    f.seek(start)
                    while True:
                        line = f.readline()
                        if not line.endswith(b"\n"):
                            break
                        self.offsets[raw] = f.tell()
                        if b"task_complete" not in line[:256]:
                            continue
                        try:
                            record = json.loads(line)
                            payload = record["payload"]
                            if record["type"] != "event_msg" or payload.get("type") != "task_complete":
                                continue
                            stamp = datetime.fromisoformat(record["timestamp"].replace("Z", "+00:00")).timestamp()
                            turn = payload["turn_id"]
                            if not turn or stamp < max(self.since, time.time()-120):
                                continue
                            events.append(dict(hook_event_name="Stop", session_id=thread,
                                               cwd=cwd, turn_id=turn, completed_at=stamp))
                        except (KeyError, ValueError, TypeError, AttributeError):
                            continue
            except OSError:
                continue
        return events


class PhoneMonitor:
    def __init__(self):
        self.refresh = threading.Event()
        self.hidden = False
        self.paused = False
        self.next_search = 0

    def check(self, device):
        result = sld.reception(device)
        if result == "offline" and time.monotonic() >= self.next_search:
            self.next_search = time.monotonic()+30
            moved = sld.rediscover(device)
            if moved and moved != device:
                device = moved
                result = sld.reception(device)
        return device, result

    def run(self, stop, report):
        while not stop.is_set():
            self.refresh.clear()
            device = None
            try:
                device = sld.phone()
                if device and not self.paused:
                    sample = self.check(device)
                    if not stop.is_set() and not self.paused and not self.refresh.is_set():
                        report("phone", sample)
            except (ValueError, OSError, TypeError):
                if device and not self.paused:
                    report("phone", (device,"offline"))
            self.refresh.wait(6 if self.hidden else 4)


def run(stop, report, monitor=None):
    watcher = Watcher()
    if monitor:
        threading.Thread(target=monitor.run, args=(stop, report), daemon=True).start()
    pending = {}
    state = None
    while not stop.is_set():
        try:
            events = watcher.poll()
            if state != "active":
                state = "active"
                report(state, "")
            for event in events:
                if stop.is_set():
                    break
                result = sld.handle(event)
                if result:
                    report("notice", result)
                pending[event["turn_id"]] = event["completed_at"]
            for turn, stamp in list(pending.items()):
                if sld.delivery_receipt(turn):
                    report("completion", stamp)
                    del pending[turn]
                elif time.time()-stamp > 30:
                    del pending[turn]
        except (sqlite3.Error, OSError, ValueError) as exc:
            if state != "error":
                state = "error"
                report(state, "监听暂不可用，正在重试 · " + type(exc).__name__)
        stop.wait(2)
