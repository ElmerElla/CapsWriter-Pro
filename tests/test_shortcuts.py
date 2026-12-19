import ctypes
import os
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication

from core.client import keys
from core.client.app import App
from core.client.panel import Panel
from core.settings import Settings
from core.shortcut import Shortcut


class MappedButtonTests(TestCase):
    def setUp(self):
        self.h = h = keys.Hooks.__new__(keys.Hooks)
        h.shortcut = Shortcut.parse("ctrl+down")
        h.consumed = h.down = h.passed = h.active = False
        self.events = []

        def notify(kind, value):
            self.events.append(kind)
            h.active = kind != "cancel"

        h.notify = notify
        self.enterContext(patch.object(keys.user, "CallNextHookEx", return_value=0))
        self.enterContext(patch.object(keys, "held_mask", return_value=2))
        self.enterContext(
            patch.object(
                keys.win32api,
                "GetAsyncKeyState",
                side_effect=lambda vk: 0x8000 if vk == 162 else 0,
            )
        )
        self.assertEqual(self.key(40), 1)

    def key(self, vk, up=False, injected=False):
        data = (ctypes.c_uint32 * 6)(vk, 0, 128 * up + 16 * injected, 1000)
        return self.h.keyboard(0, 256 + up, ctypes.addressof(data))

    def side(self, delay=8, button=2, up=False):
        data = (ctypes.c_uint32 * 8)(0, 0, button << 16, 0, 1000 + delay)
        return self.h.mouse(
            0, keys.WM_XBUTTONUP if up else keys.WM_XBUTTONDOWN, ctypes.addressof(data)
        )

    def test_button_five_with_key_repeat_and_ctrl_first_release(self):
        self.assertEqual(self.side(), 1)
        for _ in range(5):
            self.key(162)
            self.assertEqual(self.key(40), 1)
        self.assertEqual(self.events, ["down"])
        self.key(162, up=True)
        self.assertEqual(self.key(40, up=True), 1)
        self.assertEqual(self.side(2500, up=True), 1)
        self.assertFalse(self.h.side_held)
        self.assertEqual(self.events, ["down", "up"])

    def test_key_only_mapping_arrow_first_release(self):
        self.key(162, injected=True)
        self.key(40, up=True)
        self.key(162, up=True)
        self.assertEqual(self.events, ["down", "up"])

    def test_button_release_before_arrow_does_not_end_hold_early(self):
        self.assertEqual(self.side(), 1)
        self.assertEqual(self.side(1500, up=True), 1)
        self.assertEqual(self.events, ["down"])
        self.key(40, up=True)
        self.key(162, up=True)
        self.assertEqual(self.side(1600), 0)
        self.assertEqual(self.events, ["down", "up", "cancel"])

    def test_other_shortcuts_do_not_capture_button_five(self):
        self.h.shortcut = Shortcut.parse("ctrl+k")
        self.assertEqual(self.side(), 0)
        self.assertEqual(self.events, ["down", "cancel"])

    def test_unrelated_click_or_new_key_still_cancels(self):
        for action in (
            lambda: self.side(button=1),
            lambda: self.side(delay=300),
            lambda: self.h.mouse(0, 513, 0),
            lambda: self.key(163),
            lambda: self.key(65),
            lambda: self.key(65, injected=True),
            lambda: self.key(27),
        ):
            self.events.clear()
            self.h.active = True
            action()
            self.assertEqual(self.events, ["cancel"])


class ShortcutTests(TestCase):
    def test_ordinary_launch_filters_injected_events(self):
        data = (ctypes.c_size_t * 3)(0, 0, 123456)
        with patch.object(keys, "_test_tag", None):
            self.assertTrue(keys.synthetic(16, data))
            self.assertFalse(keys.synthetic(0, data))
        with patch.object(keys, "_test_tag", "123456"):
            self.assertFalse(keys.synthetic(16, data))
            data[2] = 0
            self.assertTrue(keys.synthetic(16, data))
            data[2] = 0x43575052
            self.assertTrue(keys.synthetic(16, data))

    def test_roundtrip(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.json"
            for name in (
                "caps_lock",
                "scroll_lock",
                "f12",
                "a",
                "ctrl+shift+k",
                "alt+num1",
            ):
                shortcut = Shortcut.parse(name)
                self.assertEqual(shortcut.name, name)
                options = Settings(key=name, model=tmp)
                for f in (
                    "SenseVoice-Encoder.fp16.onnx",
                    "SenseVoice-CTC.fp16.onnx",
                    "tokenizer.bpe.model",
                ):
                    (Path(tmp) / f).write_bytes(b"fixture")
                options.save(path)
                self.assertEqual(Settings.load(path), options)
        for name in ("ctrl", "ctrl+ctrl+a", "a+b", "esc", "ctrl+"):
            with self.assertRaises(ValueError):
                Settings(key=name).validate(False)

    @patch.object(keys, "held_mask")
    def test_exact_match_repeat_and_release(self, mask):
        hook = keys.Hooks.__new__(keys.Hooks)
        hook.shortcut = Shortcut.parse("ctrl+k")
        hook.notify = Mock()
        hook.consumed = hook.down = hook.passed = False
        for mask.return_value in (0, 6):
            self.assertFalse(hook.handle(75, True, 0))
            self.assertFalse(hook.handle(75, False, 0))
        mask.return_value = 2
        self.assertTrue(hook.handle(75, True, 0))
        self.assertTrue(hook.handle(75, True, 0))
        self.assertFalse(hook.handle(163, False, 0))
        self.assertTrue(hook.handle(75, False, 0))
        self.assertEqual(
            [x.args[0] for x in hook.notify.call_args_list], ["down", "up"]
        )

    @patch("core.client.panel.devices", return_value={})
    def test_panel_conflict(self, devices):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            qt = QApplication.instance() or QApplication([])
        app = Mock(ready=False, service=None, options=Settings(), inflight=False)
        app.phase = app.note = ""
        app.serial = 0
        app.draft = None
        app.paused = app.closing = False
        app.busy.return_value = False
        app.conclude.side_effect = lambda message, result: panel.message(message)
        app.state.task = None
        app.state.held = False
        app.tray.icon.return_value = QIcon()
        app.status.text.return_value = "已暂停"
        app.apply_settings.side_effect = lambda options, **kw: App.apply_settings(
            app, options, **kw
        )
        panel = Panel(app)
        panel.show()
        qt.processEvents()
        self.addCleanup(panel.close)
        button = panel.controls["key"]

        def record(*codes):
            with patch.object(keys, "held_mask", return_value=0):
                button.click()
            self.assertTrue(button.hook)
            try:
                for vk in codes:
                    button.input_key(vk, True)
                for vk in reversed(codes):
                    button.input_key(vk, False)
            finally:
                if button.hook:
                    button.stop()

        record(114)
        record(27)
        self.assertEqual(panel.options().key, "f3")
        record(164, 9)
        self.assertIn("系统快捷键", panel.note.text())
        shortcut = Shortcut.parse("ctrl+shift+f23")
        if not keys.user.RegisterHotKey(None, 0x4711, shortcut.mask, shortcut.vk):
            self.skipTest("Test hotkey unavailable")
        try:
            record(162, 161, shortcut.vk)
            self.assertEqual(panel.options().key, shortcut.name)
            self.assertIn("冲突", panel.note.text())
            self.assertIn(shortcut.label, panel.note.text())
            with patch.object(Settings, "save") as save:
                panel.apply()
                save.assert_not_called()
                self.assertIn("冲突", panel.note.text())
        finally:
            keys.user.UnregisterHotKey(None, 0x4711)
        keys.check(shortcut)
