"""Local Windows output integration. Only writes to this test's throwaway controls."""

import ctypes as c
import os
import queue
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from unittest.mock import Mock

import win32api
import win32con as wc
import win32gui as gui
import win32process
from PySide6.QtCore import QObject, Qt
from PySide6.QtWidgets import QApplication, QWidget

from core.client.app import App, background
from core.client.output.result_processor import (
    Clipboard,
    automation,
    cb,
    foreground,
    uia,
)
from core.client.state import ClientState
from core.settings import Settings


def controls():
    c.windll.kernel32.LoadLibraryW("Msftedit.dll")
    frame = gui.CreateWindow(
        "STATIC",
        "CapsWriter Pro · Windows 输入验证",
        wc.WS_OVERLAPPEDWINDOW | wc.WS_VISIBLE,
        100,
        100,
        490,
        220,
        0,
        0,
        0,
        None,
    )
    hs = []
    for i, kind in enumerate(("EDIT", "RICHEDIT50W")):
        hs.append(
            gui.CreateWindow(
                kind,
                "",
                wc.WS_CHILD | wc.WS_VISIBLE | wc.WS_BORDER | wc.ES_AUTOHSCROLL,
                10,
                16 + 66 * i,
                445,
                46,
                frame,
                0,
                0,
                None,
            )
        )
    gui.SetFocus(hs[0])
    print(frame, *hs, flush=True)
    gui.PumpMessages()


def wait(fn, timeout=5):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qt.processEvents()
        r = fn()
        if r:
            return r
        time.sleep(0.01)
    raise TimeoutError(str(fn))


def click_owned(frame, component, x=30, y=20):
    before = gui.GetCursorPos()
    gui.SetWindowPos(frame, -1, 0, 0, 0, 0, 3)
    try:
        point = gui.ClientToScreen(component, (x, y))
        wait(lambda: gui.GetAncestor(gui.WindowFromPoint(point), 2) == frame)
        win32api.SetCursorPos(point)
        assert gui.GetAncestor(gui.WindowFromPoint(point), 2) == frame
        win32api.mouse_event(2, 0, 0)
        win32api.mouse_event(4, 0, 0)
    finally:
        win32api.SetCursorPos(before)
        gui.SetWindowPos(frame, -2, 0, 0, 0, 0, 3)
    wait(lambda: gui.GetForegroundWindow() == frame)
    time.sleep(0.15)


def deliver(frame, expected, read):
    assert gui.GetForegroundWindow() == frame
    before = cb.GetClipboardSequenceNumber()
    assert read() == ""
    t = time.monotonic()
    x.state.begin(t - 2)
    x.state.release(t)
    x.inflight = True
    x.pending = False
    x.receive(x.service, "result", (x.state.task, expected))

    def done():
        x.tick()
        return not x.state.task

    wait(done)
    print(
        "output",
        x.show_status.call_args,
        "dispatch_ms",
        round(1000 * (time.monotonic() - t)),
        flush=True,
    )
    assert x.clip.copy_result.call_count == 0
    wait(lambda: read() == expected, 2)
    time.sleep(0.15)
    assert read() == expected
    assert cb.GetClipboardSequenceNumber() == before
    print("PASS exact readback, unchanged clipboard", len(expected), flush=True)


def native(text):
    proc = subprocess.Popen(
        [sys.executable, "-m", "scripts.check_output", "--controls"],
        stdout=subprocess.PIPE,
    )
    try:
        frame, edit, rich = map(int, proc.stdout.readline().split())
        for h in (edit, rich):
            click_owned(frame, h)
            assert foreground() == (frame, h)
            print("native", gui.GetClassName(h), flush=True)

            def read():
                buf = c.create_unicode_buffer(256)
                c.windll.user32.SendMessageW(h, 13, 256, buf)
                return buf.value

            deliver(frame, text, read)
    finally:
        proc.terminate()
        proc.wait()


def web(text):
    chrome = Path(os.environ["ProgramFiles"]) / "Google/Chrome/Application/chrome.exe"
    with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as temp:
        page = Path(temp) / "case.html"
        page.write_text(
            """<!doctype html><meta charset="utf-8"><title>CapsWriter Local Input QA</title>
            <style>body{margin:0}textarea,div{display:block;box-sizing:border-box;width:100%;height:120px;font-size:22px;border:2px solid #348887}</style>
            <textarea autofocus aria-label="CWPlain"></textarea><div contenteditable="true" role="textbox" aria-label="CWRich"></div>""",
            encoding="utf8",
        )
        proc = subprocess.Popen(
            [
                str(chrome),
                "--user-data-dir=" + str(Path(temp) / "profile"),
                "--disable-background-networking",
                "--disable-sync",
                "--no-first-run",
                "--no-default-browser-check",
                "--force-renderer-accessibility",
                "--window-size=580,340",
                "--app=" + page.as_uri(),
            ]
        )
        try:

            def find():
                windows = []

                def collect(h, _):
                    if (
                        win32process.GetWindowThreadProcessId(h)[1] == proc.pid
                        and gui.IsWindowVisible(h)
                        and "CapsWriter Local" in gui.GetWindowText(h)
                    ):
                        windows.append(h)

                gui.EnumWindows(collect, None)
                return windows and windows[0]

            frame = wait(find, 12)
            time.sleep(0.7)
            for kind in ("CWPlain", "CWRich"):
                node = wait(
                    lambda: ui.ElementFromHandle(frame).FindFirst(
                        4, ui.CreatePropertyCondition(30005, kind)
                    )
                )
                r = node.CurrentBoundingRectangle
                point = gui.ScreenToClient(frame, (r.left + 22, r.top + 20))
                click_owned(frame, frame, *point)
                e = ui.GetFocusedElement()
                print(
                    "chrome", kind, e.CurrentControlType, e.CurrentAriaRole, flush=True
                )
                assert e.GetRuntimeId() == node.GetRuntimeId()
                assert (
                    e.CurrentControlType in (50004, 50030)
                    and e.CurrentAriaRole == "textbox"
                )
                pattern = e.GetCurrentPattern(10014).QueryInterface(
                    uia.IUIAutomationTextPattern
                )

                def read():
                    value = (
                        pattern.DocumentRange.GetText(-1).strip().replace("\ufffc", "")
                    )
                    return "" if value == kind else value

                deliver(frame, text, read)
        finally:
            if proc.poll() is None:
                f = find()
                if f:
                    gui.PostMessage(f, 16, 0, 0)
                try:
                    proc.wait(4)
                except subprocess.TimeoutExpired:
                    proc.terminate()
                    proc.wait()


if __name__ == "__main__":
    if "--controls" in sys.argv:
        controls()
        sys.exit()
    qt = QApplication([])
    qt.setQuitOnLastWindowClosed(False)
    ui = automation()
    widget = QWidget()
    x = App.__new__(App)
    x.timer = Mock()
    QObject.__init__(x)
    x.state = ClientState()
    x.configure(Settings())
    x.service = x.audio = x.overlay = x.hooks = Mock()
    x.clip = Clipboard(int(widget.winId()))
    x.clip.copy_result = Mock(return_value=False)
    x.show_status = Mock()
    x.checks = queue.Queue()
    x.event.connect(x.receive, Qt.QueuedConnection)
    background(x.reader)
    try:
        phrase = "请把今天的测试结果整理一下，PC 123。"
        if "--web" not in sys.argv:
            native(phrase)
        if "--native" not in sys.argv:
            web(phrase)
    finally:
        x.checks.put(None)
