"""Drive queued application callbacks without registering hotkeys or using a microphone."""

import os
import hashlib
import time
import threading
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from PySide6.QtWidgets import QApplication

from core import models
from core.client import app as m
from core.client.model_dialog import ModelDialog, discover
from core.settings import Settings


class SwitchTests(TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.config = self.root / "settings.json"
        self.enterContext(patch.object(models, "ROOT", self.root / "packages"))
        self.enterContext(patch.object(models, "LIST", self.root / "models.json"))
        self.enterContext(patch("core.client.model_dialog.confirm", return_value=True))
        self.enterContext(patch("core.client.panel.confirm", return_value=True))
        self.old = Settings(model=str(self.root / "A"))
        self.new = replace(
            self.old, key="f8", model=str(self.root / "B"), language="en", words="草稿"
        )
        for options in (self.old, self.new):
            path = Path(options.model)
            path.mkdir()
            for name in models.FILES:
                (path / name).write_bytes(b"fixture")
        self.old.save(self.config)
        self.before = self.config.read_bytes()
        self.enterContext(patch.object(Settings, "load", return_value=self.old))
        save = Settings._save_validated
        self.enterContext(
            patch.object(
                Settings, "_save_validated", lambda obj: save(obj, self.config)
            )
        )
        self.enterContext(patch.object(m, "conflict", return_value=False))
        self.enterContext(patch.object(m.keys, "check"))
        self.enterContext(patch.object(m.keys, "Hooks"))
        self.enterContext(patch("core.client.panel.devices", return_value={}))
        self.audio = self.enterContext(patch.object(m, "AudioStreamManager"))
        self.enterContext(patch.object(m, "background"))
        self.enterContext(patch.object(m, "Service", side_effect=self.service))
        self.app = a = m.App()
        self.addCleanup(a.quit)
        a.health.stop()
        a.timer.stop()
        self.ready()
        self.assertTrue(a.ready)

    def service(self, options):
        svc = Mock()
        svc.process.poll.return_value = None
        svc.options = options
        return svc

    def ready(self):
        self.app.receive(self.app.service, "ready", None)

    def begin(self):
        a = self.app
        a.apply_settings(self.new)
        self.assertEqual(a.phase, "checking")
        a.receive(a.serial, "preflight", "")
        self.assertEqual(a.phase, "candidate")
        self.assertEqual(a.service.options, self.new)
        self.assertEqual(self.config.read_bytes(), self.before)

    def test_stop_reenable_and_clear_selection(self):
        a = self.app
        a.open_panel()
        self.addCleanup(a.panel.close)
        a.panel.nav.setCurrentRow(1)
        with patch("core.client.panel.confirm", return_value=False):
            a.panel.model_action(self.old.model, "停用")
            self.assertTrue(a.ready)
            self.assertEqual(self.config.read_bytes(), self.before)
        a.panel.model_action(self.old.model, "停用")
        self.assertFalse(a.ready)
        self.assertFalse(a.options.enabled)
        self.assertEqual(a.options.model, self.old.model)
        a.retry()
        self.assertIsNone(a.service)
        a.panel.model_action(self.old.model, "启用")
        a.receive(a.serial, "preflight", "")
        self.ready()
        self.assertTrue(a.ready)
        self.assertTrue(a.options.enabled)
        a.panel.choose_model(self.new.model)
        a.panel.model_action(self.new.model, "撤销")
        self.assertEqual(a.panel.options().model, self.old.model)
        self.assertTrue(a.ready)
        a.panel.model_action(self.old.model, "取消选用")
        self.assertEqual(a.options.model, "")
        a.retry()
        self.assertIsNone(a.service)
        self.assertTrue(Path(self.old.model).is_dir())
        import json

        self.assertEqual(json.loads(self.config.read_bytes())["model"], "")

    def test_stop_write_failure_keeps_selection(self):
        a = self.app
        with patch.object(Settings, "_save_validated", side_effect=OSError):
            self.assertFalse(a.deactivate(True))
        self.assertEqual(a.options, self.old)
        self.assertEqual(self.config.read_bytes(), self.before)

    def test_success_with_slow_load(self):
        self.begin()
        a = self.app
        a.boot -= 35
        a.monitor()
        self.assertFalse(a.ready)
        self.assertEqual(self.config.read_bytes(), self.before)
        self.ready()
        self.assertTrue(a.ready)
        self.assertEqual(a.options, self.new)
        self.assertIsNone(a.draft)
        self.assertIn('"key": "f8"', self.config.read_text("utf8"))

    def finish_dictation(self):
        a = self.app
        editor = ((1, 2), os.getpid(), (3,))
        with (
            patch.object(m, "foreground", return_value=editor[0]),
            patch.object(m, "paste", return_value=True) as write,
            patch.object(a, "clip", Mock(saved=None)),
        ):
            a.key("down", time.monotonic() - 1)
            task = a.state.task
            a.key("up", time.monotonic())
            a.receive(a.service, "result", (task, "测试短句"))
            for _ in range(2):
                self.assertEqual(a.checks.get_nowait(), task)
                a.receive(task, "snapshot", editor)
            write.assert_called_once()
            self.assertEqual(write.call_args.args[:2], (editor, "测试短句"))
            self.assertFalse(a.busy())
            self.assertTrue(a.ready)

    def test_apply_after_dictation(self):
        import json

        a = self.app
        a.open_panel()
        self.addCleanup(a.panel.close)
        for field in ("model", "key", "language"):
            with self.subTest(field=field):
                self.finish_dictation()
                active = a.service
                before = self.config.read_bytes()
                draft = replace(a.options, **{field: getattr(self.new, field)})
                a.panel.populate(draft)
                a.panel.save.click()
                self.assertEqual(a.phase, "checking")
                a.receive(a.serial, "preflight", "")
                self.assertEqual(a.phase, "candidate")
                self.assertIsNot(a.service, active)
                self.assertEqual(a.service.options, draft)
                self.assertEqual(self.config.read_bytes(), before)
                self.ready()
                self.assertEqual(a.options, draft)
                self.assertEqual(
                    Settings(**json.loads(self.config.read_bytes())), draft
                )
                self.assertTrue(a.panel.save.isEnabled())
        self.finish_dictation()

    def test_failed_switch_after_dictation(self):
        a = self.app
        self.finish_dictation()
        active = a.service
        a.apply_settings(self.new)
        a.receive(a.serial, "preflight", "目录不可读")
        self.assertFalse(a.phase)
        self.assertIs(a.service, active)
        self.assertEqual(self.config.read_bytes(), self.before)
        self.finish_dictation()
        self.begin()
        a.receive(a.service, "boot_error", "模型验证失败")
        self.assertEqual(a.phase, "recover")
        self.ready()
        self.assertEqual(a.options, self.old)
        self.assertEqual(self.config.read_bytes(), self.before)
        self.finish_dictation()

    def test_failure_reopen_and_abandon(self):
        a = self.app
        a.open_panel()
        panel = a.panel
        self.addCleanup(panel.close)
        panel.populate(self.new)
        self.begin()
        panel.close()
        panel.show()
        self.assertEqual(panel.options(), self.new)
        self.assertFalse(panel.save.isEnabled())
        panel.close()
        source = a.service
        a.receive(source, "boot_error", "测试失败")
        self.assertEqual(a.phase, "recover")
        self.assertEqual(a.service.options, self.old)
        a.receive(source, "ready", None)
        self.assertFalse(a.ready)
        a.boot -= 35
        self.ready()
        panel.show()
        self.assertEqual(panel.options(), self.new)
        self.assertIn("已恢复", panel.note.text())
        panel.controls["words"].setPlainText("修正")
        panel.close()
        panel.show()
        self.assertEqual(panel.options().words, "修正")
        panel.abandon()
        self.assertEqual(panel.options(), self.old)
        self.assertEqual(self.config.read_bytes(), self.before)
        self.assertTrue(a.ready)

    def test_timeout_and_failed_restore(self):
        self.begin()
        a = self.app
        a.boot -= 60
        self.ready()
        self.assertEqual(a.phase, "recover")
        a.boot -= 60
        a.monitor()
        self.assertFalse(a.ready)
        self.assertIsNone(a.service)
        self.assertIn("恢复失败", a.note)
        self.assertEqual(self.config.read_bytes(), self.before)

    def test_save_failed(self):
        self.begin()
        with patch.object(Settings, "_save_validated", side_effect=OSError):
            self.ready()
        self.assertEqual(self.app.phase, "recover")
        self.ready()
        self.assertEqual(self.app.options, self.old)
        self.assertEqual(self.config.read_bytes(), self.before)

    def test_paused(self):
        self.app.pause()
        self.audio.reset_mock()
        self.begin()
        self.ready()
        self.audio.assert_not_called()
        self.assertIsNone(self.app.service)
        self.assertTrue(self.app.paused)
        self.assertEqual(self.app.options, self.new)

    def test_busy_or_preflight_failure(self):
        a = self.app
        old = a.service
        a.state.held = True
        a.apply_settings(self.new)
        self.assertFalse(a.phase)
        a.state.held = False
        a.apply_settings(self.new)
        a.receive(a.serial, "preflight", "无效")
        self.assertIs(a.service, old)
        self.assertTrue(a.ready)
        self.assertEqual(self.before, self.config.read_bytes())

    def test_device_failure_and_exit(self):
        self.begin()
        self.audio.side_effect = OSError
        self.ready()
        self.assertEqual(self.app.phase, "recover")
        source = self.app.service
        self.app.quit()
        self.app.receive(source, "ready", None)
        self.assertFalse(self.app.ready)
        self.assertEqual(self.before, self.config.read_bytes())

    def test_stale_scan(self):
        self.app.open_panel()
        self.addCleanup(self.app.panel.close)
        with patch("core.client.model_dialog.threading.Thread"):
            dlg = ModelDialog(self.app.panel)
            self.addCleanup(dlg.close)
            dlg.scan()
            dlg.display_rows(1, ([["bad", [], [], 0]], 0, 0))
            self.assertFalse(dlg.rows)
            dlg.display_rows(2, ([[self.old.model, ["配置"], [], 3]], 0, 0))
            self.assertEqual(dlg.path.text(), self.old.model)
            self.assertFalse(dlg.delete.isEnabled())
            self.assertFalse(self.app.panel.model_page.download.isEnabled())

    def test_partial_then_abandon(self):
        a = self.app
        a.open_panel()
        self.addCleanup(a.panel.close)
        save = Settings.save_ordinary
        draft = replace(self.new, model=str(self.root / "missing"), paste=True)
        with patch.object(
            Settings, "save_ordinary", lambda obj, d: save(obj, d, self.config)
        ):
            a.panel.populate(draft)
            a.panel.partial.click()
        self.assertEqual(a.options, replace(self.old, paste=True, words="草稿"))
        self.assertEqual(a.draft, draft)
        a.panel.abandon()
        self.assertEqual(a.panel.options(), a.options)
        self.assertEqual(a.service.options, self.old)
        self.assertIn('"key": "caps_lock"', self.config.read_text("utf8"))

    def test_list_failure_does_not_rollback(self):
        a = self.app
        a.open_panel()
        self.addCleanup(a.panel.close)
        a.panel.paths = [self.new.model]
        a.panel.list_dirty = True
        a.panel.populate(self.new)
        self.begin()
        with patch.object(models, "save_list", side_effect=OSError):
            self.ready()
        self.assertEqual(a.options, self.new)
        self.assertTrue(a.panel.list_dirty)
        self.assertIn("列表未保存", a.note)
        active = a.service
        a.panel.apply()
        self.assertIs(a.service, active)
        self.assertEqual(models.read_list(), ([self.new.model], False))

    def test_no_worker_reply(self):
        import io
        import time
        from core.client.service import Service

        worker = Service.__new__(Service)
        worker.process = Mock()
        worker.process.poll.return_value = None
        worker.process.stdin = io.BytesIO()
        worker.payload = b"{}"
        worker.key = "a" * 64
        worker.deadline = time.monotonic() + 0.05
        with (
            patch("core.client.service.threading.Thread"),
            self.assertRaises(TimeoutError),
        ):
            worker.start()
        worker.process.kill.assert_called_once()
        worker.process.wait.assert_called_once()

    def test_paused_failed_or_stale(self):
        a = self.app
        a.pause()
        self.begin()
        source = a.service
        a.receive(source, "boot_error", "端口不可用")
        a.receive(source, "ready", None)
        self.assertTrue(a.paused)
        self.assertIsNone(a.service)
        self.assertEqual(self.before, self.config.read_bytes())

    def test_late_hotkey_failure(self):
        self.begin()
        with patch.object(m.keys, "Hooks", side_effect=OSError):
            self.ready()
        self.assertEqual(self.app.phase, "recover")
        self.ready()
        self.assertEqual(self.before, self.config.read_bytes())
        self.assertTrue(self.app.ready)

    def dialog(self):
        self.app.open_panel()
        self.addCleanup(self.app.panel.close)
        with patch("core.client.model_dialog.DirectoryScanner.pump", lambda self: None):
            dialog = ModelDialog(self.app.panel)
        self.addCleanup(dialog.close)
        return dialog

    def test_room_for_one_install(self):
        d = self.dialog()
        page = self.app.panel.model_page

        def space(free):
            page.display_rows(page.generation, ([], free, 0, {}, {}, False, ""))

        rows = [[self.new.model, ["Pro 安装"], [], 3]]
        space(models.NEEDED + 1024)
        self.assertTrue(page.download.isEnabled())
        for message in ("已安装，请选用", "已取消安装", "校验失败", "已卸载"):
            with self.subTest(message=message), patch.object(d, "scan"):
                d.complete(self.new.model, message)
                d.display_rows(
                    d.generation, (rows, models.NEEDED + 1024 - models.INSTALLED, 0)
                )
                self.assertEqual(d.status.text(), message)
                self.assertTrue(d.choose.isEnabled())
                space(models.NEEDED + 1024 - models.INSTALLED)
                self.assertFalse(page.download.isEnabled())
                self.assertIn("空间", page.space.text())
                space(models.NEEDED)
                self.assertEqual(d.status.text(), message)
                self.assertTrue(page.download.isEnabled())
                self.assertFalse(page.space.text())

    def choose_from_old_config(self, package=False, relocate=False):
        a = self.app
        a.open_panel()
        panel = a.panel
        self.addCleanup(panel.close)
        folder = self.new.model

        def choose(d):
            with patch(
                "core.client.model_dialog.QFileDialog.getExistingDirectory",
                return_value=folder,
            ):
                d.display_rows(
                    d.generation, (discover(d.saved, d.selected, []), models.NEEDED, 0)
                )
                if not package:
                    d.import_path(relocate)
                d.display_rows(
                    d.generation,
                    (discover(d.saved, d.selected, d.paths), models.NEEDED, 0),
                )
                d.table.setCurrentCell(
                    next(i for i, r in enumerate(d.rows) if r[0] == folder), 0
                )
                d.select()
                return d.result()

        with (
            patch.object(
                models, "packages", return_value=[Path(folder)] if package else []
            ),
            patch("core.client.model_dialog.threading.Thread"),
            patch.object(ModelDialog, "exec", choose),
        ):
            panel.manage()
            panel.apply()
            self.assertFalse(models.LIST.exists())
            a.receive(a.serial, "preflight", "")
            self.assertEqual(a.phase, "candidate")

    def test_upgrade_manual(self):
        self.choose_from_old_config()
        self.ready()
        p = self.app.panel
        p.close()
        p.show()
        self.assertCountEqual(p.paths, [self.old.model, self.new.model])
        self.assertIn(self.old.model, models.read_list()[0])
        self.assert_old_path_discoverable()

    def assert_old_path_discoverable(self):
        # Rebuild the rows from the new on-disk configuration, without the draft.
        import json

        saved = json.loads(self.config.read_text("utf8"))["model"]
        self.assertEqual(saved, self.new.model)
        rows = discover(saved, saved, models.read_list()[0])
        old = next(row for row in rows if row[0] == self.old.model)
        self.assertIn("手动", old[1])
        self.assertFalse(old[2])

    def test_upgrade_installed_and_retry_list(self):
        self.choose_from_old_config(package=True)
        with patch.object(models, "save_list", side_effect=OSError):
            self.ready()
        self.assertFalse(models.LIST.exists())
        self.assertTrue(self.app.panel.list_dirty)
        self.app.panel.apply()
        self.assertEqual(models.read_list()[0], [self.old.model])
        self.assert_old_path_discoverable()

    def test_upgrade_relocate(self):
        self.choose_from_old_config(relocate=True)
        self.ready()
        self.assertEqual(models.read_list()[0], [self.new.model])

    def test_upgrade_failure(self):
        self.choose_from_old_config()
        self.app.receive(self.app.service, "boot_error", "校验失败")
        self.ready()
        self.assertFalse(models.LIST.exists())

    def test_retry_from_panel_after_sharing_violation(self):
        import win32file
        import win32crypt

        spec = {name: (3, hashlib.sha256(b"abc").hexdigest()) for name in models.FILES}
        self.enterContext(patch.object(models, "FILES", spec))
        d = self.dialog()

        def wait():
            deadline = time.monotonic() + 5
            while d.running or d.scanning or not d.rows:
                self.qt.processEvents()
                self.assertLess(time.monotonic(), deadline)
                time.sleep(0.005)

        self.enterContext(patch("core.client.model_dialog.confirm", return_value=True))
        for i, locked in enumerate((list(spec)[1], models.RECEIPT)):
            with self.subTest(locked=locked):
                folder = models.ROOT / f"sensevoice-{models.VERSION}-{i}"
                folder.mkdir(parents=True)
                for name in spec:
                    (folder / name).write_bytes(b"abc")
                token = win32crypt.CryptProtectData(
                    models.receipt(folder, folder), "CapsWriterPro", None, None, None, 1
                )
                (folder / models.RECEIPT).write_bytes(token)
                d.focus_path = str(folder)
                d.scan()
                wait()
                h = win32file.CreateFile(
                    str(folder / locked),
                    win32file.GENERIC_READ,
                    win32file.FILE_SHARE_READ,
                    None,
                    win32file.OPEN_EXISTING,
                    0,
                    None,
                )
                try:
                    d.delete.click()
                    wait()
                    remaining = d.status.text()
                finally:
                    h.Close()
                self.assertTrue(models.owned(folder))
                self.assertTrue(d.delete.isEnabled())
                with self.assertRaises(ValueError):
                    models.uninstall(folder, [str(folder)])
                extra = folder / "external"
                extra.write_bytes(b"keep")
                with self.assertRaises(ValueError):
                    models.uninstall(folder, [])
                self.assertEqual(extra.read_bytes(), b"keep")
                extra.unlink()
                d.delete.click()
                wait()
                self.assertFalse(folder.exists(), d.status.text())
                self.assertIn("剩余占用", remaining)

    def test_directory_checks_off_gui(self):
        a = self.app
        calls = []
        validate = models.validate

        def inspect(path):
            calls.append((path, threading.current_thread() is threading.main_thread()))
            validate(path)

        with patch.object(models, "validate", side_effect=inspect):
            a.retry()
            self.ready()
            self.begin()
            a.receive(a.service, "boot_error", "模拟失败")
            self.ready()
            self.begin()
            self.ready()
        self.assertFalse([p for p, gui in calls if gui])

    def test_slow_probe_keeps_qt_alive_and_late_start_cannot_win(self):
        from PySide6.QtCore import QTimer

        a = self.app
        entered = threading.Event()
        release = threading.Event()
        calls = []

        def slow(path):
            entered.set()
            release.wait(2)

        def dispatch(fn, *args):
            thread = threading.Thread(target=fn, args=args, daemon=True)
            calls.append(thread)
            thread.start()

        pulse = []
        with (
            patch.object(m, "background", side_effect=dispatch),
            patch.object(models, "validate", side_effect=slow),
        ):
            try:
                QTimer.singleShot(10, lambda: pulse.append(time.monotonic()))
                start = time.monotonic()
                a.retry()
                old = a.service
                self.assertTrue(entered.wait(1))
                a.open_panel()
                self.addCleanup(a.panel.close)
                while not pulse and time.monotonic() - start < 1:
                    self.qt.processEvents()
                self.assertTrue(pulse)
                self.assertLess(pulse[0] - start, 1)
                a.apply_settings(self.new)
                self.assertEqual(a.phase, "checking")
                self.assertIsNone(a.service)
                a.quit()
            finally:
                release.set()
                for t in calls:
                    t.join(2)
            self.qt.processEvents()
            self.assertFalse(a.ready)
            self.assertIsNone(a.service)
            old.start.assert_not_called()

    def test_import_while_inspect_stalled(self):
        self.import_while_stalled("inspect")

    def test_import_while_identity_stalled(self):
        self.import_while_stalled("identity")

    def import_while_stalled(self, operation):
        import json
        from PySide6.QtCore import QTimer

        a = self.app
        release = threading.Event()
        starting = threading.Event()
        scanning = threading.Event()
        probes, threads, failures = [], [], []
        original_inspect = models.inspect
        original_identity = models.identity

        def stall(path, fn, name):
            if Path(path) == Path(self.old.model):
                if threading.current_thread() in threads:
                    starting.set()
                elif name == operation:
                    probes.append(threading.current_thread())
                    scanning.set()
                else:
                    return fn(path)
                if not release.wait(6):
                    failures.append("A watchdog")
                    release.set()
            return fn(path)

        def dispatch(fn, *args):
            t = threading.Thread(target=fn, args=args, daemon=True)
            threads.append(t)
            t.start()

        def drive():
            d = a.panel.dialog
            try:
                if time.monotonic() > deadline:
                    self.fail(f"B unavailable: paths={d.paths}, rows={d.rows}")
                if not scanning.is_set():
                    return
                if self.new.model not in d.paths:
                    d.add.click()
                    for _ in range(12):
                        d.refresh_button.click()
                if d.path.text() == self.new.model and d.choose.isEnabled():
                    self.assertFalse(d.remove.isEnabled())
                    self.assertFalse(d.delete.isEnabled())
                    timer.stop()
                    d.choose.click()
            except Exception as exc:
                failures.append(exc)
                timer.stop()
                d.reject()

        with (
            patch.object(m, "background", side_effect=dispatch),
            patch.object(
                models, "inspect", lambda p: stall(p, original_inspect, "inspect")
            ),
            patch.object(
                models, "identity", lambda p: stall(p, original_identity, "identity")
            ),
            patch(
                "core.client.model_dialog.QFileDialog.getExistingDirectory",
                return_value=self.new.model,
            ),
        ):
            try:
                a.retry()
                old = a.service
                self.assertTrue(starting.wait(1))
                a.open_panel()
                self.addCleanup(a.panel.close)
                a.panel.nav.setCurrentRow(1)
                button = a.panel.model_page.other
                self.assertTrue(button.isVisible())
                deadline = time.monotonic() + 2
                timer = QTimer()
                timer.timeout.connect(drive)
                timer.start(10)
                button.click()
                timer.stop()
                self.assertFalse(failures)
                self.assertEqual(a.panel.options().model, self.new.model)
                self.assertEqual(self.config.read_bytes(), self.before)
                a.panel.save.click()
                while a.phase and time.monotonic() < deadline:
                    self.qt.processEvents()
                    time.sleep(0.005)
                self.assertTrue(a.ready)
                self.assertEqual(a.options.model, self.new.model)
                self.assertEqual(
                    json.loads(self.config.read_bytes())["model"], self.new.model
                )
                active = a.service
                committed = self.config.read_bytes()
                self.assertFalse(release.is_set())
                self.assertEqual(len(probes), 1)
            finally:
                release.set()
                # Applying B schedules a fresh catalogue scan of retained A.
                # Drain that queued check as well as the original blocked one.
                if a.panel:
                    self.wait_for_scan(lambda: not a.panel.model_page.scanner.active)
                for t in threads + probes:
                    t.join(2)
                self.qt.processEvents()
            self.assertFalse([t for t in threads + probes if t.is_alive()])
            old.start.assert_not_called()
            self.assertIs(a.service, active)
            self.assertTrue(a.ready)
            self.assertEqual(a.panel.options().model, self.new.model)
            self.assertEqual(self.config.read_bytes(), committed)

    def wait_for_scan(self, condition):
        deadline = time.monotonic() + 3
        while not condition():
            self.qt.processEvents()
            self.assertLess(time.monotonic(), deadline)
            time.sleep(0.005)

    def test_late_identity_protects_alias_across_reopen(self):
        import _winapi

        alias = self.root / "junction"
        _winapi.CreateJunction(self.old.model, str(alias))
        release = threading.Event()
        blocked = []
        identity = models.identity

        def delayed(path):
            if Path(path) == Path(self.old.model):
                blocked.append(path)
                release.wait(6)
            return identity(path)

        self.app.open_panel()
        panel = self.app.panel
        self.addCleanup(panel.close)
        panel.paths = [str(alias), self.new.model]
        with (
            patch.object(models, "identity", delayed),
            patch.object(models, "packages", return_value=[alias]),
        ):
            first = ModelDialog(panel)
            try:
                self.wait_for_scan(lambda: blocked)
                first.reject()
                d = ModelDialog(panel)
                self.addCleanup(d.close)
                self.assertIs(first.scanner, d.scanner)
                self.wait_for_scan(
                    lambda: any(
                        p == str(alias) and "Pro 安装" in sources
                        for p, sources, *_ in d.rows
                    )
                )
                d.table.setCurrentCell(
                    next(i for i, row in enumerate(d.rows) if row[0] == str(alias)), 0
                )
                self.assertTrue(d.choose.isEnabled())
                self.assertFalse(d.delete.isEnabled())
                self.assertFalse(d.remove.isEnabled())
                self.assertFalse(d.move.isEnabled())
                self.assertEqual(len(blocked), 1)
                self.assertFalse(release.is_set())
            finally:
                release.set()
                self.wait_for_scan(lambda: not first.scanner.active)
            self.assertFalse(d.scanning)
            self.assertEqual(d.path.text(), self.old.model)
            self.assertEqual(d.aliases[alias], Path(self.old.model))
            self.assertCountEqual(d.current()[1], ["配置", "表单", "手动", "Pro 安装"])
            self.assertFalse(d.delete.isEnabled())
            self.assertFalse(d.remove.isEnabled())
            self.assertTrue(d.choose.isEnabled())

    def test_refresh_bounds_blocked_scans(self):
        d = self.dialog()
        release = threading.Event()
        entered = []
        inspect = models.inspect

        def delayed(path):
            entered.append(path)
            release.wait(6)
            return inspect(path)

        d.paths = [str(self.root / f"dir-{i}") for i in range(20)]
        with patch.object(models, "inspect", delayed):
            try:
                d.scan()
                self.wait_for_scan(lambda: len(entered) >= d.scanner.LIMIT)
                for _ in range(20):
                    d.refresh_button.click()
                    self.qt.processEvents()
                self.assertEqual(len(entered), d.scanner.LIMIT)
                self.assertEqual(len(set(entered)), len(entered))
                self.assertFalse(release.is_set())
                d.reject()
                self.assertFalse(d.scanner.pending)
            finally:
                release.set()
                self.wait_for_scan(lambda: not d.scanner.active)
            self.assertEqual(len(entered), d.scanner.LIMIT)
            self.assertFalse(d.rows)

    def test_candidate_disappears_after_handshake(self):
        a = self.app
        self.begin()
        svc = a.service
        svc.start.side_effect = lambda: (
            Path(self.new.model) / next(iter(models.FILES))
        ).unlink()
        thread = threading.Thread(target=a.request, args=(svc, None, self.new, True))
        thread.start()
        thread.join(2)
        self.qt.processEvents()
        self.assertEqual(a.phase, "recover")
        self.ready()
        self.assertEqual(self.config.read_bytes(), self.before)
        self.assertEqual(a.options, self.old)

    def test_catalog_open_and_commit_do_not_probe_volumes(self):
        with patch.object(
            models, "identity", side_effect=AssertionError("blocking resolution")
        ):
            models.save_list([self.old.model, self.new.model], [self.old.model])
            self.app.open_panel()
            self.addCleanup(self.app.panel.close)
            self.assertEqual(self.app.panel.paths, [self.old.model, self.new.model])


class CheckModelsClockTests(TestCase):
    def wait(self, durations):
        from scripts import check_models as tool
        from types import SimpleNamespace

        now = 0
        elapsed = []
        controller = SimpleNamespace(phase="checking", boot=0)
        phases = iter(durations)

        def advance():
            nonlocal now
            now += 1
            if now > 200:
                raise AssertionError("unbounded wait")
            elapsed.append(now)
            if now == transition[0]:
                controller.phase = transition[1]
                controller.boot = now
                transition[:] = next(phases, (float("inf"), ""))

        transition = list(next(phases))
        with patch.object(
            tool, "time", SimpleNamespace(monotonic=lambda: now, sleep=lambda _: None)
        ):
            tool.wait_application(controller, SimpleNamespace(processEvents=advance))
        return elapsed[-1]

    def test_two_independent_starts(self):
        self.assertEqual(self.wait([(1, "candidate"), (51, "recover"), (101, "")]), 101)

    def test_overdue_and_missing_result(self):
        from core.startup import TIMEOUT

        for phase in ("candidate", "recover"):
            with (
                self.subTest(phase=phase),
                self.assertRaisesRegex(TimeoutError, "启动超时"),
            ):
                self.wait([(1, phase), (TIMEOUT + 1, "")])
        for phase in ("checking", "candidate", "recover", "cleanup"):
            with (
                self.subTest(phase=phase),
                self.assertRaisesRegex(TimeoutError, "未收到最终回执"),
            ):
                self.wait([(1, phase)])
