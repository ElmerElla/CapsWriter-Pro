"""Exercise the management page offscreen, without audio or network access."""

import hashlib
import json
import os
import tempfile
import time
import _winapi
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import win32crypt
from PySide6.QtCore import QTimer, Qt
from PySide6.QtGui import QIcon
from PySide6.QtTest import QTest
from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QFileDialog,
    QLineEdit,
    QPushButton,
    QTextEdit,
)

from core import models, online
from core.client.model_dialog import confirm, discover
from core.client.model_page import OnlineDialog
from core.client.panel import Panel
from core.settings import Settings


class PageTests(TestCase):
    @classmethod
    def setUpClass(cls):
        with patch.dict(os.environ, QT_QPA_PLATFORM="offscreen"):
            cls.qt = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(models, "ROOT", self.root / "models"))
        self.enterContext(patch.object(models, "LIST", self.root / "list.json"))
        self.enterContext(patch.object(online, "CONFIG", self.root / "openai.json"))
        self.enterContext(patch.dict(os.environ, CAPSWRITER_MODEL=""))
        self.original = self.root / "原版"
        self.enterContext(
            patch("core.client.model_dialog.offline_root", return_value=self.original)
        )
        self.enterContext(patch("core.client.panel.devices", return_value=[]))
        self.saved = Settings(model=str(self.root / "external"))
        self.enterContext(patch.object(Settings, "load", return_value=self.saved))
        self.app = Mock(
            options=self.saved, ready=True, phase="", paused=False, draft=None, note=""
        )
        self.app.status.text.return_value = "已就绪"
        self.app.tray.icon.return_value = QIcon()
        self.panel = Panel(self.app)
        self.page = self.panel.model_page
        self.enterContext(
            patch.object(self.page, "confirm_download", return_value=True)
        )
        self.page.once = None
        self.enterContext(patch("core.client.panel.confirm", return_value=True))
        self.panel.show()
        self.addCleanup(self.panel.close)
        self.panel.nav.setCurrentRow(1)
        self.wait()

    def wait(self):
        until = time.monotonic() + 4
        while self.page.scanning or self.page.running:
            self.qt.processEvents()
            self.assertLess(time.monotonic(), until)
            time.sleep(0.005)

    def external(self, folder):
        folder.mkdir(parents=True)
        for name in models.FILES:
            (folder / name).write_bytes(b"abc")
        return folder

    def test_disabled_overlap_does_not_block_short_segments(self):
        from core import catalog

        folder = self.root / "asr"
        folder.mkdir()
        for name in catalog.files("P"):
            (folder / name).write_bytes(b"test")
        self.panel.populate(replace(self.saved, model=catalog.selection(folder, "P")))
        self.wait()
        self.assertFalse(self.panel.controls["overlap"].isEnabled())
        self.panel.controls["segment"].setValue(5)
        options = self.panel.options()
        self.assertEqual((options.segment, options.overlap), (5, 5))
        path = self.root / "short.json"
        options.save(path)
        self.assertEqual(
            Settings(**json.loads(path.read_bytes())).validate(False), options
        )
        for model in (self.saved.model, catalog.selection(folder, "F", label="FP16")):
            with self.assertRaises(ValueError):
                replace(options, model=model).validate(False)
        for overlap in (-1, 120):
            with self.assertRaises(ValueError):
                replace(options, overlap=overlap).validate(False)
        replace(options, model=online.ID).validate(False)

    def test_confirm_overlap_fix_before_return_to_sensevoice(self):
        from core import catalog

        self.app.options = replace(
            self.saved, model=catalog.selection(self.root, "P"), segment=5
        )
        target = replace(self.saved, segment=5)
        self.panel.populate(target)
        with patch("core.client.panel.confirm", return_value=False) as ask:
            self.panel.apply()
            self.assertIn("重叠改为 1 秒", ask.call_args.args[2])
            self.app.apply_settings.assert_not_called()
            self.assertEqual(self.panel.options(), target)
            ask.return_value = True
            self.panel.apply()
            self.app.apply_settings.assert_called_once_with(
                replace(target, overlap=1), ordinary=False, force=False
            )
            self.assertEqual(self.panel.options().overlap, 1)
            self.assertEqual(self.app.options.overlap, 5)
            self.panel.populate(replace(target, overlap=3))
            self.panel.apply()
            self.assertNotIn("重叠改为", ask.call_args.args[2])
            self.assertEqual(self.app.apply_settings.call_args.args[0].overlap, 3)
        self.wait()

    def test_long_model_name_and_removing_external_registration(self):
        from core import catalog
        from core.client.model_page import ModelName

        label = "中文测试" * 15 + "INT8"
        folder = self.root / "verified"
        folder.mkdir()
        for name in catalog.files("P"):
            (folder / name).write_bytes(b"test")
        value = catalog.register(catalog.selection(folder, "P", label=label))
        self.panel.resize(720, 520)
        self.page.scan()
        self.wait()
        self.qt.processEvents()
        title = next(
            t
            for t in self.page.findChildren(ModelName)
            if t.isVisible() and t.toolTip() == label
        )
        self.assertIn("…", title.text())
        self.assertTrue(title.text().endswith("INT8"))
        self.assertLessEqual(
            title.fontMetrics().horizontalAdvance(title.text()), title.width()
        )
        path = self.page.root
        full = str(self.root / ("download-" * 12) / "models")
        path.setText(full)
        path.setCursorPosition(0)
        path.clearFocus()
        preview = path.grab().toImage()
        path.setFocus()
        self.assertTrue(path.hasFocus())
        self.assertEqual(path.grab().toImage(), preview)
        path.selectAll()
        self.assertEqual(path.selectedText(), full)
        self.panel.message("模型已通过本地短句验证")
        with patch("core.client.model_page.confirm", return_value=False) as ask:
            self.page.remove_local(value, False, 0)
            self.assertIn(value, catalog.locations()["items"])
            ask.return_value = True
            self.page.remove_local(value, False, 0)
        self.wait()
        self.assertNotIn(value, catalog.locations()["items"])
        self.assertIn("已移除登记", self.panel.note.text())
        self.assertTrue((folder / "model.int8.onnx").is_file())

    def test_copy_template_preserves_advanced_mappings_without_credentials(self):
        from core import profiles
        from core.client.profile_dialog import ProfileDialog

        p = ProfileDialog(self.page, "custom")
        p.url.setText("https://example.org/asr")
        p.model.setText("voice")
        p.key.setText("original-key")
        p.add_field(dict(name="token", type="密文"))
        p.show()
        p.tabs.setCurrentIndex(1)
        self.qt.processEvents()
        self.assertEqual(p.table.horizontalScrollBar().maximum(), 0)
        p.tabs.setCurrentWidget(p.preview)
        p.inputs["token"].setText("original-token")
        extra = dict(
            headers={"X-Token": "$token"},
            query={"lang": "$language"},
            success={"code": 0},
            language_map={"zh": "zh-CN"},
        )
        p.extra.setPlainText(json.dumps(extra))
        opened = []
        with patch.object(ProfileDialog, "exec", lambda d: opened.append(d)):
            p.copy_template()
            (other,) = opened
            self.assertEqual(json.loads(other.extra.toPlainText()), extra)
            self.assertEqual(other.key.text(), "")
            other.tabs.setCurrentWidget(other.preview)
            self.assertEqual(other.inputs["token"].text(), "")
            other.key.setText("new-key")
            other.inputs["token"].setText("new-token")
            data = other.values()
            path, headers, _ = profiles.request(data, b"wav", "zh")
            self.assertEqual(path, "/asr?lang=zh-CN")
            self.assertEqual(headers["X-Token"], "new-token")
            with self.assertRaises(ValueError):
                profiles.result(data, b'{"code":1,"text":"failed"}')
            p.extra.setPlainText('{"key":"malformed"}')
            p.copy_template()
            self.assertEqual(len(opened), 1)
            self.assertIn("更多参数", p.note.text())
        self.assertEqual(p.inputs["token"].text(), "original-token")

    def test_profile_form_secrets_and_target_change(self):
        from core import profiles
        from core.client.profile_dialog import ProfileDialog

        p = ProfileDialog(self.page, "custom")
        p.url.setText("https://example.com/transcribe")
        p.model.setText("voice")
        p.key.setText("fake-key")
        p.add_field(dict(name="punct", type="开关", default="true"))
        p.add_field(dict(name="secret", type="密文"))
        p.add_field(dict(name="n", type="数字", default="10", options="1,10"))
        p.body.setPlainText(
            '{"file":"$file","model":"$model","punctuation":"$punct","n":"$n"}'
        )
        p.extra.setPlainText('{"headers":{"X-Custom":"$secret"}}')
        p.tabs.setCurrentWidget(p.preview)
        p.inputs["secret"].setText("fake-header")
        p.inputs["n"].setText("11")
        with self.assertRaisesRegex(ValueError, "超出范围"):
            p.values()
        p.inputs["n"].setText("3")
        with patch("core.client.profile_dialog.confirm", return_value=False) as ask:
            p.submit("save")
            self.assertIsNone(p.saved)
            self.assertEqual(list(profiles.all_items()), [])
            ask.return_value = True
            p.submit("save")
        d = profiles.load(p.saved)
        self.assertEqual([v["value"] for v in d["fields"]], [True, "fake-header", 3])
        self.assertNotIn(b"fake-header", profiles.file_for(p.saved).read_bytes())
        d["query"]["unsafe"] = "$secret"
        with self.assertRaises(ValueError):
            profiles.check(d)
        editor = ProfileDialog(self.page, "custom", p.saved)
        editor.url.setText("https://example.org/asr")
        editor.tabs.setCurrentWidget(editor.preview)
        self.assertEqual(editor.inputs["secret"].text(), "")
        self.assertEqual(editor.key.text(), "")
        editor.reject()

    def fixture(self):
        folder = self.external(models.target())
        token = win32crypt.CryptProtectData(
            models.receipt(folder, folder), "CapsWriterPro", None, None, None, 1
        )
        (folder / models.RECEIPT).write_bytes(token)
        return folder

    def click_confirmation(self, button, action, *, accept=False, cancel="取消"):
        observed = []

        def respond():
            box = self.qt.activeModalWidget()
            if not isinstance(box, QDialog):
                return
            try:
                buttons = {b.text(): b for b in box.findChildren(QPushButton)}
                observed.extend(
                    [
                        set(buttons),
                        next(b.text() for b in buttons.values() if b.isDefault()),
                        box.focusWidget().text(),
                    ]
                )
                if accept:
                    buttons[action].click()
                else:
                    QTest.keyClick(box, Qt.Key_Return)
            finally:
                if box.isVisible():
                    box.reject()

        QTimer.singleShot(0, respond)
        button.click()
        self.assertEqual(observed, [{action, cancel}, cancel, cancel])

    def test_confirmation_keeps_literal_name_and_copyable_path(self):
        name = "<b>模型 & INT8</b>"
        folder = str(self.root / ("a" * 180) / "SenseVoice INT8")
        seen = []

        def inspect():
            box = self.qt.activeModalWidget()
            body = box.findChild(QTextEdit)
            seen.extend(
                [
                    body.isReadOnly(),
                    body.toPlainText(),
                    body.horizontalScrollBar().maximum(),
                ]
            )
            QTest.keyClick(box, Qt.Key_Escape)

        QTimer.singleShot(0, inspect)
        self.assertFalse(
            confirm(self.page, "确认选用", f"{name}\n{folder}\n保存后切换")
        )
        self.assertTrue(seen[0])
        for value in (name, folder, "保存后切换"):
            self.assertIn(value, seen[1])
        self.assertEqual(seen[2], 0)

    def test_language_change_and_prompt_require_consent(self):
        from core import catalog
        from core.client.profile_dialog import ProfileDialog

        model = catalog.selection(self.root / "zh", "Z")
        self.panel.populate(replace(self.saved, language="en", model=model))
        self.wait()
        with patch("core.client.panel.confirm", return_value=False) as ask:
            self.panel.apply()
            self.assertIn("普通话", ask.call_args.args[2])
            self.assertEqual(self.panel.options().language, "en")
            self.app.apply_settings.assert_not_called()
            ask.return_value = True
            self.panel.apply()
            self.assertEqual(self.app.apply_settings.call_args.args[0].language, "zh")
        p = ProfileDialog(self.page, "custom")
        p.url.setText("https://example.com/test")
        p.key.setText("fake-key")
        p.model.setText("voice")
        p.body.setPlainText('{"file":"$file","model":"$model","prompt":"private"}')
        with (
            patch("core.client.profile_dialog.confirm", return_value=True),
            patch("core.client.profile_dialog.threading.Thread") as thread,
        ):
            p.submit("test")
            self.assertNotIn("prompt", thread.call_args.kwargs["args"][0]["body"])
            p.test_result("", False)
            p.include_prompt.setChecked(True)
            p.submit("test")
            self.assertEqual(
                thread.call_args.kwargs["args"][0]["body"]["prompt"], "private"
            )
            p.test_result("", False)
        p.reject()

    def test_catalog_buttons_confirm_and_cancel(self):
        from core import catalog, profiles
        from core.client.model_dialog import confirm as real_confirm
        from PySide6.QtWidgets import QPushButton

        p = self.page
        folder = self.root / "existing"
        folder.mkdir()
        for name in catalog.files("P"):
            (folder / name).write_bytes(b"test")
        local = catalog.register(catalog.selection(folder, "P"))
        cloud = profiles.save(dict(profiles.initial("groq"), key="test"))
        self.app.options = replace(self.saved, model=local)
        self.panel.populate(self.app.options)
        p.scan()
        self.wait()

        def find(group, label):
            self.qt.processEvents()
            return next(
                w
                for i in range(group.count())
                for w in group.itemAt(i).widget().findChildren(QPushButton)
                if w.text() == label and w.isVisible()
            )

        with patch("core.client.panel.confirm", real_confirm):
            self.click_confirmation(find(p.extra, "停用"), "确认停用")
            self.click_confirmation(find(p.extra, "取消选用"), "确认取消选用")
            self.app.deactivate.assert_not_called()
            self.click_confirmation(find(p.cloud_rows, "选用"), "确认选用")
            self.assertEqual(self.panel.options().model, local)
            self.click_confirmation(find(p.cloud_rows, "选用"), "确认选用", accept=True)
            self.wait()
            self.assertEqual(self.panel.options().model, cloud)
            self.assertTrue(find(p.extra, "停用").isVisible())
            self.click_confirmation(
                find(p.cloud_rows, "取消选用"), "确认取消选用", accept=True
            )
            self.wait()
            self.assertEqual(self.panel.options().model, local)
            self.click_confirmation(find(p.cloud_rows, "删除"), "删除本机配置")
            self.assertTrue(profiles.file_for(cloud).exists())
            self.click_confirmation(
                find(p.cloud_rows, "删除"), "删除本机配置", accept=True
            )
            self.wait()
            self.assertFalse(profiles.file_for(cloud).exists())
            self.assertFalse(models.ROOT.exists())
            self.assertTrue(folder.is_dir())

    def test_download_select_delete_and_confirmation(self):
        page = self.page
        self.assertEqual(self.panel.nav.item(1).text(), "模型管理")
        self.assertEqual(self.panel.nav.item(2).text(), "识别设置")
        self.assertNotIn("其他本地模型", page.other_state.text())
        self.assertIn("添加其他模型", page.add.text())
        self.assertFalse(page.delete.isEnabled())
        self.assertFalse(page.delete_online.isEnabled())
        self.assertTrue(page.download.isEnabled())
        spec = {name: (3, hashlib.sha256(b"abc").hexdigest()) for name in models.FILES}
        with (
            patch.object(models, "FILES", spec),
            patch.object(models, "install", side_effect=lambda *_: self.fixture()),
        ):
            page.download.click()
            self.wait()
            self.assertEqual(self.panel.options(), self.saved)
            self.assertIn(models.NAME, page.directory.text())
            self.assertFalse(page.download.isEnabled())
            self.assertTrue(page.delete.isEnabled())
            page.choose.click()
            self.wait()
            self.assertFalse(page.delete.isEnabled())
            self.assertEqual(self.panel.options().model, str(models.target()))
            self.app.apply_settings.assert_not_called()
            self.panel.discard.click()
            self.wait()
            self.click_confirmation(page.delete, "删除本地模型")
            self.assertTrue(models.target().exists())
            self.click_confirmation(page.delete, "删除本地模型", accept=True)
            self.wait()
            self.assertFalse(models.target().exists())
            self.assertFalse(page.delete.isEnabled())

    def test_progress_and_cancel(self):
        def install(progress, cancelled, kind, folder):
            self.assertEqual(kind, "F")
            self.assertEqual(folder, models.ROOT)
            progress("下载", 10, 100)
            until = time.monotonic() + 3
            while not cancelled() and time.monotonic() < until:
                time.sleep(0.005)
            raise ValueError("已取消安装" if cancelled() else "超时")

        with patch.object(models, "install", side_effect=install):
            self.page.download.click()
            until = time.monotonic() + 2
            while self.page.bar.value() != 10:
                self.qt.processEvents()
                self.assertLess(time.monotonic(), until)
            self.assertFalse(self.panel.save.isEnabled())
            self.click_confirmation(self.page.cancel, "停止下载", cancel="继续下载")
            self.assertFalse(self.page.job.cancelled.is_set())
            self.click_confirmation(
                self.page.cancel, "停止下载", accept=True, cancel="继续下载"
            )
            self.wait()
            self.assertIn("已取消安装", self.panel.note.text())
            self.assertTrue(self.panel.save.isEnabled())
            self.assertTrue(self.page.download.isEnabled())

    def test_untrusted_target_is_not_a_download(self):
        self.external(models.target())
        self.panel.paths = [str(models.target())]
        self.page.refresh_button.click()
        self.wait()
        self.assertFalse(self.page.download.isEnabled())
        self.assertFalse(self.page.delete.isEnabled())
        self.assertFalse(self.page.choose.isEnabled())
        self.assertNotIn(models.NAME, self.page.directory.text())
        self.assertIn("占用", self.page.space.text())

    def test_alias_protection_and_live_state(self):
        self.fixture()
        _winapi.CreateJunction(str(models.target()), self.saved.model)
        self.page.scan()
        self.wait()
        for ready, status in [
            (True, "当前使用"),
            (False, "未运行"),
            (True, "当前使用"),
        ]:
            self.app.ready = ready
            self.panel.refresh()
            self.assertIn(status, self.page.local_state.text())
            self.assertFalse(self.page.delete.isEnabled())
        self.app.phase = "candidate"
        self.panel.refresh()
        self.assertFalse(self.page.configure.isEnabled())
        self.assertFalse(self.page.delete.isEnabled())

    def test_change_download_location_between_ordinary_folders(self):
        from core import catalog

        folder = self.original / "models"
        current = self.external(folder / "SenseVoice-Small" / "Sensevoice-Small-ONNX")
        self.app.options = replace(self.saved, model=str(current))
        self.panel.populate(self.app.options)
        self.wait()
        page = self.page
        with (
            patch("core.settings.offline_root", return_value=self.original),
            patch.object(
                QFileDialog, "getExistingDirectory", return_value=folder.as_posix()
            ) as pick,
        ):
            self.click_confirmation(page.change, "确认更改")
            self.assertEqual(catalog.root(), models.ROOT)
            for target in (
                folder,
                self.original / "test",
                self.original / "语音 2" / "下载",
            ):
                target.mkdir(parents=True, exist_ok=True)
                pick.return_value = target.as_posix()
                self.click_confirmation(page.change, "确认更改", accept=True)
                self.wait()
                self.assertEqual(catalog.root(), target)
                self.assertEqual(page.root.text(), str(target))
                self.assertEqual(page.open.toolTip(), str(target))
                self.assertIn("可用", page.space_left.text())
                self.assertIn("已更新", self.panel.note.text())
                self.assertIn("当前使用", page.local_state.text())
                self.assertEqual(self.panel.options().model, str(current))
                with patch.object(page, "begin_job") as job:
                    page.download_pack("P")
                    job.assert_called_once_with(None, "P", target)
            self.assertEqual(list(folder.iterdir()), [current.parent])

            pick.return_value = str(current)
            self.click_confirmation(page.change, "确认更改", accept=True)
            self.wait()
            self.assertIn("原版", self.panel.note.text())
            self.assertEqual(catalog.root(), target)
            self.assertEqual(page.root.text(), str(target))
            self.click_confirmation(page.reset, "确认更改", accept=True)
            self.wait()
            self.assertEqual(catalog.root(), models.ROOT)
            self.assertEqual(page.root.text(), str(models.ROOT))
            self.assertFalse(models.ROOT.exists())

    def test_current_original_is_listed_once_without_a_pro_install(self):
        path = self.external(
            self.original / "models" / "SenseVoice-Small" / "Sensevoice-Small-ONNX"
        )
        alias = self.root / "shortcut"
        _winapi.CreateJunction(str(path), str(alias))
        self.app.options = replace(self.saved, model=str(path))
        self.panel.paths = [str(alias)]
        page = self.page
        with (
            patch.dict(os.environ, CAPSWRITER_MODEL=str(path).upper()),
            patch.object(models, "install") as install,
            patch.object(models, "uninstall") as remove,
        ):
            self.panel.populate(self.app.options)
            self.wait()
            self.assertIn("当前使用", page.local_state.text())
            self.assertIn("原版", page.local_state.text())
            self.assertNotIn("未下载", page.local_state.text())
            self.assertFalse(page.copies.isVisible())
            self.assertNotIn(models.NAME, page.directory.text())
            self.assertFalse(page.download.isEnabled())
            self.assertFalse(page.delete.isEnabled())
            page.download.click()
            page.delete.click()
            self.assertFalse(page.running)
            install.assert_not_called()
            remove.assert_not_called()
            self.assertFalse(models.ROOT.exists())
            self.assertEqual(set(p.name for p in path.iterdir()), set(models.FILES))

    def test_select_registered_model_without_copying_and_recover_missing_files(self):
        path = self.external(self.root / "导入模型")
        self.app.options = replace(self.saved, model=online.ID)
        self.panel.populate(self.app.options)
        self.panel.paths = [str(path)]
        self.panel.refresh()
        self.wait()
        page = self.page
        self.assertFalse(page.download.isEnabled())
        self.assertFalse(page.delete.isEnabled())
        self.assertTrue(page.choose.isEnabled())
        self.assertIn("当前使用", page.online_state.text())
        page.choose.click()
        self.wait()
        self.assertEqual(self.panel.options().model, str(path))
        self.assertIn("待应用", page.local_state.text())
        self.assertIn("当前使用", page.online_state.text())
        self.assertFalse(models.ROOT.exists())
        (path / next(iter(models.FILES))).unlink()
        page.refresh_button.click()
        self.wait()
        self.assertFalse(page.choose.isEnabled())
        self.assertTrue(page.download.isEnabled())

    def test_active_external_and_pro_copy_are_independent(self):
        external = self.external(Path(self.saved.model))
        package = self.fixture()
        page = self.page
        page.scan()
        self.wait()
        self.assertEqual(page.copies.count(), 2)
        self.assertEqual(page.copies.currentData(), str(external))
        self.assertFalse(page.delete.isEnabled())
        self.assertFalse(page.download.isEnabled())
        self.assertIn(models.NAME, page.directory.text())
        page.copies.setCurrentIndex(page.copies.findData(str(package)))
        self.assertEqual(self.panel.options().model, str(external))
        self.assertIn("当前使用", page.local_state.text())
        self.assertTrue(page.delete.isEnabled())
        page.choose.click()
        self.wait()
        self.assertEqual(self.panel.options().model, str(package))
        self.assertFalse(page.delete.isEnabled())
        self.assertEqual(self.app.options.model, str(external))
        self.assertIn("当前使用", page.local_state.text())
        self.panel.discard.click()
        self.wait()
        self.assertEqual(page.copies.currentData(), str(external))
        self.assertFalse(page.delete.isEnabled())

    def test_unreachable_running_model_keeps_its_status(self):
        path = self.external(Path(self.saved.model))
        page = self.page
        page.scan()
        self.wait()
        (path / next(iter(models.FILES))).unlink()
        page.refresh_button.click()
        self.wait()
        self.assertIn("当前使用", page.local_state.text())
        self.assertIn("异常", page.local_state.text())
        self.assertIn(str(path), page.local_state.toolTip())
        self.assertNotIn("未下载", page.local_state.text())
        self.assertFalse(page.choose.isEnabled())
        self.assertTrue(page.download.isEnabled())
        self.panel.paths = [str(self.external(self.root / "backup"))]
        self.panel.refresh()
        self.wait()
        self.assertIn("当前使用", page.local_state.text())
        self.assertIn("异常", page.local_state.text())
        self.assertTrue(page.choose.isEnabled())
        self.assertFalse(page.download.isEnabled())

    def test_env_only_model_disappears_on_refresh(self):
        path = self.external(self.root / "env")
        with patch.dict(os.environ, CAPSWRITER_MODEL=str(path)):
            self.page.scan()
            self.wait()
            self.assertFalse(self.page.download.isEnabled())
            self.assertTrue(self.page.choose.isEnabled())
            self.assertFalse(self.page.delete.isEnabled())
        self.page.scan()
        self.wait()
        self.assertTrue(self.page.download.isEnabled())
        self.assertFalse(self.page.choose.isEnabled())

    def test_confirm_before_select_and_undo(self):
        path = self.external(self.root / "测试")
        self.panel.paths = [str(path)]
        self.page.scan()
        self.wait()
        with patch("core.client.panel.confirm", wraps=confirm):
            self.click_confirmation(self.page.choose, "确认选用")
            self.assertEqual(self.panel.options().model, self.saved.model)
            self.click_confirmation(self.page.choose, "确认选用", accept=True)
            self.wait()
            self.assertEqual(self.panel.options().model, str(path))
            self.click_confirmation(self.page.local_clear, "确认取消选用")
            self.assertEqual(self.panel.options().model, str(path))
            self.click_confirmation(self.page.local_clear, "确认取消选用", accept=True)
            self.wait()
            self.assertEqual(self.panel.options().model, self.saved.model)

    def test_configuration_only_and_repair(self):
        page = self.page

        def enter(dialog):
            self.assertEqual(dialog.key.echoMode(), QLineEdit.Password)
            dialog.save.click()
            self.assertTrue(dialog.error.text())
            QTest.keyClicks(dialog.key, "test-key")
            self.assertFalse(dialog.error.text())
            dialog.prompt.setPlainText("提示")
            dialog.save.click()
            return dialog.result()

        with (
            patch.object(OnlineDialog, "exec", enter),
            patch("core.client.model_page.confirm", return_value=True),
        ):
            page.configure.click()
        self.wait()
        self.assertEqual(online.load(), ("test-key", "提示"))
        self.assertEqual(self.panel.options(), self.saved)
        self.app.apply_settings.assert_not_called()
        self.assertTrue(page.use_online.isEnabled())
        online.CONFIG.write_bytes(b"broken")
        page.scan()
        self.wait()
        self.assertIn("配置无效", page.online_state.text())
        self.assertFalse(page.use_online.isEnabled())
        self.assertTrue(page.delete_online.isEnabled())
        self.click_confirmation(page.delete_online, "删除本机配置")
        self.assertTrue(online.CONFIG.exists())
        self.click_confirmation(page.delete_online, "删除本机配置", accept=True)
        self.wait()
        self.assertFalse(online.CONFIG.exists())
        self.assertTrue(page.configure.isEnabled())
        self.assertFalse(page.delete_online.isEnabled())

    def test_apply_only_confirmation_including_import(self):
        online.save("test-key")
        self.page.scan()
        self.page.use_online.click()
        self.wait()
        self.assertFalse(self.page.delete_online.isEnabled())
        self.assertFalse(self.panel.controls["itn"].isEnabled())
        self.assertTrue(self.panel.controls["language"].isEnabled())
        options = replace(self.saved, model=online.ID)
        self.assertEqual(self.panel.options(), options)
        self.app.apply_settings.assert_not_called()
        with patch("core.client.panel.confirm", wraps=confirm) as prompt:
            self.panel.partial.click()
            prompt.assert_not_called()
            self.app.apply_settings.assert_called_once_with(
                options, ordinary=True, force=False
            )
            self.app.apply_settings.reset_mock()
            self.click_confirmation(self.panel.save, "启用线上识别")
            self.app.apply_settings.assert_not_called()
            self.click_confirmation(self.panel.discard, "放弃更改", accept=True)
            path = self.root / "import.json"
            options.export(path)
            with patch.object(
                QFileDialog, "getOpenFileName", return_value=(str(path), "")
            ):
                self.panel.import_pro()
            self.click_confirmation(self.panel.save, "启用线上识别", accept=True)
            self.assertEqual(prompt.call_count, 3)
            self.app.apply_settings.assert_called_once_with(
                options, ordinary=False, force=False
            )
        self.wait()

    def test_online_remains_active_until_commit(self):
        online.save("test-key")
        self.app.options = replace(self.saved, model=online.ID)
        self.panel.populate(self.app.options)
        self.fixture()
        self.page.scan()
        self.wait()
        self.page.choose.click()
        self.wait()
        self.assertFalse(self.page.delete_online.isEnabled())
        self.assertFalse(self.page.delete.isEnabled())
        self.assertTrue(self.panel.controls["itn"].isEnabled())
        for result in (None, "PARTIAL", "RESTORED"):
            if result:
                self.panel.applied(result)
            self.assertIn(online.NAME, self.panel.model_state.text())
            self.assertIn("上传", self.panel.model_state.text())
            self.assertIn(models.NAME, self.panel.pending_model.text())
        self.app.options = self.panel.options()
        self.panel.applied("COMMITTED")
        self.wait()
        self.assertNotIn("上传", self.panel.model_state.text())
        self.assertTrue(self.page.delete_online.isEnabled())
        with patch.dict(os.environ, CAPSWRITER_MODEL=self.saved.model):
            rows = discover(online.ID, online.ID, [], automatic=[])
        self.assertEqual([row[:2] for row in rows], [[self.saved.model, ["环境变量"]]])
        self.assertNotIn(online.ID, [row[0] for row in rows])

    def test_isolation_guard(self):
        from scripts.check_models import check

        with self.assertRaisesRegex(RuntimeError, "未隔离"):
            check(self.root)
