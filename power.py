"""One-use, opt-in phone request. No listening socket, command text or persisted grant."""
import ctypes
import hmac
import math
from pathlib import Path
import secrets
import subprocess
import threading
import time

import safety
from safety import Blocked, REASONS
import sld


READY, COUNTDOWN, CLOSED, FINAL = range(4)
IDLE, REQUEST, CANCEL = range(3)
LIFETIME = 8*3600
AFTER_TASK = 20*60
COUNT_SECONDS = 60


def exchange(device, grant, state, seconds=0, reason=0):
    """Kind 5 is a poll with a fresh Windows nonce and domain-separated proofs both ways."""
    key = bytes.fromhex(device["code"])
    with sld.connect_phone(device) as conn:
        conn.settimeout(2)
        challenge = sld.read_exact(conn, 20)
        if challenge[:8] != b"SLD2SLD4":
            raise Blocked(6)
        command = bytes([5, 2])
        tag = hmac.digest(key, challenge + command, "sha256")
        body = grant + secrets.token_bytes(16) + bytes([state, seconds, reason])
        proof = hmac.digest(key, b"power1" + tag + body, "sha256")
        conn.sendall(command + tag + body + proof)
        reply = sld.read_exact(conn, 33)
        expected = hmac.digest(key, b"power2" + proof + reply[:1], "sha256")
        if not hmac.compare_digest(expected, reply[1:]) or reply[0] not in (IDLE, REQUEST, CANCEL):
            raise Blocked(6)
        return reply[0]


def shutdown():
    # Windows implies /f for any non-zero /t. The entire countdown is in SLD.
    folder = ctypes.create_unicode_buffer(32768)
    size = ctypes.windll.kernel32.GetSystemDirectoryW(folder, len(folder))
    if not 0 < size < len(folder):
        raise Blocked(8)
    try:
        subprocess.run([str(Path(folder.value)/"shutdown.exe"), "/s", "/t", "0"],
                       creationflags=subprocess.CREATE_NO_WINDOW, timeout=6, check=True)
    except (subprocess.SubprocessError, OSError) as exc:
        raise Blocked(8) from exc


class Session:
    def __init__(self, device, report):
        self.device = dict(device)
        self.report = report
        self.grant = secrets.token_bytes(16)
        self.code = self.grant[:3].hex().upper()
        self.armed = time.time()
        self.expires = time.monotonic() + LIFETIME
        self.until = 0
        self.stopped = threading.Event()
        self.checker = safety.TaskCheck()
        self.heartbeat = time.monotonic()
        self.contacted = False
        self.lock = threading.Lock()
        self.submitted = False

    def start(self):
        threading.Thread(target=self._run, name="sld-shutdown", daemon=True).start()

    def completed(self, stamp):
        if self.armed < stamp <= time.time() and time.time()-stamp <= 120:
            self.until = time.monotonic() + AFTER_TASK

    def cancel(self):
        with self.lock:
            if self.submitted:
                return False
            self.stopped.set()
            return True

    def _ensure(self):
        now = time.monotonic()
        if self.stopped.is_set() or now >= self.expires or (self.until and now >= self.until):
            raise Blocked(1)
        if now-self.heartbeat > 5:
            raise Blocked(10)
        current = sld.phone()
        if not current or not hmac.compare_digest(current["code"], self.device["code"]):
            raise Blocked(6)
        self.device = current

    def _poll(self, state, seconds=0):
        self._ensure()
        sent = time.monotonic()
        reply = exchange(self.device, self.grant, state, seconds)
        self.contacted = True
        self._ensure()
        if reply == CANCEL:
            raise Blocked(1)
        if time.monotonic()-sent > 3 or (state != READY and reply != REQUEST):
            raise Blocked(6)
        return reply

    def _check(self, baseline=None):
        self._ensure()
        safety.check_desktop()
        tasks = self.checker.check()
        if baseline is not None and baseline != tasks:
            raise Blocked(7)
        self._ensure()
        return tasks

    def _countdown(self):
        baseline = self._check()
        deadline = time.monotonic() + COUNT_SECONDS
        last = time.monotonic()
        next_full = last + 5
        while True:
            now = time.monotonic()
            if now-last > 6:
                raise Blocked(6)  # Machine slept or this process was suspended.
            left = math.ceil(deadline-now)
            if left <= 0:
                break
            last = now
            self.report(self, "countdown", f"手机请求关机   ·   {left} 秒后关机")
            self._poll(COUNTDOWN, left)
            if now >= next_full:
                self._check(baseline)
                next_full = now+5
            if self.stopped.wait(min(1, max(0, deadline-time.monotonic()))):
                raise Blocked(1)
        self._check(baseline)
        self._poll(FINAL)
        final = time.monotonic()
        self._check(baseline)
        with self.lock:
            self._ensure()
            if time.monotonic()-final > 2:
                raise Blocked(6)
            self.submitted = True
        shutdown()

    def _run(self):
        reason, message = 6, REASONS[6]
        try:
            safety.check_desktop()
            self.report(self, "armed", f"关机授权 {self.code}   ·   等待下一次任务完成")
            while not self.until:
                self._ensure()
                self.stopped.wait(0.5)
            self.report(self, "ready", f"授权 {self.code}   ·   手机可在 20 分钟内请求关机")
            while self._poll(READY) == IDLE:
                self.stopped.wait(3)
            self._countdown()
            reason, message = 0, REASONS[0]
        except Blocked as exc:
            reason, message = exc.reason, str(exc)
        except Exception:
            # Missing state, bad framing and network failures are all terminal.
            reason, message = 6, REASONS[6]
        finally:
            self.stopped.set()
            self.report(self, "end", message)
            if self.contacted:
                try:
                    exchange(self.device, self.grant, CLOSED, reason=reason)
                except Exception:
                    pass  # The phone invalidates the request on a short local timeout.
