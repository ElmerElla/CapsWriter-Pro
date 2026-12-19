"""Interactive packaged Windows test. Requires VB-CABLE, Chinese SAPI, idle desktop."""

import ctypes as c
import json
import os
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import psutil
import win32api
import win32gui as gui
import win32process
import win32con as wc


import numpy as np
import sounddevice as sd
from PySide6.QtWidgets import QApplication
from core.client.output.result_processor import automation, snapshot, Input, Key
from core.settings import Settings
from core.startup import TIMEOUT
from scripts.bench import samples


def editor():
    frame = gui.CreateWindow(
        "STATIC",
        "CapsWriter test",
        wc.WS_OVERLAPPEDWINDOW | wc.WS_VISIBLE,
        20,
        30,
        530,
        150,
        0,
        0,
        0,
        None,
    )
    edit = gui.CreateWindow(
        "EDIT",
        "",
        wc.WS_CHILD | wc.WS_VISIBLE | wc.WS_BORDER | wc.ES_AUTOHSCROLL,
        16,
        22,
        520,
        44,
        frame,
        0,
        0,
        None,
    )
    button = gui.CreateWindow(
        "BUTTON",
        "Test F8",
        wc.WS_CHILD | wc.WS_VISIBLE,
        16,
        74,
        120,
        30,
        frame,
        0,
        0,
        None,
    )

    def on_button(hwnd, msg, wp, lp):
        if msg == wc.WM_KEYDOWN and wp == 119:
            gui.SetWindowText(frame, "F8 received")
        return gui.CallWindowProc(original, hwnd, msg, wp, lp)

    original = gui.SetWindowLong(button, wc.GWL_WNDPROC, on_button)
    gui.SetFocus(edit)
    print(frame, edit, button, flush=True)
    gui.PumpMessages()


if __name__ == "__main__" and "--editor" in sys.argv:
    editor()
    sys.exit()

user = c.windll.user32
exe = Path(
    os.environ.get("CAPSWRITER_TEST_EXE", "dist/CapsWriterPro/CapsWriterPro.exe")
).resolve()


def wait(fn, timeout=12):
    until = time.monotonic() + timeout
    while time.monotonic() < until:
        result = fn()
        if result:
            return result
        time.sleep(0.08)
    raise TimeoutError(fn)


def run(root):
    assert not any(
        p.name().lower() in ("capswriterpro.exe", "start_client.exe")
        for p in psutil.process_iter()
    )
    qt = QApplication([])
    ui = automation()

    tag = secrets.randbits(54) | (1 << 54)
    out = next(
        d
        for d in sd.query_devices()
        if not d["name"].startswith("CABLE In 16")
        and d["name"].endswith("(VB-Audio Virtual Cable)")
        and d["max_output_channels"]
        and sd.query_hostapis(d["hostapi"])["name"] == "Windows WASAPI"
    )
    rate = int(out["default_samplerate"])
    audio = next(samples())
    wave = np.interp(
        np.arange(round(len(audio) * rate / 16000)) * 16000 / rate,
        np.arange(len(audio)),
        audio,
    ).astype("f")
    config = root / "CapsWriterPro/settings.json"
    log = config.with_name("status.log")
    Settings(device="CABLE Output (VB-Audio Virtual Cable)").save(config)
    proc = subprocess.Popen(
        [exe, "--panel"],
        env=dict(os.environ, LOCALAPPDATA=str(root), CAPSWRITER_TEST_KEY_TAG=str(tag)),
    )
    child = None
    panel = None
    mouse = gui.GetCursorPos()

    def activate(hwnd):
        if gui.GetForegroundWindow() != hwnd:
            user.SetForegroundWindow(hwnd)
            time.sleep(0.2)
            x, y = gui.ClientToScreen(hwnd, (50, 20))
            assert gui.WindowFromPoint((x, y)) == hwnd
            win32api.SetCursorPos((x, y))
            win32api.mouse_event(2, 0, 0)
            win32api.mouse_event(4, 0, 0)
        wait(lambda: gui.GetForegroundWindow() == hwnd, 2)
        time.sleep(0.3)

    def entries():
        node = ui.ElementFromHandle(panel)
        rows = node.FindAll(4, ui.CreateTrueCondition())
        return [
            (e.CurrentName or "", e.CurrentBoundingRectangle)
            for e in (rows.GetElement(i) for i in range(rows.Length))
            if not e.CurrentIsOffscreen
        ]

    def click(label):
        activate(panel)
        r = next(r for name, r in entries() if label in name)
        x, y = (r.left + r.right) // 2, (r.top + r.bottom) // 2
        assert gui.WindowFromPoint((x, y)) == panel
        win32api.SetCursorPos((x, y))
        time.sleep(0.08)
        win32api.mouse_event(2, 0, 0)
        win32api.mouse_event(4, 0, 0)
        time.sleep(0.2)

    def screenshot(name):
        qt.primaryScreen().grabWindow(panel).save(
            str(Path("build") / ("exe-" + name + ".png"))
        )

    def send(vk, up=False):
        event = Input(1, Key(vk, win32api.MapVirtualKey(vk, 0), 2 if up else 0, 0, tag))
        assert user.SendInput(1, c.byref(event), c.sizeof(event)) == 1
        time.sleep(0.045)

    def record(codes):
        click("点击录入")
        assert any("请按单键" in n for n, r in entries())
        for k in codes:
            send(k)
        for k in reversed(codes):
            send(k, True)
        time.sleep(0.2)
        print([n for n, r in entries() if "录入" in n or "冲突" in n], flush=True)

    def events():
        if proc.poll() is not None:
            raise RuntimeError("client exited")
        return log.read_text("utf8").splitlines() if log.exists() else []

    def ready():
        lines = events()
        if any("启动超时" in line or "启动失败" in line for line in lines):
            raise RuntimeError(lines[-1])
        return any(" READY " in line for line in lines)

    def submit(expected):
        before = config.read_bytes()
        offset = len(events())
        click("保存并应用")

        def outcome():
            receipts = [
                line.split(" APPLY ")[1]
                for line in events()[offset:]
                if " APPLY " in line
            ]
            if not receipts or not receipts[0].endswith(" BEGIN"):
                return
            serial = receipts[0].split()[0]
            for receipt in receipts[1:]:
                number, status = receipt.split()
                if number == serial and status != "BEGIN":
                    return status

        result = wait(outcome, TIMEOUT * 2 + 30)
        if result != "COMMITTED":
            assert config.read_bytes() == before
        assert result == expected, result

    def save(codes, name):
        record(codes)
        screenshot(name)
        submit("COMMITTED")
        assert json.loads(config.read_text("utf8"))["key"] == name
        print("saved", name, flush=True)

    def read():
        buf = c.create_unicode_buffer(512)
        user.SendMessageW(edit, 13, 512, buf)
        return buf.value

    def dictate(codes, mod_first=False):

        x, y = gui.ClientToScreen(edit, (20, 20))
        assert gui.WindowFromPoint((x, y)) == edit
        win32api.SetCursorPos((x, y))
        win32api.mouse_event(2, 0, 0)
        win32api.mouse_event(4, 0, 0)
        time.sleep(0.25)
        assert wait(lambda: snapshot(ui), 2)[0] == (frame, edit)
        gui.SendMessage(edit, 12, 0, "")
        for k in codes:
            send(k)
        try:
            time.sleep(0.55)
            assert gui.GetForegroundWindow() == frame
            sd.play(
                np.column_stack([wave, wave]), rate, device=out["index"], blocking=True
            )
            time.sleep(0.25)
            assert not read()
        finally:
            start = time.monotonic()
            for k in codes if mod_first else reversed(codes):
                send(k, True)
        result = wait(read, 5)
        print(
            "dictated",
            codes,
            mod_first,
            result,
            round((time.monotonic() - start) * 1000),
            flush=True,
        )
        assert result.strip("。") == "请把今天的测试结果整理一下"
        qt.primaryScreen().grabWindow(frame).save(
            str(Path("build") / f"exe-result-{codes[-1]}.png")
        )
        time.sleep(0.4)

    try:
        wait(ready, TIMEOUT + 15)
        candidate = wait(lambda: gui.FindWindow(None, "CapsWriter Pro · 控制面板"))
        assert win32process.GetWindowThreadProcessId(candidate)[1] == proc.pid
        panel = candidate
        activate(panel)

        assert user.RegisterHotKey(None, 0x4711, 6, 134)
        try:
            record([162, 160, 134])
            screenshot("conflict")
            assert any("冲突" in n and "F23" in n for n, r in entries())
            submit("REJECTED")
            assert json.loads(config.read_text("utf8"))["key"] == "caps_lock"
            assert any("冲突" in n for n, r in entries())
        finally:
            user.UnregisterHotKey(None, 0x4711)
        save([119], "f8")
        child = subprocess.Popen(
            [sys.executable, "-m", "scripts.check_shortcuts", "--editor"],
            stdout=subprocess.PIPE,
        )
        frame, edit, button = map(int, child.stdout.readline().split())
        x, y = gui.ClientToScreen(button, (20, 12))
        assert gui.WindowFromPoint((x, y)) == button
        win32api.SetCursorPos((x, y))
        win32api.mouse_event(2, 0, 0)
        win32api.mouse_event(4, 0, 0)
        time.sleep(0.3)
        assert ui.GetFocusedElement().CurrentControlType == 50000
        send(119)
        time.sleep(0.08)
        send(119, True)
        time.sleep(0.25)
        print("short press:", gui.GetWindowText(frame))
        assert gui.GetWindowText(frame) == "F8 received"
        gui.SetWindowText(frame, "Hold without editor")
        send(119)
        try:
            time.sleep(0.45)
            sd.play(
                np.column_stack([wave, wave]), rate, device=out["index"], blocking=True
            )
            time.sleep(0.25)
        finally:
            send(119, True)
        wait(lambda: "未找到可写入的输入框" in log.read_text("utf8"), 5)
        assert gui.GetWindowText(frame) == "Hold without editor"
        assert " INPUT " not in log.read_text("utf8")
        gui.SetWindowText(frame, "CapsWriter Pro · 听写验证")
        dictate([119])
        save([162, 160, 75], "ctrl+shift+k")
        dictate([162, 160, 75])
        dictate([162, 160, 75], True)
        assert log.read_text("utf8").count(" INPUT ") == 3
    finally:
        if panel and proc.poll() is None:
            screenshot("last")
            win32api.PostThreadMessage(
                win32process.GetWindowThreadProcessId(panel)[0], 18, 0, 0
            )
            proc.wait(8)
        elif proc.poll() is None:
            proc.kill()
            proc.wait()
        if child:
            child.terminate()
            child.wait()
        win32api.SetCursorPos(mouse)
        if log.exists():
            print(log.read_text("utf8"))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        run(Path(tmp))
