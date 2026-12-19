"""Opt-in OpenAI transcription. Credentials never enter Settings or IPC."""

import base64
import http.client
import io
import json
import math
import secrets
import socket
import threading
import time
import wave
from concurrent.futures import Future, wait
from contextlib import closing, contextmanager

import win32con
import win32crypt
import win32event

from core import models, profiles
from core.startup import ONLINE_CONFIG_ERROR as CONFIG_ERROR

ID = "openai:gpt-transcribe"
NAME = "OpenAI · gpt-transcribe"
CONFIG = models.HOME / "openai.json"
_EVENT_PREFIX = "Local\\CapsWriterPro."
MAX_BYTES = 25_000_000
_MAX_REPLY = 1 << 20
_CONNECT_SLOTS = threading.BoundedSemaphore(2)
ERRORS = {
    "config": CONFIG_ERROR,
    "auth": "在线识别失败，请检查 API 密钥和模型权限",
    "limit": "在线识别失败，请检查额度或稍后重试",
    "size": "录音超过接口大小限制，请分段听写",
    "timeout": "识别超时",
    "cancel": "已取消",
    "network": "在线识别失败，请检查网络或稍后重试",
    "response": "在线识别失败，请检查模型权限或稍后重试",
}


class Error(Exception):
    def __init__(self, code):
        self.code = code if code in ERRORS else "response"
        super().__init__(ERRORS[self.code])


def _validated(key, prompt):
    if not isinstance(key, str) or not key.strip():
        raise ValueError("请输入 OpenAI API 密钥")
    key = key.strip()
    if not key.isascii() or not key.isprintable() or " " in key:
        raise ValueError("API 密钥格式无效")
    if not isinstance(prompt, str):
        raise ValueError("提示词格式无效")
    return key, prompt


def save(key, prompt=""):
    values = _validated(key, prompt)
    try:
        # CRYPTPROTECT_UI_FORBIDDEN, current Windows user (no LOCAL_MACHINE).
        blob = win32crypt.CryptProtectData(
            json.dumps(values).encode(), NAME, None, None, None, 1
        )
        models.atomic_json(CONFIG, {"dpapi": base64.b64encode(blob).decode()})
    except Exception:
        raise OSError("无法加密或保存在线配置") from None


def load() -> tuple[str, str]:
    try:
        blob = base64.b64decode(json.loads(CONFIG.read_bytes())["dpapi"], validate=True)
        _, data = win32crypt.CryptUnprotectData(blob, None, None, None, 1)
        values = json.loads(data)
        if not isinstance(values, list):
            raise ValueError
        key, prompt = values
        return _validated(key, prompt)
    except Exception:
        raise ValueError(CONFIG_ERROR) from None


def delete():
    CONFIG.unlink(missing_ok=True)


def cancellation(task):
    # One manual-reset event per dictation. A missing event also means cancelled.
    return win32event.CreateEvent(None, True, False, _EVENT_PREFIX + task)


def _wav(samples):
    import numpy as np

    if 44 + len(samples) * 2 > MAX_BYTES:
        raise Error("size")
    audio = io.BytesIO()
    with wave.open(audio, "wb") as wav:
        wav.setparams((1, 2, 16000, 0, "NONE", ""))
        wav.writeframes((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes())

    return audio.getvalue()


def _multipart(samples, language, prompt):
    audio = _wav(samples)
    boundary = secrets.token_hex(24)
    fields = {"model": "gpt-transcribe"}
    if language in ("zh", "en", "ja", "ko"):
        fields["languages[]"] = language
    if prompt:
        fields["prompt"] = prompt
    prefix = f"--{boundary}\r\nContent-Disposition: form-data; "
    parts = [
        f'{prefix}name="{name}"\r\n\r\n{value}\r\n'.encode()
        for name, value in fields.items()
    ]
    parts.extend(
        (
            f'{prefix}name="file"; filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode(),
            audio,
            f"\r\n--{boundary}--\r\n".encode(),
        )
    )
    return boundary, b"".join(parts)


def is_online(value):
    return value == ID or value.startswith("cloud:")


def validate(ref):
    if ref == ID:
        return load()
    profiles.check(profiles.load(ref))


def _dial(ready, timeout, endpoint=None):
    """Connect only. This thread never receives credentials or audio."""
    try:
        conn = (
            profiles.PublicHTTPS(endpoint.hostname, endpoint.port, timeout=timeout)
            if endpoint
            else http.client.HTTPSConnection("api.openai.com", timeout=timeout)
        )
        try:
            conn.connect()
        except Exception:
            conn.close()
            raise
    except Exception as exc:
        ready.set_exception(exc)
    else:
        ready.set_result(conn)
    finally:
        _CONNECT_SLOTS.release()


def _connect(remaining, endpoint=None):
    # DNS can outlive the socket timeout. Allow a new task while one call is
    # stuck, but fail fast if both slots are occupied.
    ready = Future()
    thread = threading.Thread(
        target=_dial, args=(ready, remaining(), endpoint), daemon=True
    )
    if not _CONNECT_SLOTS.acquire(blocking=False):
        raise Error("network")
    try:
        thread.start()
    except Exception:
        _CONNECT_SLOTS.release()
        raise

    def discard(result):
        if result.exception() is None:
            result.result().close()

    try:
        while not ready.done():
            wait([ready], timeout=min(0.05, remaining()))
    except Error:
        # Also covers a race where connect finished just before cancellation.
        ready.add_done_callback(discard)
        raise
    return ready.result()


@contextmanager
def _interruptible(sock, cancel, remaining):
    """Bound the entire exchange even when each socket read makes progress."""
    remaining()
    done = win32event.CreateEvent(None, True, False, None)

    def watch():
        try:
            while True:
                timeout = math.ceil(remaining() * 1000)
                result = win32event.WaitForMultipleObjects(
                    (done, cancel), False, timeout
                )
                if result == win32event.WAIT_OBJECT_0:
                    return
                # Windows can finish a timed wait just before the monotonic
                # deadline. Recheck it before closing the live socket.
                if result != win32event.WAIT_TIMEOUT:
                    break
        except Error:
            pass  # Already cancelled or expired before the watcher started.
        try:
            # On Windows shutdown() needn't wake select(), and close() defers
            # while HTTPResponse holds a makefile(). Close this handle exactly once.
            handle = sock.detach()
            if handle != -1:
                socket.close(handle)
        except OSError:
            pass  # The response already closed the connection.

    watcher = threading.Thread(target=watch)
    try:
        watcher.start()
        try:
            yield
        finally:
            win32event.SetEvent(done)
            watcher.join()
            remaining()  # Translate any interrupted I/O to cancellation or timeout.
    finally:
        done.Close()


def transcribe(samples, language, task, deadline, ref=ID, profile=None):
    try:
        event = win32event.OpenEvent(win32con.SYNCHRONIZE, False, _EVENT_PREFIX + task)
    except Exception:
        raise Error("cancel") from None

    def remaining():
        if win32event.WaitForSingleObject(event, 0) != win32event.WAIT_TIMEOUT:
            raise Error("cancel")
        # Leave room for local processing and writing to the editor.
        seconds = deadline - time.monotonic() - 1
        if seconds <= 0:
            raise Error("timeout")
        return seconds

    try:
        remaining()
        endpoint = None
        path = "/v1/audio/transcriptions"
        try:
            if profile is None and ref != ID:
                profile = profiles.load(ref)
            if profile is not None:
                endpoint = profiles.check(profile)
                path, headers, body = profiles.request(profile, _wav(samples), language)
            else:
                key, prompt = load()
                boundary, body = _multipart(samples, language, prompt)
                headers = {
                    "Authorization": "Bearer " + key,
                    "Content-Type": "multipart/form-data; boundary=" + boundary,
                }
        except ValueError:
            raise Error("config") from None
        # Direct HTTPSConnection performs neither redirects nor request retries.
        with closing(_connect(remaining, endpoint)) as conn:
            with _interruptible(conn.sock, event, remaining):
                conn.sock.settimeout(remaining())
                conn.request("POST", path, body, headers)
                with conn.getresponse() as reply:
                    if reply.status in (401, 403):
                        raise Error("auth")
                    if reply.status == 429:
                        raise Error("limit")
                    if reply.status == 413:
                        raise Error("size")
                    if reply.status != 200:
                        raise Error("response")
                    data = reply.read(_MAX_REPLY + 1)
        if len(data) > _MAX_REPLY:
            raise Error("response")
        if profile is not None:
            return profiles.result(profile, data)
        text = json.loads(data)["text"]
        if not isinstance(text, str):
            raise Error("response")
        return text.strip()
    except Error:
        raise
    except TimeoutError:
        raise Error("timeout") from None
    except (OSError, http.client.HTTPException):
        raise Error("network") from None
    except Exception:
        raise Error("response") from None
    finally:
        event.Close()
