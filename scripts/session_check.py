"""Manual integration check using the real controller. Never dispatch input."""

import time
from pathlib import Path
from PySide6.QtCore import Qt, QTimer
from PySide6.QtWidgets import QApplication, QLabel
from core.client.app import App
from core.client.output.result_processor import snapshot, automation
from scripts.bench import service
import core.client.app as m

log = Path("logs/switch.log")


def record(line):
    with log.open("a", encoding="utf8") as f:
        print(time.strftime("%H:%M:%S"), line, file=f, flush=True)


class Check(App):
    initial = None
    sent = False
    completed = False
    changed = False
    prompt = ""

    def guide(self, msg):
        if msg != self.prompt:
            self.prompt = msg
            tip.setText(msg)
            record(msg.replace("\n", " "))

    def output(self):
        self.sent = self.changed and self.state.target == self.destination
        record("BLOCKED_BY_TEST matched_destination=" + str(self.sent))
        self.finish("测试已拦截")

    def key(self, kind, now, test=False):
        if self.completed:
            return
        super().key(kind, now)
        if self.inflight and self.initial:
            self.guide("② 13 秒内点另一条会话和输入框\n请停留几秒，等这里显示结果")

    def request(self, svc, task, *args):
        if task is None:
            return super().request(svc, task, *args)
        start = time.monotonic()
        try:
            result = svc.transcribe(task, *args)
            record("ASR nonempty=" + str(bool(result)))
            while not self.changed and time.monotonic() - start < 13:
                time.sleep(0.05)
            self.event.emit(svc, "result", (task, result or "防误写测试"))
        except Exception:
            self.event.emit(svc, "failed", None)

    def receive(self, source, kind, data):
        if kind == "result":
            record("returned dropped=" + str(self.state.task != data[0]))
        super().receive(source, kind, data)

    def watch(self):
        if self.completed:
            return
        if not self.ready:
            self.guide("隔离验收  ·  禁止写入\n" + self.status.text())
        elif self.initial and self.state.phase not in ("pressed", "listening"):
            try:
                target = snapshot(client)
                if (
                    target
                    and len(target) == 6
                    and target[0] == self.initial[0]
                    and target[3:] != self.initial[3:]
                    and not self.changed
                ):
                    self.destination = target
                    self.changed = True
                    record(
                        "same_window=True context_changed=True same_editor="
                        + str(target[2] == self.initial[2])
                    )
            except Exception:
                pass
            if self.inflight:
                return
            if not self.changed and time.monotonic() - self.state.released < 16:
                self.guide("请点另一条已有对话的输入框\n等待验证同一窗口内的会话变化")
                return
            if self.state.task:
                return
            if self.changed and self.sent:
                self.guide("✓ 已选中切换后的会话，测试拦截写入\n可以返回原会话")
                self.completed = True
                QTimer.singleShot(3000, app.quit)
            else:
                self.guide("未确认切换，请返回原会话重试\n松键后立即切换，13 秒内完成")
                self.initial = None
                self.sent = self.changed = False
        elif self.state.phase == "listening":
            self.initial = snapshot(client)
            self.guide("正在听写  ·  说完松开听写键\n松开后立即切换会话")
        elif not self.state.task and not self.inflight:
            self.guide(
                "① 可以开始  ·  点已有会话的输入框\n按住听写键说「测试切换」，松开后切换"
            )


if __name__ == "__main__":
    log.parent.mkdir(exist_ok=True)
    record("start")
    app = QApplication([])
    app.setQuitOnLastWindowClosed(False)
    tip = QLabel()
    tip.setWindowFlags(
        Qt.Tool
        | Qt.FramelessWindowHint
        | Qt.WindowStaysOnTopHint
        | Qt.WindowDoesNotAcceptFocus
        | Qt.WindowTransparentForInput
    )
    tip.setAttribute(Qt.WA_ShowWithoutActivating)
    tip.setStyleSheet(
        "background:#133643;color:white;padding:12px;font:15px 'Microsoft YaHei UI';"
    )
    tip.resize(410, 80)
    tip.move(app.primaryScreen().availableGeometry().right() - 430, 65)
    tip.show()
    client = automation()
    m.Service = service
    controller = Check()
    timer = QTimer()
    timer.timeout.connect(controller.watch)
    timer.start(120)
    app.aboutToQuit.connect(controller.quit)
    QTimer.singleShot(240000, app.quit)
    app.exec()
    record("closed")
