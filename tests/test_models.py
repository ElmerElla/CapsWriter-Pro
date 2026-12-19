import hashlib
import io
import tempfile
import zipfile
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np

from core import catalog, models, probe
from core.client.model_dialog import discover
from core.server.inference.decoder import SenseVoiceDecoder
from core.server.worker import sample
from core.settings import LANGUAGES, Settings


class ModelTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.folder = self.root / "中文 目录"
        self.folder.mkdir()
        self.config = self.root / "settings.json"
        self.enterContext(patch.object(models, "LIST", self.root / "models.json"))
        self.enterContext(patch.object(models, "ROOT", self.root / "models"))

    def test_discovery(self):
        folder = str(self.folder)
        self.assertEqual(len(models.inspect(folder)[0]), 3)
        for name in models.FILES:
            (self.folder / name).touch()
        self.assertTrue(all("空文件" in e for e in models.inspect(folder)[0]))
        for name in models.FILES:
            (self.folder / name).write_bytes(b"abc")
        with patch.dict("os.environ", CAPSWRITER_MODEL=folder):
            rows = discover(folder, folder.upper(), [folder.replace("\\", "/")])
        self.assertEqual(rows[0][1], ["配置", "表单", "环境变量", "手动"])
        self.assertEqual(rows[0][2:], [[], 9])

    def test_ordinary_only(self):
        old = Settings(model=str(self.folder))
        draft = replace(old, model="Z:/missing", language="yue", hold=401, paste=True)
        with self.assertRaises(ValueError):
            draft.save(self.config)
        result = old.save_ordinary(draft, self.config)
        self.assertEqual(result, replace(old, hold=401, paste=True))
        self.assertEqual(Settings.load(self.config), result)
        before = self.config.read_bytes()
        with self.assertRaises(ValueError):
            result.save_ordinary(replace(draft, replacements="( = a"), self.config)
        with (
            patch.object(Path, "replace", side_effect=OSError),
            self.assertRaises(OSError),
        ):
            result.save_ordinary(old, self.config)
        self.assertEqual(before, self.config.read_bytes())

    def test_catalog(self):
        folder = str(self.folder)
        models.LIST.write_bytes(b"bad")
        self.assertEqual(models.read_list(), ([], True))
        models.save_list([folder, folder.upper()])
        self.assertEqual(next(self.root.glob("*.bak")).read_bytes(), b"bad")
        with self.assertRaises(ValueError):
            models.save_list([], [folder])
        self.assertEqual(models.read_list(), ([folder], False))
        self.assertFalse(self.config.exists())

    def test_probes(self):
        for lang in LANGUAGES:
            self.assertTrue(sample(lang).size)
        with self.assertRaisesRegex(ValueError, "验证语音"):
            probe.read("auto", self.root)
        (self.root / "NOTICE.txt").write_bytes((probe.ROOT / "NOTICE.txt").read_bytes())
        (self.root / "zh.pcm").write_bytes(bytes(93316))
        with self.assertRaisesRegex(ValueError, "验证语音"):
            probe.read("auto", self.root)

    def test_bad_ids_even_beyond_greedy(self):
        decoder = SenseVoiceDecoder.__new__(SenseVoiceDecoder)
        sp = Mock()
        sp.get_piece_size.return_value = 5
        indices = np.zeros((1, 6, 3), dtype="int64")
        decoder.forward = Mock(return_value=(indices.astype("f"), indices))
        self.assertEqual(decoder.decode_all(None, sp, top_k=3)[0], [])
        for column, value in ((0, 5), (1, -1), (2, 6)):
            indices.fill(0)
            indices[0, 5, column] = value
            with self.assertRaises(ValueError):
                decoder.decode_all(None, sp, top_k=3)

    def package(self, extra=False):
        self.enterContext(
            patch.object(
                Settings, "load", return_value=Settings(model="openai:gpt-transcribe")
            )
        )
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w") as z:
            z.writestr(models.PREFIX, b"")
            z.writestr(models.PREFIX + "fixture", b"abc")
            if extra:
                z.writestr("../unsafe", b"bad")
        raw = data.getvalue()
        data.seek(0)
        data.geturl = lambda: models.URL
        self.enterContext(
            patch.object(models, "ARCHIVE", (len(raw), hashlib.sha256(raw).hexdigest()))
        )
        self.enterContext(
            patch.object(
                models, "FILES", {"fixture": (3, hashlib.sha256(b"abc").hexdigest())}
            )
        )
        self.enterContext(patch("urllib.request.urlopen", return_value=data))

    def test_managed_does_not_access_listed_volumes(self):
        with patch.object(Path, "resolve", side_effect=AssertionError):
            for root in (models.ROOT, self.root / "packages"):
                self.assertTrue(models.managed(root))
                self.assertTrue(models.managed(str(root / "name").upper()))
                self.assertFalse(models.managed(root / ".." / "external"))
            self.assertFalse(models.managed(self.root / "models2"))
            self.assertFalse(models.managed(r"\\server\share\external"))
            self.assertFalse(models.managed("openai:gpt-transcribe", resolve=True))

    def test_named_install_and_temporary_files(self):
        self.package()
        destination = self.root / "models" / "SenseVoice Small"
        self.assertEqual(models.target(), destination)

        def progress(*args):
            self.assertEqual(list(models.ROOT.iterdir()), [])
            self.assertTrue(list(self.root.glob(".stage-*")))

        self.assertEqual(models.install(progress, lambda: False), destination)
        self.assertEqual(list(models.ROOT.iterdir()), [destination])
        self.assertEqual(models.packages(), [destination])
        self.assertEqual(list(self.root.glob(".stage-*")), [])
        with patch("urllib.request.urlopen") as request:
            with self.assertRaisesRegex(ValueError, "已安装"):
                models.install(Mock(), lambda: False)
            request.assert_not_called()
        with patch.object(
            tempfile, "NamedTemporaryFile", wraps=tempfile.NamedTemporaryFile
        ) as temporary:
            models.uninstall(destination, ["openai:gpt-transcribe"])
            self.assertEqual(temporary.call_args.kwargs["dir"], self.root)
        self.assertEqual(list(models.ROOT.iterdir()), [])

    def test_shared_offline_models_only_manages_new_pro_packages(self):
        self.package()
        original = self.root / "CapsWriter-Offline"
        self.enterContext(patch("core.settings.offline_root", return_value=original))
        shared = original / "models"
        existing = shared / "SenseVoice-Small"
        existing.mkdir(parents=True)
        weight = existing / "model.onnx"
        weight.write_bytes(b"original")
        registered = original / "自定义模型"
        catalog.register(catalog.selection(registered, "P"))
        for path in (
            self.root,
            original,
            existing,
            existing / "nested",
            registered / "nested",
        ):
            with self.subTest(path=path), self.assertRaises(ValueError):
                catalog.remember(path, True)

        catalog.remember(shared, True)
        package = models.install(Mock(), lambda: False)
        self.assertEqual(package, shared / models.NAME)
        self.assertEqual(models.packages(), [package])
        self.assertFalse(models.managed(existing, resolve=True))
        with self.assertRaises(ValueError):
            models.uninstall(existing, [])
        catalog.remember(models.ROOT, True)
        models.uninstall(package, [])
        self.assertEqual(list(shared.iterdir()), [existing])
        self.assertEqual(weight.read_bytes(), b"original")

    def test_download_to_custom_offline_subfolders(self):
        original = self.root / "CapsWriter-Offline"
        self.enterContext(patch("core.settings.offline_root", return_value=original))
        for folder in (
            original / "test",
            original / "中文 目录" / "new",
            original / "models" / "backup",
        ):
            with self.subTest(folder=folder):
                self.package()
                folder.mkdir(parents=True)
                keep = folder / "keep.txt"
                keep.write_bytes(b"keep")
                catalog.remember(folder, True)
                package = models.install(Mock(), lambda: False)
                self.assertEqual(package, folder / models.NAME)
                self.assertTrue(models.owned(package))
                with self.assertRaises(ValueError):
                    catalog.remember(package / "nested", True)
                models.uninstall(package, [])
                self.assertEqual(list(folder.iterdir()), [keep])
                self.assertEqual(keep.read_bytes(), b"keep")

    def test_name_collision_preserves_external_files(self):
        destination = models.target()
        destination.mkdir(parents=True)
        external = destination / "external"
        external.write_bytes(b"keep")
        with patch("urllib.request.urlopen") as request:
            with self.assertRaisesRegex(ValueError, "同名"):
                models.install(Mock(), lambda: False)
            request.assert_not_called()
        self.assertEqual(external.read_bytes(), b"keep")
        self.assertEqual(models.packages(), [])

    def test_concurrent_claim_of_target_is_not_overwritten(self):
        self.package()

        def claim_target(*args):
            models.target().mkdir(exist_ok=True)

        with self.assertRaises(FileExistsError):
            models.install(claim_target, lambda: False)
        self.assertEqual(list(models.target().iterdir()), [])
        self.assertEqual(list(self.root.glob(".stage-*")), [])

    def test_retry_uninstall_after_directory_is_locked(self):
        self.package()
        installed = models.install(Mock(), lambda: False)
        with patch.object(Path, "rmdir", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                models.uninstall(installed, [])
        self.assertEqual(list(installed.iterdir()), [installed / models.RECEIPT])
        self.assertEqual(models.packages(), [installed])
        models.uninstall(installed, [])
        self.assertEqual(list(models.ROOT.iterdir()), [])

    def legacy_install(self):
        import win32crypt

        self.package()
        legacy = self.root / "packages" / f"sensevoice-{models.VERSION}-old"
        legacy.mkdir(parents=True)
        (legacy / "fixture").write_bytes(b"abc")
        token = win32crypt.CryptProtectData(
            models.receipt(legacy, legacy), "CapsWriterPro", None, None, None, 1
        )
        (legacy / models.RECEIPT).write_bytes(token)
        return legacy

    def test_legacy_install_is_discovered_in_place(self):
        legacy = self.legacy_install()
        token = (legacy / models.RECEIPT).read_bytes()
        self.assertEqual(models.packages(), [legacy])
        with patch.object(models, "ROOT", legacy.parent):
            self.assertEqual(models.packages(), [legacy])
        with patch.object(Settings, "load", return_value=Settings(model=str(legacy))):
            installed = models.install(Mock(), lambda: False)
            self.assertCountEqual(models.packages(), [legacy, installed])
            with self.assertRaisesRegex(ValueError, "已配置"):
                models.uninstall(legacy, [])
            models.uninstall(installed, [])
        self.assertEqual(models.packages(), [legacy])
        self.assertEqual((legacy / models.RECEIPT).read_bytes(), token)
        self.assertEqual((legacy / "fixture").read_bytes(), b"abc")

    def test_remove_legacy_after_switch_to_named_install(self):
        legacy = self.legacy_install()
        installed = models.install(Mock(), lambda: False)
        with patch.object(
            Settings, "load", return_value=Settings(model=str(installed))
        ):
            models.uninstall(legacy, [])
            with self.assertRaisesRegex(ValueError, "已配置"):
                models.uninstall(installed, [])
        self.assertFalse(legacy.exists())
        self.assertEqual(models.packages(), [installed])
        self.assertEqual((installed / "fixture").read_bytes(), b"abc")

    def test_junction_root_does_not_interfere_with_other_root(self):
        import _winapi

        self.package()
        legacy = self.root / "packages"
        _winapi.CreateJunction(str(self.folder), str(legacy))
        self.addCleanup(legacy.rmdir)
        self.assertTrue(models.managed(self.folder, resolve=True))
        with patch.object(models, "ROOT", legacy):
            with self.assertRaisesRegex(ValueError, models.UNSAFE):
                models.available()
        installed = models.install(Mock(), lambda: False)
        self.assertEqual(models.packages(), [installed])
        self.assertEqual(list(self.folder.iterdir()), [])

    def test_install_and_uninstall(self):
        self.package()
        directory = models.install(Mock(), lambda: False)
        self.assertTrue(models.owned(directory))
        with self.assertRaises(ValueError):
            models.uninstall(directory, [str(directory).upper()])
        copied = self.root / "other"
        copied.mkdir()
        (copied / models.RECEIPT).write_bytes((directory / models.RECEIPT).read_bytes())
        with self.assertRaises(ValueError):
            models.uninstall(copied, [])
        extra = directory / "external"
        extra.write_bytes(b"keep")
        with self.assertRaises(ValueError):
            models.uninstall(directory, [])
        self.assertEqual(extra.read_bytes(), b"keep")
        extra.unlink()
        link = self.root / "link"
        link.hardlink_to(directory / "fixture")
        with self.assertRaises(ValueError):
            models.uninstall(directory, [])
        link.unlink()
        models.uninstall(directory, [])
        self.assertFalse(directory.exists())

    def test_unsafe_archive(self):
        self.package(extra=True)
        with self.assertRaises(ValueError):
            models.install(Mock(), lambda: False)
        self.assertEqual(list(models.ROOT.iterdir()), [])

    def test_resume(self):
        first, second = io.BytesIO(b"abc"), io.BytesIO(b"def")
        first.geturl = second.geturl = lambda: models.URL
        second.status = 206
        second.headers = {"Content-Range": "bytes 3-5/6"}
        with (
            patch("urllib.request.urlopen", side_effect=[first, second]) as open_url,
            patch.object(models, "ARCHIVE", (6, "")),
        ):
            self.assertEqual(b"".join(models.download(lambda: False)), b"abcdef")
            self.assertEqual(open_url.call_args.args[0].get_header("Range"), "bytes=3-")

    @staticmethod
    def response(data, content_range=None):
        stream = io.BytesIO(data)
        stream.geturl = lambda: models.URL
        stream.status = 206 if content_range else 200
        stream.headers = {"Content-Range": content_range} if content_range else {}
        return stream

    def test_resume_while_progressing_after_repeated_disconnects(self):
        chunk = 128 * 1024
        raw = b"".join(bytes([i]) * chunk for i in range(5))
        archive = (len(raw), hashlib.sha256(raw).hexdigest())
        requests = []

        def connect(request, timeout):
            self.assertLess(timeout, 30)
            requests.append(request.get_header("Range"))
            if len(requests) in (2, 3, 5, 6):
                raise TimeoutError
            start = int(requests[-1][6:-1]) if requests[-1] else 0
            span = f"bytes {start}-{len(raw) - 1}/{len(raw)}" if start else None
            return self.response(raw[start : start + chunk], span)

        target = self.root / "archive"
        with (
            patch("urllib.request.urlopen", side_effect=connect),
            patch.object(models, "ARCHIVE", archive),
        ):
            models.transfer(
                models.download(lambda: False), target, archive, lambda: False, Mock()
            )
        self.assertEqual(target.read_bytes(), raw)
        self.assertEqual(len(requests), 9)

    def test_resume_stall_and_connection_limits(self):
        for chunk, budget in ((0, 3), (1, 3), (128 * 1024, 64)):
            with self.subTest(chunk=chunk):
                size = models.ARCHIVE[0]
                responses = [
                    self.response(
                        bytes(chunk),
                        f"bytes {start}-{size - 1}/{size}" if start else None,
                    )
                    for start in (i * chunk for i in range(budget))
                ]
                with patch("urllib.request.urlopen", side_effect=responses) as request:
                    with self.assertRaisesRegex(ValueError, "下载不完整"):
                        list(models.download(lambda: False))
                    self.assertEqual(request.call_count, budget)

    def test_cancel_and_timeout_stop_resumption(self):
        for reason in ("已取消", "下载超时"):
            with (
                self.subTest(reason=reason),
                patch(
                    "urllib.request.urlopen", return_value=self.response(b"abc")
                ) as request,
                patch("time.monotonic", return_value=0) as clock,
            ):
                cancel = False
                chunks = models.download(lambda: cancel)
                self.assertEqual(next(chunks), b"abc")
                cancel = reason == "已取消"
                clock.return_value = 1801
                with self.assertRaisesRegex(ValueError, reason):
                    next(chunks)
                self.assertEqual(request.call_count, 1)

    def test_invalid_responses_are_not_retried(self):
        for header in (
            None,
            "bytes 2-5/6",
            "bytes 3-6/6",
            "bytes 3-5/7",
            "bytes 3-2/6",
            "bytes 3-4/6",
        ):
            with (
                self.subTest(header=header),
                patch(
                    "urllib.request.urlopen",
                    side_effect=[self.response(b"abc"), self.response(b"def", header)],
                ),
                patch.object(models, "ARCHIVE", (6, "")),
                self.assertRaisesRegex(ValueError, "续传"),
            ):
                list(models.download(lambda: False))
        for url, error in (("http://example.com", "不安全"), (models.URL, "超出")):
            stream = self.response(b"abcdefg")
            stream.geturl = lambda: url
            with (
                patch("urllib.request.urlopen", return_value=stream) as request,
                patch.object(models, "ARCHIVE", (6, "")),
                self.assertRaisesRegex(ValueError, error),
            ):
                list(models.download(lambda: False))
            self.assertEqual(request.call_count, 1)

    def test_cancel_or_bad_hash(self):
        with (
            patch.object(models, "available", return_value=0),
            self.assertRaises(ValueError),
        ):
            models.install(Mock(), lambda: False)
        self.package()
        with self.assertRaisesRegex(ValueError, "取消"):
            models.install(Mock(), lambda: True)
        self.package()
        with (
            patch.object(models, "ARCHIVE", (models.ARCHIVE[0], "wrong")),
            self.assertRaisesRegex(ValueError, "校验"),
        ):
            models.install(Mock(), lambda: False)
        self.assertEqual(list(models.ROOT.iterdir()), [])

    def test_missing_file_without_uninstall_evidence_is_not_recoverable(self):
        self.package()
        directory = models.install(Mock(), lambda: False)
        (directory / "fixture").unlink()
        with self.assertRaisesRegex(ValueError, models.UNSAFE):
            models.uninstall(directory, [])
        self.assertTrue((directory / models.RECEIPT).exists())
