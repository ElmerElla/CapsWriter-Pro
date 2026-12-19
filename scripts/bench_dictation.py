"""Reproducible, local-only latency checks. No microphone, typing or API calls."""

import hashlib
import os
import statistics
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np

from core.client.output.processing import process
from core.server.worker import speech
from core.settings import Settings
from scripts.bench import samples, service


def measure(label, fn, inputs):
    times = []
    results = []
    for item in inputs:
        start = time.perf_counter()
        value = fn(item)
        times.append(1000 * (time.perf_counter() - start))
        results.append(value)
    print(
        label,
        "n",
        len(times),
        "median_ms",
        round(statistics.median(times), 5),
        "p95_ms",
        round(sorted(times)[(95 * len(times) - 1) // 100], 5),
        flush=True,
    )
    return results


def blocks(audio):
    """Match the recorder's 20 ms float32 buffers at 16 kHz."""
    return [audio[i : i + 320].copy() for i in range(0, len(audio), 320)]


def status_check():
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QApplication, QSystemTrayIcon

    from core import models, online, profiles
    from core.client.app import App
    from core.client.panel import Panel

    qt = QApplication.instance() or QApplication([])
    with (
        tempfile.TemporaryDirectory() as tmp,
        patch.object(online, "CONFIG", Path(tmp) / "openai.json"),
        patch.object(models, "LIST", Path(tmp) / "models.json"),
        patch("core.client.panel.devices", return_value={}),
    ):
        ref = profiles.save(dict(profiles.initial("groq"), key="test"))
        app = App.__new__(App)
        app.options = Settings(model=ref)
        app.paused, app.ready, app.phase = False, True, ""
        app.note, app.draft = "", None
        app.status = QAction("已就绪")
        app.tray = QSystemTrayIcon()
        app.panel = Panel(app)
        app.panel.show()
        qt.processEvents()
        sequence = ["正在听写", "正在识别", "已就绪"] * 40
        measure("panel_visible", app.show_status, sequence)
        assert app.panel.status.text().endswith("已就绪")
        app.panel.close()
        measure("panel_hidden", app.show_status, sequence)


def main():
    from core.client.output.result_processor import type_unicode

    audio = list(samples())
    print("input_sha256", hashlib.sha256(np.concatenate(audio)).hexdigest())
    options = Settings()
    start = time.perf_counter()
    worker = service(options)
    try:
        worker.start()
        print("ready_ms", round(1000 * (time.perf_counter() - start)))

        def request(item):
            i, data = item
            return worker.transcribe(
                str(i), data, 16000, deadline=time.monotonic() + 15
            )

        silence = np.zeros(3 * 16000, dtype="f")
        assert not request((-1, blocks(silence)))
        results = measure("local_asr", request, enumerate(map(blocks, audio)))
        assert all(results)
        print("text_sha256", hashlib.sha256("\n".join(results).encode()).hexdigest())
        for seconds in (3, 30):
            quiet = blocks(np.zeros(seconds * 16000, dtype="f"))
            assert not any(
                measure(f"quiet_{seconds}s", request, enumerate([quiet] * 20))
            )
    finally:
        worker.close()

    assert not any(measure("silence_vad", speech, [silence] * 100))
    assert all(measure("voice_vad", speech, audio * 5))
    hot = Settings(words="测试\n麦克风\n开会\n开发方案\n窗口\n输入框\n整理\n今天")
    process(results[0], hot)
    corrected = measure("hotwords", lambda s: process(s, hot), results * 5)
    print("corrected_sha256", hashlib.sha256("\n".join(corrected).encode()).hexdigest())
    for length in (15, 500):
        text = ("".join(results) * 3)[:length]
        measure(
            f"unicode_events_{len(text)}", lambda s: len(type_unicode(s)), [text] * 100
        )
    status_check()


if __name__ == "__main__":
    os.environ["QT_QPA_PLATFORM"] = "offscreen"
    main()
