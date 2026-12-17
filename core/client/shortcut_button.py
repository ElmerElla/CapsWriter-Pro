import ctypes as c
from ctypes import wintypes as w

from PySide6.QtCore import QTimer, Signal
from PySide6.QtWidgets import QPushButton

from core.shortcut import MOD_BY_VK, MODS, NAMES, Shortcut
from . import keys


class ShortcutButton(QPushButton):
    feedback = Signal(str)

    def __init__(self):
        super().__init__()
        self.hook = None
        self.proc = keys.PROC(self.keyboard)
        self.timer = QTimer(self, singleShot=True, interval=10000)
        self.timer.timeout.connect(self.stop)
        self.clicked.connect(self.record)
        self.setValue("caps_lock")

    def setValue(self, value):
        self.shortcut = Shortcut.parse(value)
        self.stop()

    def value(self):
        return self.shortcut.name

    def record(self):
        if self.hook:
            self.stop()
            return
        if keys.held_mask():
            self.feedback.emit("请先松开修饰键，再点击录入")
            return
        self.pressed = set()
        self.candidate = None
        self.error = ""
        self.cancelled = False
        # Install ahead of the dictation hook so even the current binding
        # can be recorded without starting a session or firing another app.
        self.hook = keys.user.SetWindowsHookExW(13, self.proc, None, 0)
        if not self.hook:
            self.feedback.emit("无法开始录入，请重试")
            return
        self.timer.start()
        self.setText("请按单键或组合键 · Esc 取消")
        self.feedback.emit("可使用 Ctrl、Alt、Shift、Win 加一个主键，例如 Ctrl + F8")

    def stop(self):
        if self.hook:
            keys.user.UnhookWindowsHookEx(self.hook)
            self.hook = None
            self.timer.stop()
            self.feedback.emit("")
        self.setText(self.shortcut.label + "    ·    点击录入")

    def focusOutEvent(self, event):
        self.stop()
        super().focusOutEvent(event)

    def hideEvent(self, event):
        self.stop()
        super().hideEvent(event)

    def keyboard(self, n, msg, data):
        if n == 0 and self.hook and self.hasFocus() and self.isActiveWindow():
            vk, _, flags = c.cast(data, c.POINTER(w.DWORD))[:3]
            if not keys.synthetic(flags, data) and self.input_key(vk, msg in (256, 260)):
                return 1
        return keys.user.CallNextHookEx(None, n, msg, data)

    def input_key(self, vk, down):
        if not down:
            if vk not in self.pressed:
                return False
            self.pressed.remove(vk)
            if not self.pressed:
                self.complete()
            return True
        if vk in self.pressed:
            return True
        self.pressed.add(vk)
        if vk == 27:
            self.cancelled = True
        elif self.candidate:
            self.error = "请先按修饰键，再按一个主键"
        elif vk in MOD_BY_VK:
            self.setText(" + ".join(m.title() for m in self.modifiers()) + " + …")
        elif vk in NAMES:
            self.candidate = Shortcut(vk, sum(MODS[m] for m in self.modifiers()))
            self.setText(self.candidate.label + "    ·    松开完成")
        else:
            self.error = "不支持此按键，请换一个主键"
        return True

    def modifiers(self):
        held = {MOD_BY_VK.get(k) for k in self.pressed}
        return [m for m in MODS if m in held]

    def complete(self):
        self.stop()
        if self.cancelled:
            return
        if self.error or not self.candidate:
            self.feedback.emit(self.error or "修饰键需搭配一个主键，例如 Ctrl + K")
            return
        self.setValue(self.candidate.name)
        try:
            keys.check(self.shortcut)
        except ValueError as exc:
            self.feedback.emit(str(exc))
        else:
            self.feedback.emit("已录入 " + self.shortcut.label + "，保存后生效")
