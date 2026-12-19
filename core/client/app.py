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

from core import online, probe, catalog
from core.settings import Settings
from core.startup import TIMEOUT
from core.shortcut import Shortcut

from . import keys
from .audio.stream import AudioStreamManager, devices
from .output.processing import process, warm_up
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
    upload_cancel = None
    retry_at = None
    closing = False

    def __init__(self):
        super().__init__()
        self.state = ClientState()
        self.panel = None
        self.draft = None
        self.phase = self.note = ""
        self.serial = 0
        self.closing = self.paused = False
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
        self.retry_action = self.menu.addAction("重试", self.retry)
        self.menu.addAction("全部退出", QApplication.quit)
        self.tray.setContextMenu(self.menu)
        self.tray.show()
        self.event.connect(self.receive, Qt.QueuedConnection)
        self.checks = queue.Queue()
        background(self.reader)
        self.timer = QTimer(self, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self.tick)
        self.timer.setInterval(16)
        self.health = QTimer(self)
        self.health.timeout.connect(self.monitor)
        self.health.start(1500)
        self.attempts = 0
        self.retry()
        if self.service and (
            (self.options.hot and self.options.words) or self.options.traditional
        ):
            background(warm_up, self.options)

    def configure(self, options):
        self.options = options
        self.state.threshold = options.hold / 1000
        self.shortcut = Shortcut.parse(options.key)
        logger.setLevel(options.log_level)

    def busy(self):
        return bool(
            self.state.task
            or self.state.held
            or self.inflight
            or self.clip.saved is not None
        )

    def conclude(self, message, result):
        logger.info("APPLY %s %s", self.serial, result)
        self.phase = ""
        self.retry_action.setEnabled(True)
        self.note = message
        if self.panel:
            self.panel.applied(result)

    def apply_settings(self, options, ordinary=False, force=False):
        if self.phase or self.closing:
            return
        self.serial += 1
        logger.info("APPLY %s BEGIN", self.serial)
        self.draft = options
        try:
            if self.busy():
                raise ValueError("请等本次听写结束后再保存")
            if self.service and not self.ready:
                if ordinary or options.model == self.options.model:
                    raise ValueError("请等启动结束后再保存")
                # A replacement can supersede a stalled cold start. Its late
                # replies are ignored by the service identity check in receive.
                if not self.stop():
                    raise ValueError("旧识别进程未退出，请重试")
            changed = self.options.changed_service(options)
            if ordinary or not (changed or force):
                self.configure(self.options.save_ordinary(options))
                pending = ordinary and changed
                if not pending:
                    self.draft = None
                self.conclude(
                    "普通设置已保存，服务参数仍待应用" if pending else "设置已保存",
                    "PARTIAL" if pending else "COMMITTED",
                )
                return
            options.validate(False)
            if not options.enabled or not options.model:
                if options.model != self.options.model or self.options.enabled:
                    raise ValueError("请在模型列表确认停用或取消选用")
                options._save_validated()
                self.configure(options)
                self.draft = None
                self.conclude("已保存，未启用听写", "COMMITTED")
                return
            if not self.paused:
                keys.check(Shortcut.parse(options.key))
            self.phase = "checking"
            self.note = "正在检查模型，验证期间听写将短暂停用"
            self.retry_action.setEnabled(False)
            if self.panel:
                self.panel.refresh()
            background(
                self.preflight,
                self.serial,
                options,
                self.options.language
                if self.ready and not online.is_online(self.options.model)
                else None,
            )
        except ValueError as exc:
            self.conclude(str(exc), "REJECTED")
        except OSError:
            self.conclude("保存失败，请检查目录权限", "REJECTED")

    def preflight(self, serial, options, old_language):
        error = ""
        try:
            options.validate()
            if not online.is_online(options.model):
                probe.read(options.language)
                if old_language:
                    probe.read(old_language)
        except ValueError as exc:
            error = str(exc)
        except Exception:
            error = "无法检查模型目录"
        if not self.closing:
            self.event.emit(serial, "preflight", error)

    def preflight_finished(self, error):
        if not error and self.busy():
            error = "听写已开始，请稍后再应用"
        if not error and not self.paused:
            try:
                if conflict():
                    error = "请先退出原版 CapsWriter，再重试"
                elif self.draft.device and self.draft.device not in devices():
                    error = "所选麦克风未连接"
            except Exception:
                error = "无法检查麦克风或服务冲突"
        if error:
            self.conclude(error, "REJECTED")
            return
        self.was_ready = self.ready
        self.phase = "candidate"
        self.note = "正在验证待应用设置…"
        self.start()

    def pause(self):
        if not self.phase:
            self.paused = True
            self.stop("已暂停")

    def deactivate(self, clear):
        from dataclasses import replace

        if self.busy() or self.phase or self.closing:
            return False
        old = self.options
        new = replace(old, model="" if clear else old.model, enabled=False)
        was_ready = self.ready
        if not self.stop("正在停止"):
            self.show_status("停止失败，请重试")
            return False
        try:
            new._save_validated()
        except OSError:
            if was_ready:
                self.retry()
            self.note = "保存失败，保留原选择"
            return False
        self.configure(new)
        self.paused = False
        self.show_status("未选用模型" if clear else "模型已停用")
        return True

    def retry(self):
        if self.phase or self.closing:
            return
        if not self.options.enabled or not self.options.model:
            self.show_status("模型已停用" if self.options.model else "未选用模型")
            return
        self.paused = False
        self.attempts = 0
        self.start()

    def start(self):
        if not self.stop():
            self.start_failed("旧识别进程未退出", blocked=True)
            return
        options = self.draft if self.phase == "candidate" else self.options
        self.launch = options
        try:
            if not self.paused:
                if conflict():
                    raise ValueError("请先退出原版 CapsWriter，再重试")
                keys.check(Shortcut.parse(options.key))
            self.show_status("正在准备模型")
            self.boot = time.monotonic()
            self.service = Service(options)
            if self.panel:
                self.panel.refresh()
            background(
                self.request, self.service, None, options, self.phase == "candidate"
            )
        except ValueError as exc:
            self.start_failed(str(exc))
        except Exception:
            self.start_failed("服务启动失败，请重试")

    def start_failed(self, reason, blocked=False):
        if self.closing:
            return
        if not blocked:
            blocked = not self.stop("已暂停" if self.paused else reason)
        if blocked:
            reason = "无法确认识别进程退出，请全部退出后重试"
            self.show_status(reason)
        if self.phase == "candidate":
            self.failure = reason
            if self.was_ready and not blocked:
                self.phase = "recover"
                self.note = reason + "，正在恢复原模型…"
                self.start()
            else:
                self.conclude(reason + "。本次设置未保存", "FAILED")
        elif self.phase == "recover":
            self.conclude(self.failure + "。原模型恢复失败：" + reason, "UNRECOVERED")
        elif self.phase == "checking":
            self.conclude(reason, "REJECTED")

    def prepared(self):
        options = self.launch
        candidate = self.phase == "candidate"
        message = "服务启动失败"
        try:
            if time.monotonic() >= self.boot + TIMEOUT:
                raise TimeoutError
            if self.paused:
                message = "验证进程未退出"
                if not self.stop("已暂停"):
                    self.start_failed(message, blocked=True)
                    return
            else:
                message = "请先退出原版 CapsWriter，再重试"
                if conflict():
                    raise RuntimeError
                shortcut = Shortcut.parse(options.key)
                message = "快捷键不可用，请检查冲突"
                keys.check(shortcut)
                message = "麦克风不可用，请重试"
                self.audio = AudioStreamManager(options.device)
                message = "快捷键不可用，请重试"
                self.hooks = keys.Hooks(self.key, shortcut)
                message = "服务启动时退出"
                if self.service.process.poll() is not None:
                    raise RuntimeError
            if time.monotonic() >= self.boot + TIMEOUT:
                raise TimeoutError
            if candidate:
                message = "保存失败，请检查模型与配置目录"
                options._save_validated()
        except TimeoutError:
            self.start_failed("服务启动超时")
            return
        except Exception:
            self.start_failed(message)
            return

        if candidate:
            self.configure(options)
            self.draft = None
            self.attempts = 0
        if not self.paused:
            self.ready = True
            logger.info("READY %d ms", 1000 * (time.monotonic() - self.boot))
            self.show_status("已就绪")
        if candidate:
            self.conclude(
                "设置已应用，听写已暂停" if self.paused else "设置已应用", "COMMITTED"
            )
        elif self.phase == "recover":
            self.conclude(self.failure + "。已恢复原模型，本次设置未保存", "RESTORED")

    def activated(self, reason):
        if reason in (QSystemTrayIcon.Trigger, QSystemTrayIcon.DoubleClick):
            self.open_panel()

    def open_panel(self):
        if self.panel is None:
            self.panel = Panel(self)
        if not self.ready and not self.service and not self.paused:
            self.panel.nav.setCurrentRow(1)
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
            self.panel.status_changed()
        self.tray.setToolTip("CapsWriter Pro · " + msg)

    def request(self, service, task, *args):
        try:
            if task is None:
                try:
                    options, candidate = args
                    if not candidate:
                        if not online.is_online(options.model) and (
                            not options.model
                            or not Path(catalog.path(options.model)).is_dir()
                        ):
                            raise ValueError("未找到模型，请打开控制面板下载或导入")
                        options.validate()
                        if not online.is_online(options.model):
                            probe.read(options.language)
                    if self.closing or service is not self.service:
                        return
                    service.start()
                    if candidate:
                        # The directory can disappear while the engine is loading.
                        # Only this same frozen snapshot may reach prepared().
                        options.validate()
                except Exception as exc:
                    message = (
                        str(exc)
                        if isinstance(exc, ValueError)
                        else "服务启动超时"
                        if isinstance(exc, TimeoutError)
                        else "服务握手失败"
                    )
                    if not self.closing and service is self.service:
                        self.event.emit(service, "boot_error", message)
                    return
                if not self.closing and service is self.service:
                    self.event.emit(service, "ready", None)
            else:
                # Drain a cancelled exchange before reusing its WebSocket.
                with service.request_lock:
                    if task != self.state.task or service is not self.service:
                        return
                    try:
                        text = service.transcribe(
                            task, *args, deadline=self.state.released + 15
                        )
                    except online.Error as exc:
                        self.event.emit(service, "online_error", (task, str(exc)))
                        return
                    except TimeoutError:
                        if not online.is_online(self.options.model):
                            raise
                        self.event.emit(service, "online_error", (task, "识别超时"))
                        return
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
        if not self.ready:
            if time.monotonic() >= self.boot + TIMEOUT:
                self.start_failed("服务启动超时")
            return
        if self.service.process.poll() is not None:
            self.failed()
        else:
            if conflict():
                self.stop("请先退出原版 CapsWriter，再重试")
            elif not self.audio.stream.active:
                self.stop("麦克风已断开，请重试")

    def failed(self):
        if self.phase:
            self.start_failed("原服务异常，请重试")
            return
        restart = self.ready and self.attempts < 1
        self.stop("服务异常，请检查模型并重试")
        if restart:
            self.attempts += 1
            self.start()

    def receive(self, source, kind, data):
        s = self.state
        if self.closing:
            return
        if kind == "preflight":
            if source == self.serial and self.phase == "checking":
                self.preflight_finished(data)
            return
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
                or time.monotonic() - self.snapshot_started > 1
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
        elif kind == "boot_error" and not self.ready:
            self.start_failed(data)
        elif kind == "ready" and not self.ready:
            self.prepared()
        elif kind == "bad_text":
            if s.task == data and s.phase == "waiting":
                self.inflight = False
                self.finish("文字处理失败，请检查热词和规则")
        elif kind == "online_error":
            task, message = data
            if task == s.task and s.phase == "waiting":
                self.inflight = False
                self.finish(message)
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
            self.snapshot_started = time.monotonic()
            self.checks.put(self.state.task)

    def key(self, kind, event):
        if not self.ready:
            return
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
                self.timer.start()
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
                if online.is_online(self.options.model):
                    try:
                        self.upload_cancel = online.cancellation(s.task)
                    except Exception:
                        self.finish("无法准备在线识别，请重试")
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
            if self.clip.saved is None:
                self.timer.stop()
            return
        if s.phase == "copying":
            if now >= self.retry_at:
                self.copy_result()
        elif s.phase == "checking" and self.write_expired():
            return
        elif s.phase == "checking" and foreground() != self.native:
            self.fallback("输入目标已变化")
        elif s.phase == "waiting" and now - s.released >= 15:
            if online.is_online(self.options.model):
                self.inflight = False
            self.finish("识别超时")
            if self.inflight:
                self.failed()
        elif self.pending and now - self.snapshot_started > 1:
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
        if self.write_expired():
            return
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
        if self.upload_cancel is not None:
            win32event.SetEvent(self.upload_cancel)
            self.upload_cancel.Close()
            self.upload_cancel = None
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
                try:
                    item.close()
                except Exception:
                    setattr(self, attr, item)
        if self.panel is not None:
            self.panel.refresh()
        return self.service is None and self.audio is None and self.hooks is None

    def quit(self):
        self.closing = True
        self.health.stop()
        self.timer.stop()
        if self.panel:
            self.panel.cancel_download()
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
