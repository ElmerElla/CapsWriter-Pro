import logging
import os
import queue
import sys
import threading
import time
from logging.handlers import RotatingFileHandler
from pathlib import Path

import comtypes
import psutil
import win32api
import win32event
from PySide6.QtCore import QObject, QPoint, Qt, QTimer, Signal
from PySide6.QtGui import QCursor, QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from core.settings import Settings
from core.shortcut import Shortcut

from . import keys
from .audio.stream import AudioStreamManager
from .output.processing import process
from .output.result_processor import (
    CHAT_APPS,
    Clipboard,
    automation,
    clean,
    commit_paste,
    foreground,
    listed,
    paste,
    snapshot,
)
from .overlay import Overlay
from .panel import Panel
from .service import Service
from .state import ClientState

logger = logging.getLogger("CapsWriterPro")


def conflict():
    for p in psutil.process_iter(["name"]):
        name = (p.info["name"] or "").lower()
        if name in ("start_client.exe", "capswriter.exe", "capswriter-offline.exe"):
            return True
        if name in ("python.exe", "pythonw.exe"):
            try:
                if any(arg.lower().endswith("start_client.py") for arg in p.cmdline()):
                    return True
            except psutil.Error:
                pass
    return False


def icon():
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setPen(Qt.NoPen)
    p.setBrush(QColor("#212329"))
    p.drawRoundedRect(1, 1, 62, 62, 18, 18)
    p.setBrush(Qt.white)
    for i, h in enumerate((14, 28, 42, 26, 16)):
        p.drawRoundedRect(9 + 10 * i, 32 - h // 2, 6, h, 3, 3)
    p.end()
    return QIcon(pix)


def background(fn, *args):
    threading.Thread(target=fn, args=args, daemon=True).start()


class App(QObject):
    event = Signal(object, str, object)
    retry_at = None

    def __init__(self):
        super().__init__()
        self.state = ClientState()
        self.panel = None
        self.configure(Settings.load())
        self.audio = self.hooks = self.service = None
        self.ready = self.inflight = False
        self.overlay = Overlay()
        self.clip = Clipboard(int(self.overlay.winId()))
        self.tray = QSystemTrayIcon(icon(), self)
        self.menu = QMenu()
        self.status = self.menu.addAction("准备中")
        self.status.setEnabled(False)
        self.menu.addAction("控制面板", self.open_panel)
        self.tray.activated.connect(self.activated)
        self.menu.addAction("重试", self.retry)
        self.menu.addAction("全部退出", QApplication.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.show()
        self.event.connect(self.receive, Qt.QueuedConnection)
        self.checks = queue.Queue()
        background(self.reader)
        self.timer = QTimer(self, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.start(16)
        self.health = QTimer(self)
        self.health.timeout.connect(self.monitor)
        self.health.start(1500)
        self.attempts = 0
        self.retry()

    def configure(self, options):
        self.options = options
        self.state.threshold = options.hold / 1000
        self.shortcut = Shortcut.parse(options.key)
        logger.setLevel(options.log_level)

    def apply_settings(self, options):
        if self.state.task or self.state.held or self.inflight:
            raise ValueError("请等本次听写结束后再保存")
        keys.check(Shortcut.parse(options.key))
        options.save()
        restart = any(
            getattr(options, k) != getattr(self.options, k)
            for k in (
                "device",
                "key",
                "model",
                "itn",
                "language",
                "port",
                "segment",
                "overlap",
                "top_k",
                "server_words",
            )
        )
        self.configure(options)
        if restart and self.status.text() != "已暂停":
            self.retry()

    def activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.open_panel()

    def open_panel(self):
        if self.panel is None:
            self.panel = Panel(self)
        self.panel.showNormal()
        self.panel.raise_()
        self.panel.activateWindow()

    def show_status(self, msg):
        if "失败" in msg or "异常" in msg or "不可用" in msg:
            logger.error("%s", msg)
        elif msg in ("已取消", "输入目标已变化或无法确认", "识别超时"):
            logger.warning("%s", msg)
        else:
            logger.info("%s", msg)
        self.status.setText(msg)
        if self.panel is not None:
            self.panel.refresh()
        self.tray.setToolTip("CapsWriter Pro · " + msg)

    def retry(self):
        self.attempts = 0
        self.start()

    def start(self):
        self.stop()
        if conflict():
            self.show_status("请先退出原版 CapsWriter，再重试")
            return
        try:
            keys.check(self.shortcut)
        except ValueError as exc:
            self.show_status(str(exc))
            return
        self.show_status("正在准备模型")
        self.boot = time.monotonic()
        try:
            self.service = Service()
            if self.panel is not None:
                self.panel.refresh()
            background(self.request, self.service, None)
        except Exception:
            self.stop("服务启动失败，请重试")

    def request(self, service, task, *args):
        try:
            if task is None:
                service.start()
                self.event.emit(service, "ready", None)
            else:
                # Drain a cancelled exchange before reusing its WebSocket.
                with service.request_lock:
                    if task != self.state.task or service is not self.service:
                        return
                    text = service.transcribe(task, *args, deadline=self.state.released + 15)
                if task != self.state.task:
                    return
                try:
                    text = process(text, self.options)
                except Exception:
                    self.event.emit(service, "bad_text", task)
                    return
                self.event.emit(service, "result", (task, text))
        except Exception:
            self.event.emit(service, "failed", task)

    def reader(self):
        comtypes.CoInitializeEx(0)
        try:
            try:
                client = automation()
                client.GetFocusedElement()
            except Exception:
                client = None
            while True:
                task = self.checks.get()
                if task is None:
                    return
                try:
                    if client is None:
                        client = automation()
                    target = snapshot(client, self.options.paste_apps)
                except Exception:
                    client = None
                    target = None
                self.event.emit(task, "snapshot", target)
        finally:
            comtypes.CoUninitialize()

    def monitor(self):
        if not self.service:
            return
        if self.service.process.poll() is not None or (
            not self.ready and time.monotonic() - self.boot > 60
        ):
            self.failed()
        elif self.ready:
            if conflict():
                self.stop("请先退出原版 CapsWriter，再重试")
            elif not self.audio.stream.active:
                self.stop("麦克风已断开，请重试")

    def failed(self):
        restart = self.ready and self.attempts < 1
        self.stop("服务异常，请检查模型并重试")
        if restart:
            self.attempts += 1
            self.start()

    def receive(self, source, kind, data):
        s = self.state
        if kind == "snapshot":
            if source != s.task or s.phase != "checking" or not self.pending:
                return
            if self.write_expired():
                return
            self.pending = False
            if not data and s.target is None:
                if time.monotonic() < self.target_until:
                    self.retry_at = time.monotonic() + 0.04
                    return
                self.fallback("未找到可写入的输入框")
                return
            if (
                not data
                or data[0] != self.native
                or (s.target and data != s.target)
                or time.monotonic() - self.checked > 1
            ):
                self.fallback("输入目标已变化或无法确认")
            elif s.target is None:
                s.target = data
                self.check()
            else:
                self.output()
            return
        if source is not self.service:
            return
        if kind == "failed":
            if data is None or (data == s.task and s.phase == "waiting"):
                self.failed()
        elif kind == "ready":
            if conflict():
                self.stop("请先退出原版 CapsWriter，再重试")
                return
            try:
                keys.check(self.shortcut)
            except ValueError as exc:
                self.stop(str(exc))
                return
            try:
                self.audio = AudioStreamManager(self.options.device)
                self.hooks = keys.Hooks(self.key, self.shortcut)
                self.ready = True
                logger.info("READY %d ms", 1000 * (time.monotonic() - self.boot))
                self.show_status("已就绪")
            except Exception:
                self.stop("麦克风或热键不可用，请重试")
        elif kind == "bad_text":
            if s.task == data and s.phase == "waiting":
                self.inflight = False
                self.finish("文字处理失败，请检查热词和规则")
        elif kind == "result":
            task, text = data
            if s.accept(task, text, time.monotonic()):
                self.inflight = False
                self.attempts = 0
                logger.info("ASR %d ms", 1000 * (time.monotonic() - s.released))
                if not text:
                    self.finish("未检测到语音")
                else:
                    # Bind the destination only when recognition completes.
                    self.native = foreground()
                    self.target_until = time.monotonic() + 0.20
                    self.write_until = time.monotonic() + 0.85
                    self.output_text = None
                    self.clip.mark()
                    if not self.native:
                        self.fallback("未找到可写入的输入框")
                        return
                    self.check()

    def check(self):
        if self.state.phase == "checking" and not self.pending:
            self.pending = True
            self.checked = time.monotonic()
            self.checks.put(self.state.task)

    def key(self, kind, event):
        s = self.state
        if kind == "cancel":
            if event != "Esc" and s.phase in ("pressed", "listening", "waiting"):
                # A click or Alt+Tab may select the eventual destination.
                # Do not replay a short tap across an intervening action.
                self.tap_target = None
                return
            logger.warning("CANCEL %s %s", s.phase, event)
            self.busy_target = None
            if s.phase == "checking" and event != "Esc":
                self.fallback("输入目标或按键状态变化")
                return
            if s.phase == "waiting":
                self.inflight = False
            self.finish("已取消")
            return
        now = event
        if kind == "down":
            if s.held:
                return
            self.busy_target = None
            if s.task or self.inflight or self.clip.saved is not None:
                self.busy_target = foreground()
            if s.begin(now):
                if self.inflight or self.clip.saved is not None:
                    self.finish("正在处理上一条")
                    return
                self.audio.begin()
                self.hooks.active = True
                self.tap_target = foreground()
                self.pending = False
        else:
            action = s.release(now)
            if action == "toggle":
                if s.phase in ("pressed", "listening"):
                    target = self.tap_target
                    self.finish()
                else:
                    # The previous request may have finished during this tap.
                    target = self.busy_target
                if target and foreground() == target:
                    keys.toggle(self.shortcut)
            elif action == "submit":
                blocks = self.audio.end()
                if not blocks:
                    self.finish("未收到音频")
                    return
                if not self.overlay.isVisible():
                    self.display()
                self.overlay.wait()
                self.show_status("正在识别")
                self.inflight = True
                background(self.request, self.service, s.task, blocks, self.audio.rate)

    def display(self):
        current = foreground()
        if self.options.placement == "cursor" or not current:
            point = QCursor.pos()
        else:
            monitor = win32api.MonitorFromWindow(current[0], 2)
            left, top, _, _ = win32api.GetMonitorInfo(monitor)["Monitor"]
            point = QPoint(left + 1, top + 1)
        self.overlay.listen(
            point, self.audio, self.options.motion, self.options.placement
        )

    def tick(self):
        s = self.state
        now = time.monotonic()
        if not s.task and self.clip.saved is not None and now >= self.restore_at:
            try:
                self.clip.restore()
            except Exception:
                self.show_status("剪贴板恢复中")
        if not s.task:
            return
        if s.phase == "copying":
            if now >= self.retry_at:
                self.copy_result()
        elif s.phase == "checking" and self.write_expired():
            return
        elif s.phase == "checking" and foreground() != self.native:
            self.fallback("输入目标已变化")
        elif s.phase == "waiting" and now - s.released >= 15:
            self.finish("识别超时")
            if self.inflight:
                self.failed()
        elif self.pending and now - self.checked > 1:
            self.fallback("输入目标无法确认")
        elif self.retry_at is not None and now >= self.retry_at:
            self.retry_at = None
            self.check()
        elif s.phase == "pressed" and now - s.started >= s.threshold:
            self.display()
            s.phase = "listening"
            self.show_status("正在听写")

    def output(self):
        s = self.state
        task = s.task

        def valid():
            return (
                s.phase == "checking"
                and task == s.task
                and time.monotonic() - s.released < 15
            )

        try:
            if self.clip.saved is None:
                self.restore_at = time.monotonic() + 1.1
                app = psutil.Process(s.target[1]).name()
                self.output_text = text = clean(s.result, self.options, app)
                if not text:
                    self.finish("未检测到语音")
                    return
                force = (
                    self.options.paste
                    or app.casefold() in CHAT_APPS
                    or s.target[-1] == "host-paste"
                    or listed(app, self.options.paste_apps)
                )
                ok = paste(s.target, text, self.clip, valid, force)
                if ok is None and valid():
                    self.check()
                    return
            else:
                self.restore_at = time.monotonic() + 0.24
                ok = commit_paste(s.target, self.clip, valid)
            if not valid():
                return
            if ok:
                logger.info("INPUT %d ms", 1000 * (time.monotonic() - s.released))
                self.finish()
            elif self.clip.retryable and time.monotonic() < self.write_until:
                self.retry_at = time.monotonic() + 0.04
            else:
                self.fallback("输入目标或按键状态变化")
        except Exception as exc:
            logger.warning("INPUT error %s", type(exc).__name__)
            self.fallback("写入失败")

    def write_expired(self):
        if time.monotonic() - self.state.released < 15:
            return False
        self.finish("写入超时")
        return True

    def fallback(self, reason):
        s = self.state
        if s.phase != "checking" or self.write_expired():
            return
        self.output_text = self.output_text or clean(s.result, self.options)
        if not self.output_text:
            self.finish("未检测到语音")
            return
        logger.warning("FALLBACK %s", reason)
        self.pending = False
        self.hooks.active = False
        s.phase = "copying"
        self.copy_until = time.monotonic() + 1
        self.restore_at = 0
        self.copy_result()

    def copy_result(self):
        try:
            if self.clip.copy_result(self.output_text):
                self.finish("未写入，已复制到剪贴板")
            else:
                self.finish("未写入，剪贴板已有新内容")
        except Exception:
            if time.monotonic() < self.copy_until:
                self.retry_at = time.monotonic() + 0.05
            else:
                self.finish("写入失败，剪贴板不可用")

    def finish(self, msg="已就绪"):
        if self.audio:
            self.audio.end()
        if self.hooks:
            self.hooks.active = False
        if (
            self.state.phase == "checking"
            and self.clip.saved is not None
            and msg != "已就绪"
        ):
            self.restore_at = 0
        self.state.reset()
        self.retry_at = self.output_text = None
        self.overlay.clear()
        self.show_status(msg)

    def stop(self, msg="准备中"):
        self.ready = self.inflight = False
        self.finish(msg)
        self.state.held = False
        for attr in ("hooks", "audio", "service"):
            item = getattr(self, attr)
            setattr(self, attr, None)
            if item:
                item.close()
        if self.panel is not None:
            self.panel.refresh()

    def quit(self):
        self.tray.hide()
        self.checks.put(None)
        self.stop()
        for _ in range(20):
            try:
                self.clip.restore()
                break
            except Exception:
                time.sleep(0.025)
        logger.info("EXIT")


def run():
    mutex = win32event.CreateMutex(None, False, r"Local\CapsWriterPro.MVP")
    if win32api.GetLastError() == 183:
        return
    try:
        directory = Path(os.environ["LOCALAPPDATA"]) / "CapsWriterPro"
        directory.mkdir(exist_ok=True)
        handler = RotatingFileHandler(
            directory / "status.log", maxBytes=131072, backupCount=1, encoding="utf-8"
        )
        handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))
        logger.setLevel(logging.INFO)
        logger.addHandler(handler)
    except OSError:
        pass
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    instance = App()
    app.aboutToQuit.connect(instance.quit)
    if sys.argv[1:] == ["--panel"]:
        instance.open_panel()
    app.exec()
    mutex.Close()
