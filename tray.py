"""Windows notification area icon. The Tk main loop pumps our hidden window's messages."""
import ctypes as c
from ctypes import wintypes as w
import os


def api(dll, name, result, *arguments):
    func = getattr(dll, name)
    func.restype = result
    func.argtypes = arguments
    return func


if os.name == "nt":
    user = c.WinDLL("user32", use_last_error=True)
    kernel = c.WinDLL("kernel32", use_last_error=True)
    shell = c.WinDLL("shell32", use_last_error=True)
    WndProc = c.WINFUNCTYPE(c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)

    class WindowClass(c.Structure):
        _fields_ = [
            ("style", w.UINT), ("proc", WndProc), ("class_extra", c.c_int),
            ("window_extra", c.c_int), ("instance", w.HINSTANCE), ("icon", w.HICON),
            ("cursor", w.HANDLE), ("background", w.HBRUSH), ("menu", w.LPCWSTR),
            ("name", w.LPCWSTR),
        ]

    class NotifyData(c.Structure):
        _fields_ = [
            ("size", w.DWORD), ("wnd", w.HWND), ("id", w.UINT), ("flags", w.UINT),
            ("message", w.UINT), ("icon", w.HICON), ("tip", w.WCHAR * 128),
            ("state", w.DWORD), ("state_mask", w.DWORD), ("info", w.WCHAR * 256),
            ("version", w.UINT), ("title", w.WCHAR * 64), ("info_flags", w.DWORD),
            ("guid", c.c_byte * 16), ("balloon_icon", w.HICON),
        ]

    instance = api(kernel, "GetModuleHandleW", w.HMODULE, w.LPCWSTR)(None)
    register = api(user, "RegisterClassW", w.ATOM, c.POINTER(WindowClass))
    unregister = api(user, "UnregisterClassW", w.BOOL, w.LPCWSTR, w.HINSTANCE)
    create = api(user, "CreateWindowExW", w.HWND, w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD,
                 c.c_int, c.c_int, c.c_int, c.c_int, w.HWND, w.HMENU, w.HINSTANCE, c.c_void_p)
    destroy = api(user, "DestroyWindow", w.BOOL, w.HWND)
    fallback = api(user, "DefWindowProcW", c.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
    taskbar = api(user, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)("TaskbarCreated")
    metric = api(user, "GetSystemMetrics", c.c_int, c.c_int)
    load_icon = api(user, "LoadImageW", w.HANDLE, w.HINSTANCE, w.LPCWSTR, w.UINT,
                    c.c_int, c.c_int, w.UINT)
    destroy_icon = api(user, "DestroyIcon", w.BOOL, w.HICON)
    notify = api(shell, "Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(NotifyData))
    cursor = api(user, "GetCursorPos", w.BOOL, c.POINTER(w.POINT))
    foreground = api(user, "SetForegroundWindow", w.BOOL, w.HWND)
    menu_new = api(user, "CreatePopupMenu", w.HMENU)
    menu_add = api(user, "AppendMenuW", w.BOOL, w.HMENU, w.UINT, c.c_size_t, w.LPCWSTR)
    menu_show = api(user, "TrackPopupMenu", w.UINT, w.HMENU, w.UINT, c.c_int, c.c_int,
                    c.c_int, w.HWND, c.c_void_p)
    menu_destroy = api(user, "DestroyMenu", w.BOOL, w.HMENU)
    post = api(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class Tray:
    CALLBACK = 0x8000 + 71

    def __init__(self, enqueue, icon, restore, confirm_exit):
        if os.name != "nt":
            raise OSError("Tray unavailable")
        self.enqueue, self.restore, self.confirm_exit = enqueue, restore, confirm_exit
        self.name = f"SLD.Tray.{os.getpid()}.{id(self)}"
        self.proc = WndProc(self._message)
        self.data = NotifyData(size=c.sizeof(NotifyData), id=1, flags=7,
                               message=self.CALLBACK, tip="Sleep Like DaVinci · 打开主窗口")
        self.registered = False
        self.visible = False
        try:
            self.data.icon = load_icon(None, str(icon), 1, metric(49) or 16, metric(50) or 16, 0x10)
            if not self.data.icon:
                raise c.WinError(c.get_last_error())
            cls = WindowClass(proc=self.proc, instance=instance, name=self.name)
            self.registered = bool(register(c.byref(cls)))
            if not self.registered:
                raise c.WinError(c.get_last_error())
            # An invisible top-level window also receives TaskbarCreated after Explorer restarts.
            self.data.wnd = create(0x80, self.name, None, 0, 0, 0, 0, 0, None, None, instance, None)
            if not self.data.wnd:
                raise c.WinError(c.get_last_error())
        except Exception:
            self.close()
            raise

    def show(self):
        if not self.visible:
            self.visible = bool(notify(0, c.byref(self.data)))
        return self.visible

    def hide(self):
        if self.visible:
            notify(2, c.byref(self.data))
            self.visible = False

    def close(self):
        self.hide()
        if self.data.wnd:
            destroy(self.data.wnd)
            self.data.wnd = None
        if self.registered:
            unregister(self.name, instance)
            self.registered = False
        if self.data.icon:
            destroy_icon(self.data.icon)
            self.data.icon = None

    def _message(self, hwnd, msg, wp, lp):
        # Native dispatch can run inside Tcl_DoOneEvent with the GIL released.
        # Re-entering Tk here (even after_idle) can abort CPython. Queue work only.
        if msg == taskbar and self.visible:
            self.visible = False
            if not self.show():
                self.enqueue(self.restore)
            return 0
        if msg == self.CALLBACK and self.visible:
            if lp in (0x202, 0x400, 0x401):  # WM_LBUTTONUP, NIN_SELECT, NIN_KEYSELECT
                self.enqueue(self.restore)
            elif lp in (0x205, 0x7b):
                self._menu(hwnd)
            return 0
        return fallback(hwnd, msg, wp, lp)

    def _menu(self, hwnd):
        point = w.POINT()
        if not cursor(c.byref(point)):
            return
        menu = menu_new()
        if not menu:
            return
        try:
            menu_add(menu, 0, 1, "打开主窗口")
            menu_add(menu, 0, 2, "退出…")
            foreground(hwnd)
            choice = menu_show(menu, 0x102, point.x, point.y, 0, hwnd, None)
            post(hwnd, 0, 0, 0)
            if choice:
                self.enqueue(self.restore if choice == 1 else self.confirm_exit)
        finally:
            menu_destroy(menu)
