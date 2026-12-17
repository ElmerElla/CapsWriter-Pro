import ctypes
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from core.client import keys
from core.client.audio.stream import AudioStreamManager
from core.client.output import result_processor as out
from core.client.overlay import Wave
from core.client.state import ClientState
from core.server.worker import speech


class StateTests(TestCase):
    def setUp(self):
        self.s = ClientState()
        self.s.begin(0)

    def test_short(self):
        self.assertEqual(self.s.release(0.299), "toggle")
        self.assertFalse(self.s.accept(self.s.task, "no", 0.5))

    def test_repeat_busy_duplicate(self):
        s = self.s
        task = s.task
        self.assertFalse(s.begin(0.2))
        self.assertEqual(s.release(0.300), "submit")
        self.assertFalse(s.begin(0.4))
        self.assertEqual(s.task, task)
        self.assertFalse(s.accept("other", "wrong", 0.5))
        self.assertTrue(s.accept(task, "ok", 0.6))
        self.assertFalse(s.accept(task, "duplicate", 0.7))

    def test_timeout_cancel(self):
        s = self.s
        task = s.task
        s.release(1)
        self.assertFalse(s.accept(task, "late", 16))
        s.reset()
        s.begin(17)
        s.release(18)
        self.assertFalse(s.accept(task, "late", 18.1))

    @patch.object(keys, "held_mask", return_value=0)
    def test_hook_repeat(self, held_mask):
        h = keys.Hooks.__new__(keys.Hooks)
        h.notify = Mock()
        from core.shortcut import Shortcut

        h.shortcut = Shortcut.parse("caps_lock")
        h.consumed = h.passed = h.down = False
        data = (ctypes.c_uint32 * 6)(20, 58, 0, 0)
        for msg in (256, 256, 257):
            self.assertEqual(h.keyboard(0, msg, ctypes.addressof(data)), 1)
        self.assertEqual([x.args[0] for x in h.notify.call_args_list], ["down", "up"])


class AudioTests(TestCase):
    def test_single_stream(self):
        a = AudioStreamManager.__new__(AudioStreamManager)
        block = np.full((2048, 1), 0.08, dtype="f")
        a.begin()
        a._audio_callback(block, len(block), None, None)
        blocks = a.end()
        block.fill(0)
        a._audio_callback(block, len(block), None, None)
        self.assertEqual(len(blocks), 1)
        self.assertGreater(blocks[0].mean(), 0.05)
        self.assertGreater(a.level[0], 0.5)

    def test_silence(self):
        self.assertFalse(speech(np.zeros(48000, dtype="f")))

    def test_wave(self):
        w = Wave()
        self.assertEqual(w.frame(0, 0, 0), [3] * 6)
        self.assertAlmostEqual(w.frame(0.045, 0, 0)[0], 9.5)
        self.assertEqual(w.frame(0.09, 0, 0)[0], 16)
        for i in range(1, 19):
            bars = w.frame(0.09 + i * 0.05, 0, 0)
        self.assertEqual(bars, [3] * 6)
        a = w.heights(2, 0.016, 1, 0)
        b = w.heights(2.1, 0.016, 1, 0.31)
        self.assertTrue(all(3 < y < x <= 16 for x, y in zip(a, b)))
        self.assertEqual(Wave(True).heights(0.09, 0.016, 0, 0), [3] * 6)


class OutputTests(TestCase):
    @patch.object(out, "user")
    @patch.object(out, "keys_busy", return_value=False)
    @patch.object(out.win32gui, "GetClassName", return_value="Chrome_WidgetWin_1")
    @patch.object(out, "foreground", return_value=(1, 2))
    def test_unicode_direct_no_clipboard(self, fg, name, busy, user):
        clip = Mock()
        text = "你好A🙂"
        user.SendInput.return_value = 10
        self.assertTrue(out.paste(((1, 2),), text, clip, lambda: True))
        clip.put.assert_not_called()
        n, events, size = user.SendInput.call_args.args
        self.assertEqual(n, 10)
        self.assertEqual([v.key.flags for v in events], [4, 6] * 5)
        self.assertEqual(
            bytes().join(v.key.scan.to_bytes(2, "little") for v in events[::2]),
            text.encode("utf-16-le"),
        )
        busy.return_value = True
        self.assertFalse(out.paste(((1, 2),), text, clip, lambda: True))
        self.assertTrue(clip.retryable)
        user.SendInput.assert_called_once()

    @patch.object(out, "cb")
    def test_fallback_protects_new_copy(self, cb):
        clip = out.Clipboard(1)
        cb.GetClipboardSequenceNumber.return_value = 11
        clip.mark()
        cb.GetClipboardSequenceNumber.return_value = 12
        self.assertFalse(clip.copy_result("听写"))
        cb.EmptyClipboard.assert_not_called()
        clip.mark()
        self.assertTrue(clip.copy_result("听写"))
        cb.SetClipboardText.assert_called_once_with("听写", cb.CF_UNICODETEXT)

    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.win32process, "GetWindowThreadProcessId", return_value=(7, 42))
    @patch.object(out.psutil, "Process")
    def test_feishu_editor_group(self, process, owner, fg):
        client = Mock()
        edit = client.GetFocusedElement.return_value
        edit.configure_mock(
            CurrentProcessId=42, CurrentIsPassword=False, CurrentIsEnabled=True,
            CurrentHasKeyboardFocus=True, CurrentControlType=50026,
            CurrentClassName="zone-container editor-kit-container innerdocbody notranslate chrome",
            CurrentNativeWindowHandle=None, CurrentAriaRole="group",
            CurrentAriaProperties="",
        )
        edit.GetRuntimeId.return_value = (42, 196736, 4, 7, 8, 210)
        edit.GetCurrentPropertyValueEx.return_value = object()
        for name in ("Feishu.exe", "Lark.exe"):
            process.return_value.name.return_value = name
            self.assertEqual(out.snapshot(client)[-1], "host-paste")
        original = out.snapshot(client)
        process.return_value.name.return_value = "Feishu.exe"
        with patch.object(edit, "CurrentClassName", "tiptap ProseMirror ProseMirror-focused"):
            edit.GetRuntimeId.return_value = (42, 199932, 4, 11, 5, 1179)
            agent = out.snapshot(client)
            self.assertEqual(agent[-1], "host-paste")
            self.assertNotEqual(agent, original)
            with patch.object(edit, "CurrentHasKeyboardFocus", False):
                self.assertIsNone(out.snapshot(client))
        with patch.object(edit, "CurrentClassName", "tiptap ProseMirror"):
            self.assertIsNone(out.snapshot(client))
        edit.GetRuntimeId.return_value = (42, 196736, 4, 7, 8, 211)
        self.assertNotEqual(original, out.snapshot(client))
        for field, value in (
            ("CurrentClassName", "zone-container"),
            ("CurrentIsPassword", True),
            ("CurrentIsEnabled", False),
            ("CurrentHasKeyboardFocus", False),
            ("CurrentNativeWindowHandle", 99),
            ("CurrentAriaProperties", "readonly=true"),
            ("CurrentControlType", 50033),
        ):
            with self.subTest(field=field), patch.object(edit, field, value):
                self.assertIsNone(out.snapshot(client))
        process.return_value.name.return_value = "chrome.exe"
        self.assertIsNone(out.snapshot(client))

    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.win32process, "GetWindowThreadProcessId", return_value=(7, 42))
    @patch.object(out.psutil, "Process")
    def test_chat_host(self, process, owner, fg):
        client = Mock()
        edit = client.GetFocusedElement.return_value
        edit.configure_mock(CurrentProcessId=42, CurrentIsPassword=False,
                            CurrentAriaProperties="", CurrentAriaRole="",
                            CurrentNativeWindowHandle=1)
        edit.GetRuntimeId.return_value = (42, 1)
        edit.GetCurrentPropertyValue.return_value = True
        edit.GetCurrentPropertyValueEx.return_value = object()
        for app, kind in [("Weixin.exe", 50032), ("QQ.exe", 50033), ("TIM.exe", 50025)]:
            process.return_value.name.return_value = app
            edit.CurrentControlType = kind
            self.assertEqual(out.snapshot(client), ((1, 2), 42, (42, 1), "host-paste"))
        process.return_value.name.return_value = "other.exe"
        self.assertIsNone(out.snapshot(client))
        self.assertIsNotNone(out.snapshot(client, "OTHER.exe"))
        process.return_value.name.return_value = "QQ.exe"
        edit.CurrentIsPassword = True
        self.assertIsNone(out.snapshot(client))
        edit.CurrentIsPassword = False
        edit.GetCurrentPropertyValueEx.return_value = True
        self.assertIsNone(out.snapshot(client))
        edit.GetCurrentPropertyValueEx.return_value = object()
        owner.return_value = (7, 43)
        self.assertIsNone(out.snapshot(client))

    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.psutil, "Process")
    def test_document_requires_editable_role(self, process, fg):
        process.return_value.name.return_value = "desktop.exe"
        client = Mock()
        edit = client.GetFocusedElement.return_value
        edit.CurrentIsPassword = False
        edit.CurrentAriaProperties = ""
        edit.CurrentControlType = 50030
        edit.CurrentAriaRole = "document"
        self.assertIsNone(out.snapshot(client))
        edit.CurrentAriaRole = "textbox"
        self.assertIsNotNone(out.snapshot(client))
        edit.CurrentAriaProperties = "readonly=true"
        self.assertIsNone(out.snapshot(client))

    @patch.object(out, "user")
    @patch.object(out, "cb")
    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.win32api, "GetAsyncKeyState", return_value=0)
    def test_copy_between_sequence_and_send(self, key, fg, cb, user):
        clip = out.Clipboard(1)
        clip.saved = []
        clip.seq = 10
        user.GetClipboardOwner.return_value = 1
        current = [1, 10]
        sent = []

        def read_then_copy():
            seq = current[1]
            if cb.OpenClipboard.call_count == cb.CloseClipboard.call_count:
                current[:] = [2, 11]
                user.GetClipboardOwner.return_value = 2
            return seq

        def send(*args):
            sent.append(tuple(current))
            return 4

        cb.GetClipboardSequenceNumber.side_effect = read_then_copy
        user.SendInput.side_effect = send
        self.assertTrue(out.commit_paste(((1, 2),), clip, lambda: True))
        self.assertEqual(sent, [(1, 10)])
        cb.CloseClipboard.assert_called_once()
        current[:] = [2, 11]
        clip.restore()
        cb.EmptyClipboard.assert_not_called()

    @patch.object(out, "user")
    @patch.object(out, "cb")
    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.win32api, "GetAsyncKeyState", return_value=0)
    def test_paste_clipboard_busy(self, key, fg, cb, user):
        clip = out.Clipboard(1)
        clip.saved = []
        clip.seq = 10
        user.GetClipboardOwner.return_value = 1
        cb.GetClipboardSequenceNumber.return_value = 10
        clip.owner = 0
        self.assertFalse(out.commit_paste(((1, 2),), clip, lambda: True))
        cb.OpenClipboard.assert_not_called()
        clip.owner = 1
        cb.error = OSError
        cb.OpenClipboard.side_effect = OSError()
        self.assertFalse(out.commit_paste(((1, 2),), clip, lambda: True))
        user.SendInput.assert_not_called()
        cb.CloseClipboard.assert_not_called()

    @patch.object(out, "user")
    @patch.object(out, "cb")
    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.win32api, "GetAsyncKeyState", return_value=0)
    def test_generated_clipboard_formats(self, key, fg, cb, user):
        clip = out.Clipboard(1)
        cb.EnumClipboardFormats.return_value = 0
        cb.GetClipboardSequenceNumber.side_effect = [10, 13, 13, 13]
        cb.GetClipboardData.return_value = "dictation"
        user.GetClipboardOwner.return_value = 1
        user.SendInput.return_value = 4
        clip.put("dictation")
        self.assertTrue(out.commit_paste(((1, 2),), clip, lambda: True))

    @patch.object(out, "user")
    @patch.object(out, "cb")
    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.win32api, "GetAsyncKeyState", return_value=0)
    def test_copy_on_close(self, key, fg, cb, user):
        clip = out.Clipboard(1)
        cb.EnumClipboardFormats.return_value = 0
        cb.GetClipboardSequenceNumber.return_value = 10

        def copy():
            cb.GetClipboardSequenceNumber.return_value = 11

        cb.CloseClipboard.side_effect = copy
        user.GetClipboardOwner.return_value = 1
        user.SendInput.return_value = 4
        clip.put("dictation")
        self.assertFalse(out.commit_paste(((1, 2),), clip, lambda: True))
        user.SendInput.assert_not_called()
        clip.restore()
        cb.EmptyClipboard.assert_called_once()

    @patch.object(out, "user")
    @patch.object(out, "cb")
    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.win32api, "GetAsyncKeyState", return_value=0)
    def test_paste_requires_owner(self, key, fg, cb, user):
        clip = out.Clipboard(1)
        cb.EnumClipboardFormats.return_value = 0
        cb.GetClipboardSequenceNumber.return_value = 10
        user.SendInput.return_value = 4
        clip.put("dictation")
        user.GetClipboardOwner.return_value = 2
        self.assertFalse(out.commit_paste(((1, 2),), clip, lambda: True))
        user.GetClipboardOwner.return_value = 1
        self.assertTrue(out.commit_paste(((1, 2),), clip, lambda: True))
        user.SendInput.assert_called_once()

    def test_text(self):
        self.assertEqual(out.clean("你好。"), "你好")
        self.assertEqual(out.clean("第一行\r\n第二行"), "第一行 第二行")
        self.assertEqual(out.clean("请检查刚才录入的内容。"), "请检查刚才录入的内容。")
        self.assertEqual(out.clean("。"), "")

    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.psutil, "Process")
    def test_reused_composer(self, process, fg):
        process.return_value.name.return_value = "ChatGPT.exe"
        client = Mock()
        edit = client.GetFocusedElement.return_value
        edit.CurrentControlType = 50004
        edit.CurrentIsPassword = False
        edit.CurrentClassName = "ProseMirror"
        edit.CurrentAriaProperties = ""
        walk = client.RawViewWalker
        parent = walk.GetParentElement.return_value
        parent.CurrentClassName = "thread-scroll-container"
        transcript = Mock(CurrentClassName="transcriptContent-abc")
        first = Mock(CurrentClassName="transcript")
        walk.GetFirstChildElement.side_effect = lambda node: (
            transcript if node == parent else first
        )
        first.GetRuntimeId.return_value = (1,)
        a = out.snapshot(client)
        first.GetRuntimeId.return_value = (2,)
        self.assertIsNotNone(a)
        self.assertNotEqual(a, out.snapshot(client))
        first.CurrentClassName = ""
        self.assertIsNone(out.snapshot(client))
        edit.CurrentIsPassword = True
        self.assertIsNone(out.snapshot(client))

    @patch.object(out, "foreground", return_value=(1, 3))
    def test_changed_target(self, fg):
        cb = Mock()
        self.assertFalse(out.paste(((1, 2),), "test", cb, lambda: True))
        cb.put.assert_not_called()

    @patch.object(out, "foreground", return_value=(1, 2))
    @patch.object(out.psutil, "Process")
    def test_home_editor_without_transcript(self, process, fg):
        process.return_value.name.return_value = "ChatGPT.exe"
        client = Mock()
        edit = client.GetFocusedElement.return_value
        edit.CurrentControlType = 50004
        edit.CurrentIsPassword = False
        edit.CurrentClassName = "ProseMirror ProseMirror-focused"
        edit.CurrentAriaProperties = ""
        edit.GetRuntimeId.return_value = (1,)
        surface = Mock(CurrentClassName="ComposerSurface-abc HomeDefaultSurface-xyz")
        surface.GetRuntimeId.return_value = (2,)
        body = Mock(CurrentClassName="relative")
        page = Mock(CurrentClassName="group/home-composer-layout relative")
        page.GetRuntimeId.return_value = (3,)
        client.RawViewWalker.GetParentElement.side_effect = {
            edit: surface,
            surface: body,
            body: page,
        }.get
        original = out.snapshot(client)
        self.assertEqual(original[3:], ("home", (2,), (3,)))
        self.assertEqual(original, out.snapshot(client))
        page.GetRuntimeId.return_value = (4,)
        self.assertNotEqual(original, out.snapshot(client))
        page.GetRuntimeId.return_value = (3,)
        surface.GetRuntimeId.return_value = (5,)
        self.assertNotEqual(original, out.snapshot(client))
        surface.CurrentClassName = "ComposerSurface-abc"
        self.assertIsNone(out.snapshot(client))
        surface.CurrentClassName = "HomeDefaultSurface-xyz"
        page.CurrentClassName = "other"
        self.assertIsNone(out.snapshot(client))
        page.CurrentClassName = "group/home-composer-layout"
        edit.CurrentHasKeyboardFocus = False
        self.assertIsNone(out.snapshot(client))
        edit.CurrentHasKeyboardFocus = True
        edit.CurrentIsPassword = True
        self.assertIsNone(out.snapshot(client))

    @patch.object(out, "cb")
    def test_new_copy_wins(self, cb):
        clip = out.Clipboard(1)
        clip.seq = 10
        clip.saved = [(13, b"old")]
        cb.GetClipboardSequenceNumber.return_value = 11
        clip.restore()
        cb.EmptyClipboard.assert_not_called()
