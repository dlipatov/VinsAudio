"""Windows notification area and per-session instance control for VINS Audio."""

import ctypes as c
import os
import struct
from ctypes import wintypes as w

user = c.WinDLL("user32", use_last_error=True)
kernel = c.WinDLL("kernel32", use_last_error=True)
shell = c.WinDLL("shell32", use_last_error=True)
PTR = c.c_void_p
UINT_PTR = c.c_size_t
LRESULT = c.c_ssize_t
WNDPROC = c.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, UINT_PTR, LRESULT)
WM_TRAY = 0x8001


def api(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.argtypes = args
    fn.restype = result
    return fn


class WindowClass(c.Structure):
    _fields_ = [
        ("style", w.UINT),
        ("proc", WNDPROC),
        ("cls", c.c_int),
        ("wnd", c.c_int),
        ("instance", PTR),
        ("icon", PTR),
        ("cursor", PTR),
        ("brush", PTR),
        ("menu", w.LPCWSTR),
        ("name", w.LPCWSTR),
    ]


class IconData(c.Structure):
    _fields_ = [
        ("cbSize", w.DWORD),
        ("hWnd", w.HWND),
        ("uID", w.UINT),
        ("uFlags", w.UINT),
        ("uCallbackMessage", w.UINT),
        ("hIcon", PTR),
        ("szTip", c.c_wchar * 128),
        ("dwState", w.DWORD),
        ("dwStateMask", w.DWORD),
        ("szInfo", c.c_wchar * 256),
        ("uVersion", w.UINT),
        ("szInfoTitle", c.c_wchar * 64),
        ("dwInfoFlags", w.DWORD),
        ("guidItem", c.c_byte * 16),
        ("hBalloonIcon", PTR),
    ]


create_event = api(kernel, "CreateEventW", PTR, PTR, w.BOOL, w.BOOL, w.LPCWSTR)
signal = api(kernel, "SetEvent", w.BOOL, PTR)
wait = api(kernel, "WaitForSingleObject", w.DWORD, PTR, w.DWORD)
release = api(kernel, "CloseHandle", w.BOOL, PTR)
module = api(kernel, "GetModuleHandleW", PTR, w.LPCWSTR)
register = api(user, "RegisterClassW", w.ATOM, c.POINTER(WindowClass))
unregister = api(user, "UnregisterClassW", w.BOOL, w.LPCWSTR, PTR)
create = api(
    user,
    "CreateWindowExW",
    w.HWND,
    w.DWORD,
    w.LPCWSTR,
    w.LPCWSTR,
    w.DWORD,
    c.c_int,
    c.c_int,
    c.c_int,
    c.c_int,
    PTR,
    PTR,
    PTR,
    PTR,
)
destroy = api(user, "DestroyWindow", w.BOOL, w.HWND)
default = api(user, "DefWindowProcW", LRESULT, w.HWND, w.UINT, UINT_PTR, LRESULT)
msg_id = api(user, "RegisterWindowMessageW", w.UINT, w.LPCWSTR)
notify = api(shell, "Shell_NotifyIconW", w.BOOL, w.DWORD, c.POINTER(IconData))
make_icon = api(
    user,
    "CreateIconFromResourceEx",
    PTR,
    c.c_char_p,
    w.DWORD,
    w.BOOL,
    w.DWORD,
    c.c_int,
    c.c_int,
    w.UINT,
)
drop_icon = api(user, "DestroyIcon", w.BOOL, PTR)
foreground = api(user, "SetForegroundWindow", w.BOOL, w.HWND)
cursor = api(user, "GetCursorPos", w.BOOL, c.POINTER(w.POINT))
new_menu = api(user, "CreatePopupMenu", PTR)
add_item = api(user, "AppendMenuW", w.BOOL, PTR, w.UINT, UINT_PTR, w.LPCWSTR)
popup = api(user, "TrackPopupMenu", w.UINT, PTR, w.UINT, c.c_int, c.c_int, c.c_int, w.HWND, PTR)
destroy_menu = api(user, "DestroyMenu", w.BOOL, PTR)
post = api(user, "PostMessageW", w.BOOL, w.HWND, w.UINT, UINT_PTR, LRESULT)


class SingleInstance:
    def __init__(self, background):
        self.handle = create_event(None, False, False, r"Local\VinsAudio.Show.v1")
        err = c.get_last_error()
        if not self.handle:
            raise c.WinError(err)
        self.owner = err != 183
        if not self.owner and not background:
            signal(self.handle)

    def requested(self):
        return wait(self.handle, 0) == 0

    def close(self):
        release(self.handle)


def microphone(color):
    # 32-bit Windows icon with a white microphone and transparent corners.
    pixels = bytearray()
    for y in range(31, -1, -1):
        for x in range(32):
            a = x - 15.5
            edge = (a * a + (y - 15.5) ** 2) > 15**2
            capsule = a * a + (y - min(15, max(8, y))) ** 2 <= 3.8**2
            arc = y >= 14 and 6.2**2 <= a * a + (y - 14) ** 2 <= 8.6**2
            stand = (abs(a) < 1.6 and 21 <= y <= 26) or (abs(a) < 5 and 25 <= y <= 26)
            rgb = (255, 255, 255) if capsule or arc or stand else color
            pixels.extend((0, 0, 0, 0) if edge else (*rgb[::-1], 255))
    data = (
        struct.pack("<IiiHHIIiiII", 40, 32, 64, 1, 32, 0, len(pixels), 0, 0, 0, 0)
        + pixels
        + bytes(128)
    )
    handle = make_icon(data, len(data), True, 0x30000, 32, 32, 0)
    if not handle:
        raise c.WinError(c.get_last_error())
    return handle


class Tray:
    def __init__(self, on_action):
        self.actions = on_action
        self.visible = False
        self.running = False
        self.menu_open = False
        self.recreated = msg_id("TaskbarCreated")
        self.name = "VinsAudioTray." + str(os.getpid())
        self.proc = WNDPROC(self.dispatch)
        self.cls = WindowClass(proc=self.proc, instance=module(None), name=self.name)
        if not register(c.byref(self.cls)):
            raise c.WinError(c.get_last_error())
        self.hwnd = create(
            0, self.name, "VINS Audio.Tray", 0, 0, 0, 0, 0, None, None, self.cls.instance, None
        )
        if not self.hwnd:
            raise c.WinError(c.get_last_error())
        self.icons = {
            k: microphone(rgb)
            for k, rgb in {
                "direct": (230, 124, 10),
                "active": (0, 141, 96),
                "idle": (78, 93, 119),
                "starting": (25, 109, 200),
                "error": (194, 46, 54),
            }.items()
        }
        self.data = IconData(
            cbSize=c.sizeof(IconData), hWnd=self.hwnd, uID=1, uFlags=7, uCallbackMessage=WM_TRAY
        )
        self.state = None
        self.update("idle", "Остановлен", False)

    def update(self, state, tip, running):
        self.running = running
        if self.state == (state, tip) and self.visible:
            return
        self.state = (state, tip)
        self.data.hIcon = self.icons[state]
        self.data.szTip = ("VINS Audio — " + tip)[:127]
        self.restore()

    def restore(self):
        self.visible = bool(notify(1 if self.visible else 0, c.byref(self.data)))
        if not self.visible:
            self.visible = bool(notify(1, c.byref(self.data)))

    def dispatch(self, hwnd, msg, wp, lp):
        if msg == WM_TRAY:
            if lp == 0x202:
                self.actions("show")
            elif lp == 0x205 and not self.menu_open:
                self.menu_open = True
                try:
                    self.menu()
                finally:
                    self.menu_open = False
            return 0
        if msg == self.recreated and hasattr(self, "data"):
            self.visible = False
            self.restore()
            return 0
        if msg == 0x10:
            self.actions("exit")
            return 0
        return default(hwnd, msg, wp, lp)

    def menu(self):
        h = new_menu()
        try:
            add_item(h, 0, 1, "Открыть VINS Audio")
            add_item(h, 0, 2, "Остановить передачу" if self.running else "Запустить с моим голосом")
            add_item(h, 0x800, 0, None)
            add_item(h, 0, 3, "Выйти из VINS Audio")
            pos = w.POINT()
            cursor(c.byref(pos))
            foreground(self.hwnd)
            command = popup(h, 0x102, pos.x, pos.y, 0, self.hwnd, None)
            post(self.hwnd, 0, 0, 0)
            if command in (1, 2, 3):
                self.actions({1: "show", 2: "toggle", 3: "exit"}[command])
        finally:
            destroy_menu(h)

    def close(self):
        notify(2, c.byref(self.data))
        self.visible = False
        destroy(self.hwnd)
        unregister(self.name, self.cls.instance)
        for h in self.icons.values():
            drop_icon(h)
