"""Five cycles with the packaged worker and an isolated app. No global hooks or microphone."""

import socket
import time
from unittest.mock import patch

import psutil
from PySide6.QtWidgets import QApplication

from core.client import app as m
from scripts.bench import service
from core.startup import TIMEOUT


def wait(cond):
    start = time.monotonic()
    while not cond():
        app.processEvents()
        if not panel.service:
            raise RuntimeError(panel.status.text())
        if time.monotonic() - start > TIMEOUT + 15:
            raise TimeoutError(panel.status.text())
        time.sleep(0.005)


if __name__ == "__main__":
    app = QApplication([])
    with (
        patch.object(m, "conflict", return_value=False),
        patch.object(m.keys, "Hooks"),
        patch.object(m.keys, "available", return_value=True),
        patch.object(m, "AudioStreamManager"),
        patch.object(m, "Service", service),
    ):
        for i in range(5):
            t = time.monotonic()
            panel = m.App()
            try:
                wait(lambda: panel.ready)
                if i == 0:
                    pid = panel.service.process.pid
                    panel.service.process.kill()
                    wait(lambda: panel.ready and panel.service.process.pid != pid)
                    assert not psutil.pid_exists(pid)
                    print("restarted")
                child = panel.service
                assert panel.tray.isVisible() and not panel.overlay.isVisible()
            finally:
                panel.quit()
                panel.deleteLater()
                app.processEvents()
            with socket.socket() as probe:
                probe.settimeout(0.1)
                assert probe.connect_ex(("127.0.0.1", child.port)) != 0
            assert child.process.poll() is not None
            print(i + 1, round(time.monotonic() - t, 2), flush=True)
