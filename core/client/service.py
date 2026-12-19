import json
import queue
import secrets
import subprocess
import sys
import threading
import time
from pathlib import Path

import win32api
import win32con
import win32job
from websockets.sync.client import connect

from core import online
from core.protocol import PCM_PROTOCOL, AudioMessage, RecognitionMessage
from core.settings import Settings
from core.startup import ERRORS, MAX_OPTIONS, TIMEOUT, WIRE
from core.voice import below_speech_floor


class Service:
    online = False

    def __init__(self, options=None):
        self.deadline = time.monotonic() + TIMEOUT
        options = options or Settings.load()
        self.online = online.is_online(options.model)
        self.payload = json.dumps(
            {k: getattr(options, k) for k in WIRE}, ensure_ascii=False
        ).encode()
        if len(self.payload) > MAX_OPTIONS:
            raise ValueError("识别配置超过 8 MiB，请缩短模型热词")
        self.request_lock = threading.Lock()
        self.job = win32job.CreateJobObject(None, "")
        kind = win32job.JobObjectExtendedLimitInformation
        info = win32job.QueryInformationJobObject(self.job, kind)
        info["BasicLimitInformation"]["LimitFlags"] |= (
            win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        )
        win32job.SetInformationJobObject(self.job, kind, info)
        cmd = [sys.executable]
        if not getattr(sys, "frozen", False):
            cmd.append(str(Path(__file__).resolve().parents[2] / "main.py"))
        self.process = subprocess.Popen(
            cmd + ["--worker"],
            creationflags=subprocess.CREATE_NO_WINDOW,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
        )
        try:
            handle = win32api.OpenProcess(
                win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE,
                False,
                self.process.pid,
            )
            try:
                win32job.AssignProcessToJobObject(self.job, handle)
            finally:
                handle.Close()
            self.key = secrets.token_hex(32)

        except Exception:
            self.process.kill()
            self.close()
            raise

    def start(self):
        # A blocked pipe write/read must also respect the deadline in standalone tools.
        reply = queue.Queue(1)

        def exchange():
            try:
                with self.process.stdin as pipe:
                    pipe.write(
                        self.key.encode()
                        + len(self.payload).to_bytes(4, "little")
                        + self.payload
                    )
                line = self.process.stdout.readline(64).strip().decode("ascii")
            except (OSError, ValueError):
                line = ""
            reply.put(line)

        def remaining():
            seconds = self.deadline - time.monotonic()
            if seconds <= 0:
                raise TimeoutError
            return seconds

        threading.Thread(target=exchange, daemon=True).start()
        try:
            try:
                line = reply.get(timeout=remaining())
            except queue.Empty:
                raise TimeoutError from None
            if not line.isdecimal():
                raise ValueError(ERRORS.get(line, "识别进程启动时退出"))
            self.port = int(line)
            self.ws = connect(
                f"ws://127.0.0.1:{self.port}",
                proxy=None,
                compression=None,
                subprotocols=[PCM_PROTOCOL],
                open_timeout=min(4, remaining()),
                close_timeout=1,
            )
            self.ws.send(self.key)
            if self.ws.recv(timeout=min(4, remaining())) != "ready":
                raise ConnectionError
            remaining()
        except Exception:
            if self.process.poll() is None:
                self.process.kill()
            self.process.wait(timeout=3)
            raise

    def transcribe(self, task, blocks, rate, *, deadline):
        import numpy as np

        if time.monotonic() >= deadline:
            raise TimeoutError
        if self.online and sum(map(len, blocks)) * 32000 > rate * (
            online.MAX_BYTES - 44
        ):
            raise online.Error("size")
        samples = blocks[0] if len(blocks) == 1 else np.concatenate(blocks)
        if rate != 16000:
            import soxr

            samples = soxr.resample(samples, rate, 16000)
        samples = np.ascontiguousarray(samples, dtype="<f4")
        binary = self.ws.subprotocol == PCM_PROTOCOL
        if binary and below_speech_floor(samples):
            if time.monotonic() >= deadline:
                raise TimeoutError
            return ""
        request = AudioMessage(
            task,
            "mic",
            memoryview(samples),
            True,
            time.time(),
            deadline=deadline,
        )
        payload = request.to_binary() if binary else request.to_json()
        if time.monotonic() >= deadline:
            raise TimeoutError
        self.ws.send(payload)
        del payload, request, samples
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError
            reply = self.ws.recv(timeout=remaining)
            result = RecognitionMessage.from_dict(json.loads(reply))
            # A cancelled request may have timed out before its reply arrived.
            if result.task_id != task:
                continue
            if not result.is_final:
                raise ValueError
            if result.error:
                raise online.Error(result.error)
            return result.text

    def close(self):
        self.job.Close()
        self.process.wait(timeout=3)
        self.process.stdout.close()
        if hasattr(self, "ws"):
            self.ws.close()
