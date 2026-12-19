"""Isolated credentials, anonymous fixtures and a mocked HTTPS transport."""

import base64
import io
import json
import os
import runpy
import socket
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import wave
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np
import win32event

from core import models, online
from core.client.app import App
from core.client.service import Service
from core.client.state import ClientState
from core.protocol import AudioMessage, RecognitionMessage
from core.server import worker
from core.settings import Settings
from core.startup import WIRE
from scripts import bench


class OnlineTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(online, "CONFIG", self.root / "openai.json"))
        self.enterContext(patch.object(models, "ROOT", self.root / "models"))
        self.https = self.enterContext(patch("http.client.HTTPSConnection"))
        self.conn = self.https.return_value
        self.reply = self.conn.getresponse.return_value.__enter__.return_value
        self.reply.status = 200
        self.reply.read.return_value = b'{"text":" transcript "}'
        self.options = Settings(model=online.ID, language="zh")
        self.audio = np.zeros(3200, dtype="<f4")
        self.task = uuid.uuid4().hex
        self.deadline = time.monotonic() + 15

    def authorize(self):
        online.save("fake-key", "测试提示")
        event = online.cancellation(self.task)
        self.addCleanup(event.Close)
        return event

    def test_check_models_import_before_directory_isolation(self):
        code = """
import os, sys, scripts.check_models
from pathlib import Path
assert not {"core.models", "core.online", "core.settings"}.intersection(sys.modules)
os.environ["LOCALAPPDATA"] = sys.argv[1]
from core import models, online, settings
home = Path(sys.argv[1]) / "CapsWriterPro"
assert models.HOME == models.ROOT.parent == online.CONFIG.parent == settings.STORE.parent == home
"""
        subprocess.run(
            [sys.executable, "-c", code, str(self.root)],
            cwd=Path(__file__).resolve().parents[1],
            env=dict(os.environ, LOCALAPPDATA=str(self.root / "before")),
            check=True,
            timeout=10,
        )

    def test_private_storage_and_export(self):
        with self.assertRaises(ValueError):
            self.options.validate()
        for key in ("", "  ", "bad\r\nkey"):
            with self.assertRaises(ValueError):
                online.save(key)
        online.save("fake-key", "secret-prompt")
        self.assertEqual(online.load(), ("fake-key", "secret-prompt"))
        self.options.save(self.root / "settings.json")
        self.options.export(self.root / "export.json")
        for path in self.root.iterdir():
            self.assertNotIn(b"fake-key", path.read_bytes())
            self.assertNotIn(b"secret-prompt", path.read_bytes())
        self.assertEqual(Settings.load(self.root / "export.json"), self.options)
        for path in (
            online.CONFIG,
            self.root / online.ID,
            self.root / "models" / "out.json",
            self.root / "packages" / "out.json",
        ):
            with self.assertRaises(ValueError):
                self.options.export(path)
        with patch.object(Path, "replace", side_effect=OSError("new-key")):
            with self.assertRaises(OSError) as error:
                online.save("new-key")
            self.assertNotIn("new-key", str(error.exception))
        self.assertEqual(online.load(), ("fake-key", "secret-prompt"))
        online.CONFIG.write_bytes(b"corrupt")
        with self.assertRaises(ValueError):
            online.load()
        online.delete()
        self.assertFalse(online.CONFIG.exists())
        self.https.assert_not_called()

    def test_no_implicit_opt_in_or_bench_upload(self):
        with patch.dict(
            os.environ, CAPSWRITER_MODEL=online.ID, LOCALAPPDATA=str(self.root)
        ):
            self.assertNotEqual(
                runpy.run_path(str(Path(online.__file__).with_name("settings.py")))[
                    "Settings"
                ]().model,
                online.ID,
            )
        with (
            patch.object(Settings, "load", return_value=self.options),
            patch.object(bench, "Service") as start,
        ):
            for options in (None, self.options):
                with self.assertRaises(ValueError):
                    bench.service(options)
            start.assert_not_called()

    def test_startup_no_model_probe_or_request(self):
        online.save("fake-key")
        app = Mock(closing=False)
        payload = json.dumps({k: getattr(self.options, k) for k in WIRE}).encode()
        with (
            patch.object(worker.probe, "read") as probe,
            patch.object(models, "validate") as validate,
            patch.object(worker, "infer") as infer,
            patch.object(
                worker,
                "read_exact",
                side_effect=[b"x" * 64, len(payload).to_bytes(4, "little"), payload],
            ),
            patch("websockets.sync.server.serve") as serve,
            patch.object(worker.win32api, "GetStdHandle"),
            patch.object(worker.win32file, "WriteFile"),
        ):
            App.preflight(app, 1, self.options, "en")
            app.event.emit.assert_called_with(1, "preflight", "")
            App.request(app, app.service, None, self.options, False)
            app.event.emit.assert_called_with(app.service, "ready", None)
            worker.run()
            serve.assert_called_once()
            probe.assert_not_called()
            infer.assert_not_called()
            validate.assert_not_called()
        self.https.assert_not_called()

    def recognize(self):
        request = AudioMessage(
            self.task,
            "mic",
            base64.b64encode(self.audio.tobytes()).decode(),
            True,
            time.time(),
            deadline=self.deadline,
        )
        return worker.recognize(None, request, self.options)

    def test_profile_worker_with_mock_https(self):
        from core import profiles

        self.authorize()
        with patch.object(profiles, "PublicHTTPS", return_value=self.conn) as transport:
            for provider in ("groq", "silicon", "qwen", "custom"):
                d = profiles.initial(provider)
                d.update(
                    key="separate-key",
                    model=d["model"] or "speech",
                    url=d["url"].replace("{workspace}", "abc")
                    or "https://example.com/transcribe",
                )
                if provider == "custom":
                    d.update(
                        mode="JSON",
                        language_map={"zh": "zh-CN"},
                        body={"lang": "$language", "audio": "$base64"},
                    )
                self.options = Settings(model=profiles.save(d), language="zh")
                transport.reset_mock()
                self.assertEqual(self.recognize().text, "")
                transport.assert_not_called()
                self.reply.read.return_value = (
                    b'{"choices":[{"message":{"content":"ok"}}],"text":"ok"}'
                )
                with patch.object(worker, "speech", return_value=True):
                    self.assertEqual(self.recognize().text, "ok")
                self.assertEqual(
                    transport.call_args.args[0], profiles.check(d).hostname
                )
                method, path, body, headers = self.conn.request.call_args.args
                self.assertEqual((method, path), ("POST", profiles.check(d).path))
                self.assertEqual(headers["Authorization"], "Bearer separate-key")
                if provider == "custom":
                    self.assertEqual(json.loads(body)["lang"], "zh-CN")
                elif provider == "qwen":
                    self.assertEqual(json.loads(body)["asr_options"]["language"], "zh")
                else:
                    self.assertIn(d["model"].encode(), body)
        self.https.assert_not_called()

    def test_silence_then_speech_and_key_rotation(self):
        self.authorize()
        self.assertEqual(self.recognize().text, "")
        self.https.assert_not_called()
        with patch.object(worker, "speech", return_value=True):
            self.assertEqual(self.recognize().text, "transcript")
            self.https.assert_called_once()
            self.assertEqual(self.https.call_args.args, ("api.openai.com",))
            self.assertLessEqual(self.https.call_args.kwargs["timeout"], 14)
            method, path, body, headers = self.conn.request.call_args.args
            self.assertEqual((method, path), ("POST", "/v1/audio/transcriptions"))
            self.assertEqual(headers["Authorization"], "Bearer fake-key")
            boundary = headers["Content-Type"].split("boundary=")[1].encode()
            self.assertTrue(body.endswith(b"--" + boundary + b"--\r\n"))
            self.assertIn(b'name="model"\r\n\r\ngpt-transcribe', body)
            self.assertIn(b'name="languages[]"\r\n\r\nzh', body)
            self.assertIn("测试提示".encode(), body)
            with wave.open(io.BytesIO(body[body.index(b"RIFF") :])) as wav:
                self.assertEqual(wav.getparams()[:4], (1, 2, 16000, len(self.audio)))
            online.save("new-key")
            for language in ("auto", "yue"):
                self.options = Settings(model=online.ID, language=language)
                self.assertEqual(self.recognize().text, "transcript")
                _, _, body, headers = self.conn.request.call_args.args
                self.assertEqual(headers["Authorization"], "Bearer new-key")
                self.assertNotIn(b"languages", body)
                self.assertNotIn(b"prompt", body)
            online.delete()
            self.assertEqual(self.recognize().error, "config")
            self.assertEqual(self.conn.request.call_count, 3)

    @patch.object(worker, "speech", return_value=True)
    def test_stale_cancelled_or_too_large(self, _):
        self.assertEqual(self.recognize().error, "cancel")
        event = self.authorize()
        with patch.object(online, "MAX_BYTES", 100):
            self.assertEqual(self.recognize().error, "size")
        self.deadline -= 15
        self.assertEqual(self.recognize().error, "timeout")
        self.https.assert_not_called()
        self.deadline += 15
        self.conn.connect.side_effect = lambda: win32event.SetEvent(event)
        self.assertEqual(self.recognize().error, "cancel")
        self.conn.request.assert_not_called()

    @patch.object(worker, "speech", return_value=True)
    def test_abandon_pending_connection_then_reuse_worker(self, _):
        for code in ("cancel", "timeout"):
            self.task = uuid.uuid4().hex
            event = self.authorize()
            release = threading.Event()
            pending = Mock()
            threads = []

            def block():
                threads.append(threading.current_thread())
                if code == "cancel":
                    win32event.SetEvent(event)
                release.wait(3)

            pending.connect.side_effect = block
            self.https.side_effect = [pending, self.conn]
            self.deadline = time.monotonic() + (15 if code == "cancel" else 1.3)
            started = time.monotonic()
            try:
                self.assertEqual(self.recognize().error, code)
                self.task = uuid.uuid4().hex
                self.authorize()
                self.deadline = time.monotonic() + 15
                self.assertEqual(self.recognize().text, "transcript")
                self.assertLess(time.monotonic() - started, 1.5)
                pending.close.assert_not_called()
            finally:
                release.set()
                for thread in threads:
                    thread.join(timeout=1)
            pending.close.assert_called_once()
            pending.request.assert_not_called()

    @patch.object(worker, "speech", return_value=True)
    def test_bound_stuck_dns_threads(self, _):
        release = threading.Event()
        threads = []

        def block():
            threads.append(threading.current_thread())
            win32event.SetEvent(event)
            release.wait(3)

        self.conn.connect.side_effect = block
        try:
            for code in ("cancel", "cancel", "network"):
                self.task = uuid.uuid4().hex
                event = self.authorize()
                self.assertEqual(self.recognize().error, code)
            self.assertEqual(len(threads), 2)
            self.conn.request.assert_not_called()
        finally:
            release.set()
            for thread in threads:
                thread.join(timeout=1)
        self.conn.connect.side_effect = None
        self.assertEqual(self.recognize().text, "transcript")

    def test_early_wait_timeout_keeps_socket_open(self):
        with patch.object(
            win32event,
            "WaitForMultipleObjects",
            side_effect=[win32event.WAIT_TIMEOUT, win32event.WAIT_OBJECT_0],
        ) as wait:
            sock = Mock()
            sock.detach.return_value = -1
            with online._interruptible(sock, self.authorize(), lambda: 0.01):
                pass
            self.assertEqual(wait.call_count, 2)
            sock.detach.assert_not_called()

    @patch.object(worker, "speech", return_value=True)
    def test_interrupt_blocked_response_then_reuse_worker(self, _):
        for code in ("cancel", "timeout"):
            self.task = uuid.uuid4().hex
            event = self.authorize()
            # Model a blocking HTTPResponse with a local, idle socket pair.
            # The HTTPS request itself remains mocked.
            sock, peer = socket.socketpair()
            with (
                sock,
                peer,
                sock.makefile("rb") as stream,
                patch.object(self.conn, "sock", sock),
            ):

                def blocked_read(size):
                    sock.settimeout(2)
                    if code == "cancel":
                        threading.Timer(0.05, win32event.SetEvent, (event,)).start()
                    return stream.read(size)

                self.reply.read.side_effect = blocked_read
                self.deadline = time.monotonic() + (15 if code == "cancel" else 1.3)
                started = time.monotonic()
                self.assertEqual(self.recognize().error, code)
                self.assertLess(time.monotonic() - started, 1.5)
                self.assertEqual(sock.fileno(), -1)
                self.reply.read.side_effect = None
            self.task = uuid.uuid4().hex
            self.authorize()
            self.deadline = time.monotonic() + 15
            self.assertEqual(self.recognize().text, "transcript")

    @patch.object(worker, "speech", return_value=True)
    def test_controlled_failures_without_retry(self, _):
        self.authorize()
        self.reply.read.return_value = b'{"error":"fake-key"}'
        for status, code in (
            (200, "response"),
            (307, "response"),
            (401, "auth"),
            (429, "limit"),
        ):
            self.conn.request.reset_mock()
            self.reply.status = status
            result = self.recognize()
            self.assertEqual(
                (result.task_id, result.error, result.text), (self.task, code, "")
            )
            self.assertNotIn("fake-key", result.to_json())
            self.conn.request.assert_called_once()
        self.conn.request.side_effect = TimeoutError("fake-key")
        self.assertEqual(self.recognize().error, "timeout")

    def test_client_routes_error_only_to_active_task(self):
        state = ClientState()
        state.begin(time.monotonic() - 1)
        state.release(time.monotonic())
        service = Service.__new__(Service)
        service.online = True
        service.request_lock = threading.Lock()
        service.ws = Mock()
        service.ws.recv.side_effect = [
            RecognitionMessage(task, True, 1, 0, 0, 0, "", error=code).to_json()
            for task, code in (("old", "timeout"), (state.task, "auth"))
        ]
        app = Mock(
            service=service,
            state=state,
            closing=False,
            options=self.options,
            inflight=True,
        )
        App.request(app, service, state.task, [self.audio], 16000)
        payload = json.loads(service.ws.send.call_args.args[0])
        self.assertEqual(payload["deadline"], state.released + 15)
        app.event.emit.assert_called_once_with(
            service, "online_error", (state.task, online.ERRORS["auth"])
        )
        App.receive(app, service, "online_error", ("old", "timeout"))
        app.finish.assert_not_called()
        App.receive(app, *app.event.emit.call_args.args)
        app.finish.assert_called_once_with(online.ERRORS["auth"])
        self.assertFalse(app.inflight)
        app.failed.assert_not_called()

    @patch("core.client.app.background")
    def test_escape_or_ui_timeout_invalidates_upload(self, background):
        app = App.__new__(App)
        app.state = ClientState()
        app.options = self.options
        app.ready = True
        app.inflight = False
        app.audio = Mock(rate=16000)
        app.audio.end.return_value = [self.audio]
        app.hooks = Mock()
        app.overlay = Mock()
        app.service = Mock()
        app.show_status = Mock()
        app.failed = Mock()
        for escape in (True, False):
            app.state.begin(time.monotonic() - 1)
            self.task = app.state.task
            app.key("up", time.monotonic())
            self.assertIsNotNone(app.upload_cancel)
            if escape:
                app.key("cancel", "Esc")
            else:
                app.state.released -= 15
                app.tick()
            self.assertIsNone(app.upload_cancel)
            self.assertFalse(app.inflight)
            with patch.object(worker, "speech", return_value=True):
                self.assertEqual(self.recognize().error, "cancel")
        self.assertEqual(background.call_count, 2)
        app.failed.assert_not_called()
        self.https.assert_not_called()
