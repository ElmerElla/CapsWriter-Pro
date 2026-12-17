import ctypes as c
import os
import time
from ctypes import wintypes as w

import win32api

from core.shortcut import MOD_KEYS, MOD_BY_VK, MODS

user = c.windll.user32
PROC = c.WINFUNCTYPE(c.c_ssize_t, c.c_int, w.WPARAM, w.LPARAM)
user.SetWindowsHookExW.restype = w.HHOOK
user.CallNextHookEx.restype = c.c_ssize_t
user.CallNextHookEx.argtypes = [w.HHOOK, c.c_int, w.WPARAM, w.LPARAM]
user.UnhookWindowsHookEx.argtypes = [w.HHOOK]

# Only a separately launched smoke-test process accepts its own tagged
# SendInput events. Ignore ordinary synthetic input, including our replay.
_test_tag = os.environ.get("CAPSWRITER_TEST_KEY_TAG")


def synthetic(flags, data):
    if not flags & 16:
        return False
    extra = c.cast(data, c.POINTER(c.c_size_t))[2]
    return not extra or str(extra) != _test_tag


def held_mask():
    return sum(
        MODS[m]
        for m, pair in MOD_KEYS.items()
        if any(win32api.GetAsyncKeyState(k) & 0x8000 for k in pair)
    )


def toggle(shortcut):
    # Replay only while the original modifiers are still physically held.
    if held_mask() != shortcut.mask:
        return
    vk = shortcut.vk
    scan = win32api.MapVirtualKey(vk, 0)
    win32api.keybd_event(vk, scan, 0, 0)
    win32api.keybd_event(vk, scan, 2, 0)


CHANGE = c.WINFUNCTYPE(
    None, w.HANDLE, w.DWORD, w.HWND, w.LONG, w.LONG, w.DWORD, w.DWORD
)
user.SetWinEventHook.restype = w.HANDLE
user.UnhookWinEvent.argtypes = [w.HANDLE]
WM_XBUTTONDOWN, WM_XBUTTONUP = 0x020B, 0x020C
PAIR_WINDOW_MS = 50


class Hooks:
    side_held = False
    combo_stamp = None

    def __init__(self, notify, shortcut):
        self.shortcut = shortcut
        self.consumed = False
        self.passed = False
        self.notify = notify
        self.down = False
        self.active = False
        self.procs = [PROC(self.keyboard), PROC(self.mouse)]
        self.hooks = []
        self.focus_hooks = []
        self.changed = CHANGE(self.focus_changed)
        try:
            for kind, proc in zip((13, 14), self.procs):
                handle = user.SetWindowsHookExW(kind, proc, None, 0)
                if not handle:
                    raise c.WinError()
                self.hooks.append(handle)
            # Catch even a brief focus excursion between two UIA samples.
            for event in (3, 0x8005):
                handle = user.SetWinEventHook(event, event, None, self.changed, 0, 0, 0)
                if not handle:
                    raise c.WinError()
                self.focus_hooks.append(handle)
        except Exception:
            self.close()
            raise

    def focus_changed(self, hook, event, hwnd, obj, child, tid, stamp):
        if self.active:
            self.notify("cancel", "切换窗口" if event == 3 else "焦点变化")

    def keyboard(self, n, msg, data):
        if n == 0:
            vk, _, flags, stamp = c.cast(data, c.POINTER(w.DWORD))[:4]
            injected = synthetic(flags, data)
            down = msg in (256, 260)
            # A mapped button may repeat the modifier as well as the main
            # key. Only ignore repeats of the very same held modifier.
            if (
                down
                and self.down
                and MOD_BY_VK.get(vk) in self.shortcut.modifiers
                and win32api.GetAsyncKeyState(vk) & 0x8000
            ):
                return user.CallNextHookEx(None, n, msg, data)
            if (
                injected
                and self.active
                and vk != self.shortcut.vk
                and down
                and c.cast(data, c.POINTER(c.c_size_t))[2] != 0x43575052
            ):
                self.notify("cancel", "模拟按键")
            if not injected:
                if self.handle(vk, down, stamp):
                    return 1
                if down and self.active:
                    self.notify("cancel", "Esc" if vk == 27 else "其他按键")
                    if vk == 27:
                        return 1
        return user.CallNextHookEx(None, n, msg, data)

    def handle(self, vk, down, stamp):
        # Decide once per physical press. Never capture a repeat after a
        # modifier changed, or leak the tail of a swallowed press.
        if vk == self.shortcut.vk:
            if not down:
                self.passed = False
                if not self.consumed:
                    return False
                self.consumed = False
                if self.down:
                    self.emit_key(False, stamp)
                return True
            if self.consumed:
                return True
            if self.passed or held_mask() != self.shortcut.mask:
                self.passed = True
                return False
            self.consumed = True
            self.combo_stamp = stamp
            # With the main key suppressed, Windows would see a standalone
            # Alt/Win tap and open the menu on release. Mask it with an unused VK.
            if self.shortcut.mask & (MODS["alt"] | MODS["win"]):
                for flags in (0, 2):
                    win32api.keybd_event(0xE8, 0, flags, 0x43575052)
            self.emit_key(True, stamp)
            return True
        if not down and self.down and MOD_BY_VK.get(vk) in self.shortcut.modifiers:
            self.emit_key(False, stamp)
        return False

    def emit_key(self, down, stamp):
        self.down = down
        now = time.monotonic() - ((win32api.GetTickCount() - stamp) & 0xFFFFFFFF) / 1000
        self.notify("down" if down else "up", now)

    def paired_side_button(self, msg, data):
        # Some mice report both Ctrl+Down and XBUTTON2 for button 5.
        # Suppress only the paired click, including its navigation on up.
        _, _, button, flags, stamp = c.cast(data, c.POINTER(w.DWORD))[:5]
        if button >> 16 != 2 or flags & 1:
            return False
        if self.side_held:
            self.side_held = msg != WM_XBUTTONUP
            return True
        if (
            msg == WM_XBUTTONDOWN
            and self.down
            and self.shortcut.name == "ctrl+down"
            and self.combo_stamp is not None
            and ((stamp - self.combo_stamp) & 0xFFFFFFFF) <= PAIR_WINDOW_MS
        ):
            self.side_held = True
            return True
        return False

    def mouse(self, n, msg, data):
        if (
            n == 0
            and msg in (WM_XBUTTONDOWN, WM_XBUTTONUP)
            and data
            and self.paired_side_button(msg, data)
        ):
            return 1
        if n == 0 and self.active and msg in (513, 516, 519, WM_XBUTTONDOWN):
            self.notify("cancel", "鼠标侧键" if msg == WM_XBUTTONDOWN else "鼠标点击")
        return user.CallNextHookEx(None, n, msg, data)

    def close(self):
        for handle in self.hooks:
            user.UnhookWindowsHookEx(handle)
        self.hooks.clear()
        for handle in self.focus_hooks:
            user.UnhookWinEvent(handle)
        self.focus_hooks.clear()


def available(shortcut):
    if not user.RegisterHotKey(None, 0x4312, shortcut.mask, shortcut.vk):
        return False
    user.UnregisterHotKey(None, 0x4312)
    return True


def check(shortcut):
    if shortcut.name in {
        "alt+tab",
        "alt+shift+tab",
        "alt+f4",
        "ctrl+alt+delete",
        "win+l",
        "win+d",
        "win+e",
        "win+r",
        "win+tab",
        "win+space",
    }:
        raise ValueError(f"快捷键冲突 · {shortcut.label} 是系统快捷键，请换一组")
    if not available(shortcut):
        raise ValueError(
            f"快捷键冲突 · {shortcut.label} 已被占用或系统保留，请换键或释放占用"
        )
