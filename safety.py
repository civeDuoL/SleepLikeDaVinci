"""Fail-closed local checks. No file changes, keystrokes or forced app exits."""
from contextlib import closing
import ctypes as c
from ctypes import wintypes as w
import json
import os
from pathlib import Path
import sqlite3
import time

import sld


REASONS = {
    0: "已向 Windows 提交普通关机请求",
    1: "本次授权已取消或过期",
    2: "存在未关闭的工作窗口，请先保存并关闭",
    3: "Codex 还有任务在运行",
    4: "无法确认近期 Codex 任务状态",
    5: "无法确认工作窗口或其他用户的状态",
    6: "连接中断或手机未确认，已取消关机",
    7: "倒计时期间任务状态发生变化",
    8: "Windows 未接受关机请求",
    9: "发现可能仍有文档的应用，请先保存并退出",
    10: "电脑端未响应，已取消关机",
}


class Blocked(Exception):
    def __init__(self, reason, detail=""):
        self.reason = reason
        self.detail = detail
        super().__init__(REASONS[reason] + (" · " + detail if detail else ""))


def last_event(path, *, subagent=False, identify=False):
    """Read backwards, stop on a lifecycle boundary. Do not retain message content."""
    with path.open("rb") as stream:
        end = stream.seek(0, 2)
        if end == 0:
            raise Blocked(4)
        stream.seek(end-1)
        if stream.read(1) != b"\n":
            raise Blocked(4)
        partial = b""
        inspected = 0
        only_settings = True
        settings_seen = False
        while end:
            start = max(0, end-128*1024)
            stream.seek(start)
            data = stream.read(end-start)
            inspected += len(data)
            if len(data) != end-start or inspected > 32*1024*1024:
                raise Blocked(4)
            lines = (data+partial).split(b"\n")
            partial = lines.pop(0) if start else b""
            for line in reversed(lines):
                if not line.strip():
                    continue
                # A torn or unfamiliar new record must not be skipped to find an older completion.
                item = json.loads(line)
                if item["type"] != "event_msg":
                    if item["type"] == "turn_context":
                        if identify:
                            continue
                        raise Blocked(3)
                    if item["type"] not in ("response_item", "session_meta", "compacted",
                                             "token_usage_record", "world_state"):
                        raise Blocked(4)
                    continue
                typ = item["payload"]["type"]
                if typ in ("user_message", "turn_started"):
                    if identify and typ == "user_message":
                        continue
                    raise Blocked(3)
                if typ == "thread_settings_applied":
                    settings_seen = True
                else:
                    only_settings = False
                if typ in ("task_started", "task_complete", "turn_aborted"):
                    if identify:
                        return typ, item["payload"].get("turn_id")
                    return typ
            end = start
        # Codex pre-creates child contexts with settings but no started turn.
        if subagent and only_settings and settings_seen:
            return "unstarted"
    raise Blocked(4)


class TaskCheck:
    def __init__(self):
        self.cache = {}

    def check(self):
        try:
            result = {}
            base = sld.CODEX.resolve()
            db = max(base.glob("state_*.sqlite"), key=lambda p: p.stat().st_mtime)
            with closing(sqlite3.connect(db.as_uri()+"?mode=ro", uri=True, timeout=1)) as con:
                rows = con.execute("SELECT id, rollout_path, updated_at, archived, source FROM threads").fetchall()
            if not rows:
                raise Blocked(4)
            now = time.time()
            cutoff = now-sld.WEEK
            for thread, raw, updated, archived, source in rows:
                if not updated or updated > now+120:
                    raise Blocked(4)
                if archived and updated < cutoff:
                    continue
                if not raw:
                    if updated >= cutoff:
                        raise Blocked(4)
                    continue
                path = Path(raw)
                if (not path.is_absolute() or path.suffix != ".jsonl" or not path.name.startswith("rollout-")
                        or not any(sld.normalize(str(path)).startswith(sld.normalize(str(base/name))+"\\")
                                   for name in ("sessions", "archived_sessions"))):
                    raise Blocked(4)
                try:
                    info = path.stat()
                except FileNotFoundError:
                    if updated >= cutoff:
                        raise Blocked(4)
                    continue
                if updated < cutoff and info.st_mtime < cutoff:
                    continue
                signature = (str(path), info.st_size, info.st_mtime_ns, updated)
                if self.cache.get(thread) != signature:
                    if not any(sld.normalize(str(path.resolve())).startswith(sld.normalize(str(base/name))+"\\")
                               for name in ("sessions", "archived_sessions")):
                        raise Blocked(4)
                    if last_event(path, subagent="subagent" in str(source).lower()) == "task_started":
                        raise Blocked(3)
                    check = path.stat()
                    if (check.st_size, check.st_mtime_ns) != (info.st_size, info.st_mtime_ns):
                        raise Blocked(7)
                result[thread] = signature
            if not result:
                raise Blocked(4)
            self.cache = result
            return result
        except (OSError, ValueError, TypeError, AttributeError, KeyError, sqlite3.Error, OverflowError) as exc:
            raise Blocked(4) from exc


def _api(dll, name, result, *args):
    fn = getattr(dll, name)
    fn.argtypes = args
    fn.restype = result
    return fn


def other_users(kernel):
    class SessionInfo(c.Structure):
        _fields_ = [("id", w.DWORD), ("station", w.LPWSTR), ("state", c.c_int)]
    lib = c.WinDLL("wtsapi32", use_last_error=True)
    sessions = c.POINTER(SessionInfo)()
    total, current = w.DWORD(), w.DWORD()
    get_session = _api(kernel, "ProcessIdToSessionId", w.BOOL, w.DWORD, c.POINTER(w.DWORD))
    enum = _api(lib, "WTSEnumerateSessionsW", w.BOOL, w.HANDLE, w.DWORD, w.DWORD,
                c.POINTER(c.POINTER(SessionInfo)), c.POINTER(w.DWORD))
    query = _api(lib, "WTSQuerySessionInformationW", w.BOOL, w.HANDLE, w.DWORD, c.c_int,
                 c.POINTER(w.LPWSTR), c.POINTER(w.DWORD))
    release = _api(lib, "WTSFreeMemory", None, c.c_void_p)
    if (not get_session(os.getpid(), c.byref(current)) or
            not enum(None, 0, 1, c.byref(sessions), c.byref(total))):
        raise Blocked(5)
    try:
        for entry in sessions[:total.value]:
            if entry.id in (0, current.value) or entry.state == 6:  # services and listeners
                continue
            buf, size = w.LPWSTR(), w.DWORD()
            if not query(None, entry.id, 5, c.byref(buf), c.byref(size)):
                raise Blocked(5)
            try:
                if buf.value:
                    raise Blocked(5, "还有其他用户登录")
            finally:
                release(buf)
    finally:
        release(sessions)


# Conservatively catch common applications with hidden document windows or tray mode.
EDITORS = frozenset("""
    winword.exe excel.exe powerpnt.exe visio.exe onenote.exe
    notepad.exe notepad++.exe wordpad.exe soffice.bin soffice.exe code.exe cursor.exe
    devenv.exe photoshop.exe illustrator.exe acad.exe blender.exe unity.exe idea64.exe
    pycharm64.exe studio64.exe typora.exe obsidian.exe sublime_text.exe gimp.exe
""".split())


WPS_APPS = frozenset({"wps.exe", "et.exe", "wpp.exe"})


def wps_helper(kind, visible):
    """Only exempt known invisible helpers. Minimized document windows are visible."""
    if visible:
        return False
    return kind.startswith("QEventDispatcherWin32_Internal_Widget") or kind in {
        "IME", "MSCTFIME UI", "__#_ACCOUNTSDK WINIPC CHANNEL NAME_#__",
        "KAccountWnd_Kso_classname_qingSdk",
    }


def document_processes(kernel):
    class Process(c.Structure):
        _fields_ = [("size", w.DWORD), ("refs", w.DWORD), ("pid", w.DWORD),
                    ("heap", c.c_size_t), ("module", w.DWORD), ("threads", w.DWORD),
                    ("parent", w.DWORD), ("priority", w.LONG), ("flags", w.DWORD),
                    ("name", w.WCHAR*260)]
    snapshot = _api(kernel, "CreateToolhelp32Snapshot", w.HANDLE, w.DWORD, w.DWORD)
    first = _api(kernel, "Process32FirstW", w.BOOL, w.HANDLE, c.POINTER(Process))
    more = _api(kernel, "Process32NextW", w.BOOL, w.HANDLE, c.POINTER(Process))
    close = _api(kernel, "CloseHandle", w.BOOL, w.HANDLE)
    handle = snapshot(2, 0)
    if not handle or handle == c.c_void_p(-1).value:
        raise Blocked(5)
    try:
        wps, editors = set(), set()
        item = Process(size=c.sizeof(Process))
        if not first(handle, c.byref(item)):
            raise Blocked(5)
        while True:
            if item.name.lower() in WPS_APPS:
                wps.add(item.pid)
            if item.name.lower() in EDITORS:
                editors.add(item.name)
            if not more(handle, c.byref(item)):
                if c.get_last_error() != 18:  # ERROR_NO_MORE_FILES
                    raise Blocked(5)
                break
        return wps, editors
    finally:
        close(handle)


def window_allowed(image, kind, title, style=0, extended=0):
    image = sld.normalize(image)
    exe = sld.ntpath.basename(image)
    win = sld.normalize(os.environ.get("SystemRoot", r"C:\Windows"))
    # Exempt only the borderless, layered topmost SpeedBall tool overlay.
    # A normal or minimized application window remains a blocker.
    if (exe == "speedball.exe" and kind.startswith("HwndWrapper[SpeedBall.exe;;")
            and style & 0x80000000 and not style & 0x20C00000
            and extended & 0x80088 == 0x80088 and not extended & 0x40000):
        return True
    if image == win+"\\explorer.exe":
        return kind in {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW",
                        "NotifyIconOverflowWindow", "TopLevelWindowForOverflowXamlIsland",
                        "XamlExplorerHostIslandWindow", "tooltips_class32",
                        "DummyDWMListenerWindow", "ThumbnailDeviceHelperWnd", "EdgeUiInputTopWndClass"}
    if image.startswith(win+"\\system32\\") and kind == "NarratorHelperWindow" and not title:
        return True
    if image.startswith(win+"\\systemapps\\") and exe in {
            "shellexperiencehost.exe", "startmenuexperiencehost.exe", "textinputhost.exe",
            "searchhost.exe", "sihost.exe", "lockapp.exe"}:
        return True
    if image.startswith(win+"\\system32\\") and exe in {"applicationframehost.exe", "sihost.exe"}:
        return kind == "Shell_TrayWnd"
    if exe == "codex.exe" and "\\windowsapps\\openai.codex_" in image and kind == "Chrome_WidgetWin_1":
        return not title.strip().startswith(("*", "•", "●")) and "未保存" not in title
    return False


def open_windows(kernel, wps=()):
    user = c.WinDLL("user32", use_last_error=True)
    callback = c.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
    enum = _api(user, "EnumWindows", w.BOOL, callback, w.LPARAM)
    window_style = _api(user, "GetWindowLongW", w.LONG, w.HWND, c.c_int)
    visible = _api(user, "IsWindowVisible", w.BOOL, w.HWND)
    get_pid = _api(user, "GetWindowThreadProcessId", w.DWORD, w.HWND, c.POINTER(w.DWORD))
    classname = _api(user, "GetClassNameW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
    title = _api(user, "GetWindowTextW", c.c_int, w.HWND, w.LPWSTR, c.c_int)
    process = _api(kernel, "OpenProcess", w.HANDLE, w.DWORD, w.BOOL, w.DWORD)
    image = _api(kernel, "QueryFullProcessImageNameW", w.BOOL, w.HANDLE, w.DWORD,
                 w.LPWSTR, c.POINTER(w.DWORD))
    close = _api(kernel, "CloseHandle", w.BOOL, w.HANDLE)
    failures = []

    @callback
    def check(hwnd, unused):
        try:
            shown = bool(visible(hwnd))
            if not shown and not wps:
                return True
            pid = w.DWORD()
            if not get_pid(hwnd, c.byref(pid)):
                raise Blocked(5)
            if not shown and pid.value not in wps:
                return True
            if pid.value == os.getpid():
                return True
            kind, text = c.create_unicode_buffer(260), c.create_unicode_buffer(512)
            if not classname(hwnd, kind, len(kind)):
                raise Blocked(5)
            if pid.value in wps:
                if wps_helper(kind.value, shown):
                    return True
                raise Blocked(9, "WPS 窗口，请保存文档并关闭窗口")
            handle = process(0x1000, False, pid.value)
            if not handle:
                raise Blocked(5)
            try:
                buf = c.create_unicode_buffer(32768)
                length = w.DWORD(len(buf))
                if not image(handle, 0, buf, c.byref(length)):
                    raise Blocked(5)
                if sld.ntpath.basename(buf.value).lower() == "codex.exe":
                    if not title(hwnd, text, len(text)):
                        raise Blocked(5)
                if not window_allowed(buf.value, kind.value, text.value,
                                      window_style(hwnd, -16), window_style(hwnd, -20)):
                    name = sld.ntpath.basename(buf.value)
                    if name.lower() == "explorer.exe" and kind.value == "CabinetWClass":
                        name = "文件资源管理器窗口"
                    raise Blocked(2, name)
            finally:
                close(handle)
            return True
        except Exception as err:
            failures.append(err if isinstance(err, Blocked) else Blocked(5))
            return True

    if not enum(check, 0):
        raise Blocked(5)
    if any(err.reason == 5 for err in failures):
        raise Blocked(5)
    return {err.detail for err in failures}


def check_desktop():
    if os.name != "nt":
        raise Blocked(5)
    try:
        kernel = c.WinDLL("kernel32", use_last_error=True)
        other_users(kernel)
        wps, editors = document_processes(kernel)
        blockers = editors | open_windows(kernel, wps)
        if blockers:
            raise Blocked(9 if editors else 2, "、".join(sorted(blockers)))
    except (OSError, AttributeError, ValueError, c.ArgumentError) as exc:
        raise Blocked(5) from exc
