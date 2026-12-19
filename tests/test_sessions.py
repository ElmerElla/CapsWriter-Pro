"""Same window, same editor, different conversations. Exercise real result dispatch."""

import time
from unittest import TestCase
from unittest.mock import Mock, patch

from core.client import keys
from core.client.app import App
from core.client.state import ClientState

A = ((1, 1), 42, (1,), (2,), (3,), (4,))
B = A[:-1] + ((5,),)


class SessionTests(TestCase):
    def setUp(self):
        x = self.x = App.__new__(App)
        x.ready = True
        x.state = ClientState()
        x.service = Mock()
        self.foreground = self.enterContext(
            patch("core.client.app.foreground", return_value=A[0])
        )
        from core.settings import Settings

        x.options = Settings()
        self.addCleanup(patch.stopall)
        patch(
            "core.client.app.psutil.Process"
        ).start().return_value.name.return_value = "ChatGPT.exe"
        x.overlay = Mock()
        x.timer = Mock()
        x.audio = Mock()
        x.show_status = Mock()
        x.hooks = keys.Hooks.__new__(keys.Hooks)
        x.hooks.active = True
        x.hooks.notify = x.key
        x.clip = Mock(saved=None, retryable=False)
        x.checks = Mock()
        x.pending = False
        x.inflight = True
        x.state.begin(time.monotonic() - 1)
        self.task = x.state.task
        x.state.release(time.monotonic())

        def stage(target, text, clip, valid, force):
            self.assertTrue(valid())
            clip.saved = []

        self.stage = patch("core.client.app.paste", side_effect=stage).start()
        self.send = patch("core.client.app.commit_paste", return_value=True).start()
        self.addCleanup(patch.stopall)

    def read(self, where):
        self.x.receive(self.task, "snapshot", where)

    def result(self):
        self.x.receive(self.x.service, "result", (self.task, "测试短句"))

    @patch("core.client.app.foreground", return_value=A[0])
    @patch.object(keys, "toggle")
    def test_delayed_short_release(self, toggle, fg):
        x = self.x
        x.shortcut = Mock()
        x.state.reset()
        x.inflight = False
        x.display = Mock(return_value=True)
        start = time.monotonic() - 0.31
        x.key("down", start)
        x.tick()
        self.assertEqual(x.state.phase, "listening")
        x.key("up", start + 0.299)
        x.audio.end.assert_called_once()
        self.assertFalse(x.hooks.active)
        self.assertIsNone(x.state.task)
        toggle.assert_called_once_with(x.shortcut)

    @patch("core.client.app.foreground", return_value=A[0])
    @patch.object(keys, "toggle")
    def test_busy_tap(self, toggle, fg):
        x = self.x
        x.shortcut = Mock()
        x.key("down", 1)
        x.key("up", 1.1)
        toggle.assert_called_once_with(x.shortcut)
        self.assertEqual(x.state.task, self.task)
        self.assertEqual(x.state.phase, "waiting")
        x.key("down", 2)
        x.key("up", 3)
        toggle.assert_called_once()
        x.audio.begin.assert_not_called()
        x.audio.end.assert_not_called()

    @patch("core.client.app.foreground", return_value=A[0])
    @patch.object(keys, "toggle")
    def test_busy_tap_across_finish(self, toggle, fg):
        x = self.x
        x.shortcut = Mock()
        x.key("down", 1)
        x.finish()
        x.key("up", 1.1)
        toggle.assert_called_once_with(x.shortcut)
        x.audio.begin.assert_not_called()

    def test_switch_during_asr(self):
        self.x.check()
        self.read(B)
        self.x.checks.put.assert_not_called()
        self.x.hooks.focus_changed(1, 3, 1, 0, 0, 1, 1)
        self.result()
        self.read(B)
        self.read(A)
        self.stage.assert_not_called()
        self.send.assert_not_called()
        self.assertIsNone(self.x.state.task)

    def test_chat_paste_rechecks_window(self):
        host = (A[0], 42, (42, 1), "host-paste")
        self.result()
        self.read(host)
        self.read(host)
        self.assertTrue(self.stage.call_args.args[-1])
        self.read(((9, 9), *host[1:]))
        self.send.assert_not_called()

    def test_switch_before_stage(self):
        self.result()
        self.read(A)
        self.read(B)
        self.stage.assert_not_called()
        self.send.assert_not_called()

    def test_switch_after_stage(self):
        self.result()
        self.read(A)
        self.read(A)
        self.stage.assert_called_once()
        self.read(B)
        self.send.assert_not_called()
        self.assertEqual(self.x.restore_at, 0)

    def test_away_and_back_between_polls(self):
        self.result()
        self.read(A)
        self.read(A)
        self.x.hooks.focus_changed(1, 0x8005, 1, 0, 0, 1, 1)
        self.read(A)
        self.send.assert_not_called()

    def test_missing_target(self):
        self.result()
        self.x.target_until = 0
        self.read(None)
        self.send.assert_not_called()
        self.stage.assert_not_called()
        self.x.clip.copy_result.assert_called_once_with("测试短句")
        self.x.show_status.assert_called_with("未写入，已复制到剪贴板")

    def test_transient_missing_target(self):
        self.result()
        self.read(None)
        self.x.retry_at = 0
        self.x.tick()
        for _ in range(3):
            self.read(A)
        self.send.assert_called_once()
        self.x.clip.copy_result.assert_not_called()

    def test_write_failure_copies_once(self):
        self.result()
        self.stage.side_effect = None
        self.stage.return_value = False
        self.read(A)
        self.read(A)
        self.read(A)
        self.x.clip.copy_result.assert_called_once_with("测试短句")
        self.assertIsNone(self.x.state.task)

    def test_held_key_retries_without_copy(self):
        self.result()
        self.stage.side_effect = [False, True]
        self.x.clip.retryable = True
        self.read(A)
        self.read(A)
        self.x.retry_at = 0
        self.x.tick()
        self.read(A)
        self.assertEqual(self.stage.call_count, 2)
        self.x.clip.copy_result.assert_not_called()
        self.assertIsNone(self.x.state.task)

    @patch("core.client.app.background")
    def test_select_input_only_after_asr(self, background):
        x = self.x
        x.state.reset()
        x.inflight = False
        x.display = Mock()
        self.foreground.return_value = None
        x.key("down", time.monotonic() - 1)
        self.task = x.state.task
        x.key("cancel", "鼠标点击")
        x.tick()
        self.assertEqual(x.state.phase, "listening")
        self.foreground.return_value = (7, 8)
        x.hooks.focus_changed(1, 3, 7, 0, 0, 1, 1)
        x.key("up", time.monotonic())
        background.assert_called_once()
        self.foreground.return_value = A[0]
        x.key("cancel", "其他按键")
        x.hooks.focus_changed(1, 0x8005, 1, 0, 0, 1, 1)
        x.tick()
        x.checks.put.assert_not_called()
        self.assertEqual(x.state.phase, "waiting")
        self.result()
        for _ in range(3):
            self.read(B)
        self.assertEqual(self.stage.call_args.args[0], B)
        self.assertEqual(self.send.call_args.args[0], B)
        self.send.assert_called_once()

    def test_escape_before_result(self):
        self.x.key("cancel", "Esc")
        self.result()
        self.read(A)
        self.stage.assert_not_called()
        self.assertIsNone(self.x.state.task)

    def test_changed_window_at_commit(self):
        self.result()
        self.read(A)
        self.foreground.return_value = (4, 5)
        self.x.tick()
        self.read(A)
        self.stage.assert_not_called()
        self.assertIsNone(self.x.state.task)

    def test_old_sample_cannot_confirm_paste(self):
        self.x.check()
        self.result()
        self.read(A)
        self.stage.assert_not_called()
        self.x.check()
        self.read(A)
        self.send.assert_not_called()
        self.read(A)
        self.result()
        self.read(A)
        self.send.assert_called_once()

    def test_timeout_after_staging(self):
        x = self.x
        self.result()
        self.read(A)
        self.read(A)
        x.state.released -= 15
        x.tick()
        self.read(A)
        x.tick()
        x.clip.restore.assert_called_once()
        x.clip.copy_result.assert_not_called()
        self.send.assert_not_called()
        self.assertIsNone(x.state.task)

    def test_expired_snapshot(self):
        self.result()
        self.x.state.released -= 15
        self.read(A)
        self.read(A)
        self.stage.assert_not_called()
        self.x.clip.copy_result.assert_not_called()
        self.assertIsNone(self.x.state.task)

    def test_busy_clipboard_retry_cannot_pass_deadline(self):
        x = self.x
        x.clip.copy_result.side_effect = [OSError("busy"), True]
        self.result()
        x.target_until = 0
        self.read(None)
        self.assertEqual(x.state.phase, "copying")
        x.retry_at = 0
        x.state.released -= 15
        x.tick()
        x.clip.copy_result.assert_called_once()
        x.show_status.assert_called_with("写入超时")
        self.assertIsNone(x.state.task)

    def test_poll_until_clipboard_restored_and_restart_on_press(self):
        x = self.x
        self.result()
        for _ in range(3):
            self.read(A)
        self.send.assert_called_once()
        x.tick()
        x.timer.stop.assert_not_called()
        x.restore_at = 0
        x.clip.restore.side_effect = lambda: setattr(x.clip, "saved", None)
        x.tick()
        x.timer.stop.assert_called_once()
        x.key("down", time.monotonic())
        x.timer.start.assert_called_once()

    @patch("core.client.app.background")
    def test_restart_after_escape(self, background):
        x = self.x
        x.failed = Mock()
        x.key("cancel", "Esc")
        x.key("down", time.monotonic() - 1)
        x.audio.begin.assert_called_once()
        x.key("up", time.monotonic())
        new = x.state.task
        background.assert_called_once()
        self.result()
        x.receive(x.service, "bad_text", self.task)
        x.receive(x.service, "failed", self.task)
        x.failed.assert_not_called()
        self.assertTrue(x.inflight)
        self.assertEqual(x.state.phase, "waiting")
        x.receive(x.service, "result", (new, "new"))
        self.assertEqual(x.state.result, "new")
        self.assertFalse(x.inflight)

    def test_serialized_exchange_skips_cancelled_queue(self):
        import threading

        client = Mock(state=self.x.state, service=self.x.service)
        service = client.service
        service.request_lock = threading.Lock()
        held = []

        def exchange(task, *, deadline):
            held.append(service.request_lock.locked())
            client.state.reset()
            return "late"

        service.transcribe.side_effect = exchange
        App.request(client, service, self.task)
        App.request(client, service, self.task)
        self.assertEqual(held, [True])
        self.assertFalse(service.request_lock.locked())
        client.event.emit.assert_not_called()

    @patch("core.client.app.process", side_effect=lambda text, options: text)
    def test_late_reply_after_cancel(self, process):
        import threading

        import numpy as np

        from core.client.service import Service
        from core.protocol import RecognitionMessage

        service = Service.__new__(Service)
        service.request_lock = threading.Lock()
        service.ws = Mock()
        client = Mock(state=self.x.state, service=service)
        clock = Mock(return_value=0)
        client.state.released = 0
        blocks = [np.zeros(160, dtype=np.float32)]

        def receive(timeout):
            if clock.return_value == 0:
                # Esc and a new submission while the first recv still holds the lock.
                client.state.reset()
                client.state.begin(1.5)
                client.state.release(2)
                clock.return_value = 15
                raise TimeoutError
            if clock.return_value == 15:
                clock.return_value = 15.2
                task = self.task
            else:
                task = client.state.task
            return RecognitionMessage(task, True, 1, 0, 0, 0, task).to_json()

        service.ws.recv.side_effect = receive
        with patch("core.client.service.time.monotonic", clock):
            App.request(client, service, self.task, blocks, 16000)
            task = client.state.task
            App.request(client, service, task, blocks, 16000)
        client.event.emit.assert_called_with(service, "result", (task, task))
        process.assert_called_once_with(task, client.options)
        self.assertEqual(service.ws.send.call_count, 2)
        waits = [call.kwargs["timeout"] for call in service.ws.recv.call_args_list]
        self.assertEqual(waits[:2], [15, 2])
        self.assertAlmostEqual(waits[2], 1.8)
