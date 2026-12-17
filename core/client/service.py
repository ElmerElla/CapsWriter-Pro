import base64
import json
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

from core.protocol import AudioMessage, RecognitionMessage


class Service:
    def __init__(self):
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
            self.process.stdin.write(self.key.encode())
            self.process.stdin.close()
        except Exception:
            self.process.kill()
            self.close()
            raise

    def start(self):
        self.port = int(self.process.stdout.readline())
        self.ws = connect(
            f"ws://127.0.0.1:{self.port}",
            proxy=None,
            compression=None,
            open_timeout=4,
            close_timeout=1,
        )
        self.ws.send(self.key)
        if self.ws.recv(timeout=4) != "ready":
            raise ConnectionError

    def transcribe(self, task, blocks, rate, *, deadline):
        import numpy as np
        import soxr

        samples = soxr.resample(np.concatenate(blocks), rate, 16000)
        request = AudioMessage(
            task, "mic", base64.b64encode(samples.tobytes()).decode(), True, time.time()
        )
        if time.monotonic() >= deadline:
            raise TimeoutError
        self.ws.send(request.to_json())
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
            return result.text

    def close(self):
        self.job.Close()
        self.process.wait(timeout=3)
        self.process.stdout.close()
        if hasattr(self, "ws"):
            self.ws.close()
