"""Interactive Windows smoke test. Requires original and Pro to be closed."""

import os
import subprocess
import time
from pathlib import Path

from core.startup import TIMEOUT

import pefile
import psutil
import win32api
import win32gui
import win32process

exe = Path(
    os.environ.get("CAPSWRITER_TEST_EXE", "dist/CapsWriterPro/CapsWriterPro.exe")
).resolve()
log = Path(os.environ["LOCALAPPDATA"]) / "CapsWriterPro/status.log"


def windows(pid):
    rows = []

    def check(h, _):
        tid, owner = win32process.GetWindowThreadProcessId(h)
        if owner == pid:
            rows.append((tid, win32gui.GetClassName(h), win32gui.IsWindowVisible(h)))

    win32gui.EnumWindows(check, None)
    return rows


def cycle(index):
    previous = log.stat().st_size if log.exists() else 0
    proc = subprocess.Popen([exe])
    t = time.monotonic()
    try:
        while True:
            assert proc.poll() is None
            assert not any(r[-1] for r in windows(proc.pid))
            data = (
                log.read_bytes()[previous:].decode(errors="ignore")
                if log.exists()
                else ""
            )
            if "启动超时" in data or "启动失败" in data:
                raise RuntimeError(data)
            if "已就绪" in data:
                break
            if time.monotonic() - t > TIMEOUT + 15:
                raise TimeoutError(data)
            time.sleep(0.016)
        trays = [r for r in windows(proc.pid) if "TrayIconMessage" in r[1]]
        assert len(trays) == 1
        children = psutil.Process(proc.pid).children()
        assert len(children) == 1
        child = children[0]
        listeners = [s for s in child.net_connections("tcp") if s.status == "LISTEN"]
        assert len(listeners) == 1 and listeners[0].laddr.ip == "127.0.0.1"
        port = listeners[0].laddr.port
        ms = round((time.monotonic() - t) * 1000)
        if index == 1:
            assert subprocess.run([exe], timeout=8).returncode == 0
            assert proc.poll() is None
        win32api.PostThreadMessage(trays[0][0], 18, 0, 0)
        assert proc.wait(6) == 0
        assert not child.is_running()
        assert not any(
            c.laddr.port == port and c.status == "LISTEN"
            for c in psutil.net_connections("tcp")
        )
        assert "EXIT" in log.read_bytes()[previous:].decode(errors="ignore")
        print(index, ms, "ms", port, "closed", flush=True)
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


if __name__ == "__main__":
    assert pefile.PE(str(exe), fast_load=True).OPTIONAL_HEADER.Subsystem == 2
    assert not any(
        p.name().lower() in ("capswriterpro.exe", "start_client.exe")
        for p in psutil.process_iter()
    )
    for n in range(1, 6):
        cycle(n)
