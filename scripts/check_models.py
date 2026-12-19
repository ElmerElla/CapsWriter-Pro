"""Isolated control panel + real worker. No system hooks, microphone or user settings."""

import os
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import patch

from core.startup import TIMEOUT

OBSERVE = 15


def wait_application(controller, qt):
    """The candidate and the one possible recovery each have their own boot time."""
    phase = overdue = None
    while controller.phase:
        if controller.phase != phase:
            phase = controller.phase
            if phase in ("candidate", "recover"):
                deadline = controller.boot + TIMEOUT
                stop_waiting = deadline + OBSERVE
            else:
                deadline = stop_waiting = time.monotonic() + OBSERVE
        now = time.monotonic()
        if now >= stop_waiting:
            raise TimeoutError(f"{phase}: 未收到最终回执")
        qt.processEvents()
        # Give the controller time to clean up and recover, but never
        # turn a late startup into a passing result.
        if time.monotonic() >= deadline:
            overdue = phase
        time.sleep(0.02)
    if overdue:
        raise TimeoutError(f"{overdue}: 启动超时")


def check(root):
    from core import models, settings

    home = root / "CapsWriterPro"
    if (
        models.HOME != home
        or models.ROOT.resolve() != home / "models"
        or settings.STORE.resolve() != home / "settings.json"
    ):
        raise RuntimeError("验证环境未隔离，已停止模型检查")

    from dataclasses import replace
    from PySide6.QtWidgets import QApplication
    from core.client import app as m
    from core.settings import Settings
    from scripts.bench import service, samples

    qt = QApplication([])
    qt.setQuitOnLastWindowClosed(False)

    def wait(done, seconds=TIMEOUT + OBSERVE):
        deadline = time.monotonic() + seconds
        while not done():
            qt.processEvents()
            if time.monotonic() >= deadline:
                raise TimeoutError(controller.status.text(), controller.note)
            time.sleep(0.02)

    with (
        patch("core.client.panel.confirm", return_value=True),
        patch.object(m, "conflict", return_value=False),
        patch.object(m.keys, "Hooks"),
        patch.object(m.keys, "check"),
        patch.object(m, "AudioStreamManager"),
        patch.object(m, "Service", service),
        patch("core.client.panel.devices", return_value={}),
    ):
        if "--download" not in sys.argv:
            folder = Path(sys.argv[sys.argv.index("--model") + 1]).resolve()
            models.validate(str(folder))
            models.save_list([str(folder)])
        controller = m.App()
        try:
            wait(lambda: controller.service is None or controller.ready)
            controller.open_panel()
            panel = controller.panel
            assert not controller.service and panel.nav.currentRow() == 1
            page = panel.model_page
            page.once = models.ROOT
            wait(lambda: not page.scanning)
            if "--download" in sys.argv:
                assert page.download.isEnabled(), page.space.text()
                with patch.object(page, "confirm_download", return_value=True):
                    page.download.click()
                last = -1

                def completed():
                    nonlocal last
                    progress = page.bar.value() // 10
                    if progress != last:
                        print(panel.note.text(), flush=True)
                        last = progress
                    return not page.running and not page.scanning

                wait(completed, 1800)
                print(panel.note.text(), flush=True)
                assert "已安装" in panel.note.text() and page.choose.isEnabled()
                (folder,) = models.packages()
                assert folder == models.target()
            else:
                assert not page.download.isEnabled() and not page.delete.isEnabled()
                assert not models.ROOT.exists()
                assert page.choose.isEnabled(), page.local_state.text()
            assert controller.options.model == panel.options().model
            page.choose.click()
            assert panel.options().model == str(folder)
            assert not (models.HOME / "settings.json").exists()
            good = replace(
                panel.options(),
                key="f8",
                language="zh",
                itn=False,
                server_words="测试\n#" + "验证" * 45000,
            )
            panel.populate(good)
            panel.save.click()
            panel.close()
            wait_application(controller, qt)
            print("apply", controller.note, flush=True)
            assert controller.ready and controller.options == Settings.load() == good

            bad = root / "bad"
            bad.mkdir()
            for name in models.FILES:
                (bad / name).write_bytes(b"invalid")
            draft = replace(good, model=str(bad), language="en", words="草稿")
            panel.show()
            wait(lambda: not page.scanning)
            assert "当前使用" in page.local_state.text(), page.local_state.text()
            assert not page.download.isEnabled() and not page.delete.isEnabled()
            print("active", page.local_state.text(), flush=True)
            panel.populate(draft)
            panel.save.click()
            panel.close()
            wait_application(controller, qt)
            print("rollback", controller.note, flush=True)
            assert controller.ready and Settings.load() == good
            panel.show()
            assert panel.options() == draft
            panel.discard.click()
            assert panel.options() == good
            result = controller.service.transcribe(
                "check", [next(samples())], 16000, deadline=time.monotonic() + 15
            )
            assert result.strip()
            print("post-recovery SAPI length", len(result), flush=True)

            controller.pause()
            panel.populate(replace(good, language="en"))
            panel.save.click()
            wait_application(controller, qt)
            assert (
                not controller.service
                and controller.paused
                and Settings.load().language == "en"
            )
            print("pause", controller.note, flush=True)
            controller.retry()
            wait(lambda: controller.ready or controller.service is None)
            assert controller.ready
            print("resume OK", flush=True)
        finally:
            controller.quit()


if __name__ == "__main__":
    if "--download" not in sys.argv and "--model" not in sys.argv:
        raise SystemExit("Specify --download or --model DIRECTORY")
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory) / "CapsWriterPro"
        home.mkdir()
        # Do not discover a real CapsWriter-Offline installation in the user's profile.
        offline = Path(directory) / "offline"
        offline.mkdir()
        (home / "offline-root.txt").write_text(str(offline), "utf8")
        os.environ.update(
            LOCALAPPDATA=directory,
            CAPSWRITER_MODEL=str(Path(directory) / "missing"),
            QT_QPA_PLATFORM="offscreen",
        )
        check(Path(directory))
