"""Model catalogue and per-user online configuration."""

import os
import threading
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, Qt, Signal
from PySide6.QtGui import QPainter
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QInputDialog,
    QFormLayout,
    QScrollArea,
    QSizePolicy,
    QMenu,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core import models, online, catalog, profiles
from core.settings import DEFAULT_MODEL
from .profile_dialog import ProfileDialog
from .model_dialog import DirectoryScanner, PackageJob, confirm, confirmation_body


UPLOAD = "启用后，听写音频和提示词将发送给 OpenAI，可能产生 API 费用。"


def button(layout, text, action, name=""):
    widget = QPushButton(text, objectName=name)
    widget.setAutoDefault(False)
    widget.clicked.connect(action)
    layout.addWidget(widget)
    return widget


class ModelName(QLabel):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.setText(
            self.fontMetrics().elidedText(
                self.toolTip(), Qt.ElideMiddle, self.contentsRect().width()
            )
        )


class DownloadPath(QLineEdit):
    def paintEvent(self, event):
        # Keep the real text for keyboard navigation, selection and copying.
        rect = self.contentsRect().adjusted(2, 0, -2, 0)
        text = self.fontMetrics().elidedText(self.text(), Qt.ElideMiddle, rect.width())
        # Qt may move focus here when the download buttons disappear.
        if (
            (self.hasFocus() and self.cursorPosition() > 0)
            or self.hasSelectedText()
            or text == self.text()
        ):
            super().paintEvent(event)
            return
        painter = QPainter(self)
        painter.setPen(self.palette().text().color())
        painter.drawText(rect, Qt.AlignLeft | Qt.AlignVCenter, text)
        painter.end()


class ModelList(QScrollArea):
    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.fit_rows()

    def fit_rows(self):
        if not self.widget():
            return
        # Distribute extra height across whole rows at different display scales.
        height = self.viewport().height()
        count = max(1, height // 54)
        step = max(54, height // count)
        for row in self.widget().findChildren(
            QWidget, "modelRow", Qt.FindDirectChildrenOnly
        ):
            row.setMinimumHeight(step)
        self.verticalScrollBar().setSingleStep(step)


def choose_item(parent, title, prompt, items):
    dialog = QInputDialog(parent)
    dialog.setWindowTitle(title)
    dialog.setLabelText(prompt)
    dialog.setComboBoxItems(items)
    dialog.setComboBoxEditable(False)
    dialog.setOkButtonText("确定")
    dialog.setCancelButtonText("取消")
    dialog.setMinimumWidth(320)
    accepted = dialog.exec()
    selected = dialog.textValue()
    dialog.deleteLater()
    return selected if accepted else None


class OnlineDialog(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("配置线上模型")
        self.setMinimumWidth(444)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(10)
        layout.addWidget(QLabel(online.NAME, objectName="head"))
        self.pending_ref = None
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("输入 OpenAI API Key")
        self.prompt = QPlainTextEdit()
        self.prompt.setFixedHeight(96)
        self.prompt.setPlaceholderText("例如人名、术语或希望使用的文字风格")
        try:
            key, prompt = online.load()
            self.key.setText(key)
            self.prompt.setPlainText(prompt)
        except ValueError:
            pass
        layout.addWidget(QLabel("API Key（必填）"))
        layout.addWidget(self.key)
        layout.addWidget(QLabel("提示词（可选）"))
        layout.addWidget(self.prompt)
        hint = QLabel(
            "仅在本机加密保存，不联网验证。只换密钥时下次听写生效，更改提示词需重新选用。\n"
            + UPLOAD,
            objectName="muted",
        )
        hint.setWordWrap(True)
        layout.addWidget(hint)
        row = QHBoxLayout()
        layout.addLayout(row)
        self.error = QLabel()
        self.key.textEdited.connect(self.error.clear)
        self.error.setTextFormat(Qt.PlainText)
        self.error.setStyleSheet("color:#b42318")
        self.error.setWordWrap(True)
        row.addWidget(self.error, 1)
        button(row, "取消", self.reject)
        self.save = button(row, "保存配置", self.submit, "save")

    def submit(self):
        try:
            key, prompt = online._validated(self.key.text(), self.prompt.toPlainText())
            if not confirm(
                self,
                "保存配置",
                "OpenAI · api.openai.com\n密钥与提示词将在本机加密保存。",
            ):
                return
            page = self.parent()
            old_prompt = ""
            try:
                old_prompt = online.load()[1]
            except ValueError:
                pass
            if online.ID in page.models and prompt != old_prompt:
                d = profiles.initial("custom")
                d.update(
                    name=online.NAME + " · 新配置",
                    url="https://api.openai.com/v1/audio/transcriptions",
                    key=key,
                    model="gpt-transcribe",
                    body={
                        "model": "$model",
                        "file": "$file",
                        "languages[]": "$language",
                    },
                )
                if prompt:
                    d["body"]["prompt"] = prompt
                self.pending_ref = profiles.save(d)
            else:
                online.save(key, prompt)
        except ValueError as exc:
            self.error.setText(str(exc))
        except OSError:
            self.error.setText("无法加密或保存，请检查本机权限")
        else:
            self.accept()


class ModelPage(QWidget):
    opened = Signal(bool)

    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.scanner = DirectoryScanner(panel)
        self.scanner.scanned.connect(self.display_rows)
        self.job = PackageJob(self)
        self.job.progress.connect(self.progress)
        self.job.completed.connect(self.complete)
        self.opened.connect(self.folder_opened)
        self.generation = 0
        self.models = self.paths = None
        self.running = self.configured = self.has_config = self.installed = False
        self.rows = []
        self.managed_path = self.preview = self.missing = None
        self.scanning = True
        self.setStyleSheet("""
            #card{border:1px solid #dbe4e8;border-radius:12px}
            QScrollBar:vertical{background:#f1f5f6;width:9px;border-radius:4px}
            QScrollBar::handle:vertical{background:#a1b9bb;border-radius:4px;min-height:24px}
            QScrollBar::handle:vertical:hover{background:#668d8c}
            QScrollBar::add-line:vertical,QScrollBar::sub-line:vertical{height:0}
            QScrollBar::add-page:vertical,QScrollBar::sub-page:vertical{background:none}
            #name{font-size:15px;font-weight:bold}
            QComboBox{font-size:13px;padding:3px 6px}
            QPushButton{padding:6px 12px}
            QPushButton#action:enabled{background:#e2f3ee;border-color:#e2f3ee;color:#086454}
            QPushButton#action:hover{background:#ceebe3}
            QPushButton#remove:enabled{color:#ad382c}
            QPushButton#remove:hover{background:#fff1ef}
            QPushButton#link{border:none;color:#086454;font-size:13px}
            QProgressBar{background:#edf2f4;border:none;border-radius:4px;text-align:center}
            QProgressBar::chunk{background:#9dd9c3;border-radius:4px}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 5, 6, 0)
        layout.setSpacing(8)
        header = QHBoxLayout()
        layout.addLayout(header)
        header.addWidget(QLabel("模型列表", objectName="head"))
        header.addStretch()
        self.filter = QComboBox()
        self.filter.addItems(["全部", "已添加", "本地", "线上"])
        header.addWidget(self.filter)
        self.add = button(header, "＋ 添加其他模型", self.add_model, "action")
        self.refresh_button = button(header, "刷新", self.scan, "link")
        card = QFrame(objectName="card")
        frame = QVBoxLayout(card)
        frame.setContentsMargins(4, 7, 5, 7)
        self.scroll = ModelList()
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.NoFrame)
        self.scroll.setWidget(QWidget())
        frame.addWidget(self.scroll)
        layout.addWidget(card, 1)
        rows = QVBoxLayout(self.scroll.widget())
        rows.setContentsMargins(10, 0, 8, 0)
        rows.setSpacing(0)
        self.copies = QComboBox()
        self.copies.setAccessibleName("本地模型目录")
        self.copies.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        self.copies.currentIndexChanged.connect(self.preview_copy)
        self.copies.hide()
        local, self.local_state = self.row(rows, models.NAME, self.copies)
        self.local_widget = self.row_widget
        self.local_stop, self.local_clear = self.actions(
            local,
            lambda: (
                self.copies.currentData() or (self.missing[0] if self.missing else "")
            ),
        )
        self.download = button(local, "下载", self.install, "action")
        self.choose = button(
            local, "选用", lambda: panel.choose_model(self.copies.currentData())
        )
        self.location_button = button(
            local, "位置", lambda: self.location(self.copies.currentData())
        )
        self.delete = button(local, "删除", self.uninstall, "remove")
        self.extra = QVBoxLayout()
        rows.addLayout(self.extra)
        cloud, self.online_state = self.row(rows, online.NAME)
        self.cloud_widget = self.row_widget
        self.cloud_stop, self.cloud_clear = self.actions(cloud, lambda: online.ID)
        self.configure = button(cloud, "配置", self.edit, "action")
        self.use_online = button(cloud, "选用", lambda: panel.choose_model(online.ID))
        self.delete_online = button(cloud, "删除", self.forget, "remove")
        self.cloud_rows = QVBoxLayout()
        rows.addLayout(self.cloud_rows)
        rows.addStretch()
        self.space = QLabel()
        self.space.setStyleSheet("color:#87591a;font-size:13px")
        self.space.hide()
        layout.addWidget(self.space)
        progress = QHBoxLayout()
        layout.addLayout(progress)
        self.bar = QProgressBar()
        self.bar.hide()
        progress.addWidget(self.bar, 1)
        self.cancel = button(progress, "取消下载", self.cancel_job)
        self.cancel.hide()
        layout.addSpacing(3)

        folder = QFrame(objectName="card")
        layout.insertWidget(0, folder)
        folder_layout = QVBoxLayout(folder)
        folder_layout.setContentsMargins(15, 9, 15, 9)
        row = QHBoxLayout()
        folder_layout.addLayout(row)
        row.addWidget(QLabel("下载位置", objectName="name"))
        self.space_left = QLabel(objectName="muted")
        row.addWidget(self.space_left)
        row.addStretch()
        self.root = DownloadPath()
        self.root.setReadOnly(True)
        self.root.setStyleSheet("border:0;padding:0;color:#465d70;font-size:13px")
        folder_layout.addWidget(self.root)
        self.change = button(row, "更改", self.change_root)
        self.reset = button(row, "恢复默认", lambda: self.change_root(True))
        self.directory = QLabel("正在检查…")
        self.directory.setToolTip(str(models.ROOT))
        self.directory.hide()
        self.open = button(row, "打开目录", self.open_folder)
        self.open.setToolTip(str(models.ROOT))
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.other_state = QLabel(objectName="muted")
        bottom.addWidget(self.other_state)
        self.other = button(local, "副本", panel.manage)
        self.other.setToolTip("管理 SenseVoice 副本、重新定位、移除登记或卸载")
        self.filter.currentIndexChanged.connect(self.render)
        self.filter.currentIndexChanged.connect(
            lambda: self.scroll.verticalScrollBar().setValue(0)
        )
        self.snapshot = None
        self.library = {}
        self.once = None
        self.other_state.setWordWrap(True)
        self.directory.setParent(self)
        self.download.setEnabled(False)
        self.choose.setEnabled(False)
        self.delete.setEnabled(False)

    def row(self, rows, name, selector=None):
        self.row_widget = widget = QWidget(objectName="modelRow")
        rows.addWidget(widget)
        row = QHBoxLayout(widget)
        row.setContentsMargins(0, 4, 0, 4)
        labels = QVBoxLayout()
        labels.setSpacing(4)
        row.addLayout(labels, 1)
        title = ModelName(name, objectName="name")
        title.setAccessibleName(name)
        title.setTextFormat(Qt.PlainText)
        title.setSizePolicy(QSizePolicy.Ignored, QSizePolicy.Preferred)
        title.setToolTip(name)
        labels.addWidget(title)
        state = QLabel(objectName="muted")
        state.setWordWrap(True)
        state.setTextFormat(Qt.PlainText)
        labels.addWidget(state)
        if selector is not None:
            labels.addWidget(selector)
        return row, state

    def showEvent(self, event):
        if not self.running:
            self.scan()

    def scan(self):
        folder = str(catalog.root())
        self.root.setText(folder)
        self.root.setCursorPosition(0)
        self.root.setToolTip(folder)
        self.open.setToolTip(folder)
        self.has_config = online.CONFIG.is_file()
        try:
            online.load()
            self.configured = True
        except ValueError:
            self.configured = False
        self.models = self.panel.app.options.model, self.panel.controls["model"].text()
        self.paths = self.panel.paths.copy()
        self.scanning = True
        self.installed = False
        self.rows = []
        self.managed_path = self.preview = self.missing = None
        self.copies.clear()
        self.copies.hide()
        self.copies.setEnabled(True)
        self.download.setEnabled(False)
        self.delete.setEnabled(False)
        self.choose.setEnabled(False)
        self.local_state.setToolTip("")
        self.directory.setText("正在检查…")
        self.other_state.clear()
        self.space.hide()
        self.generation = self.scanner.scan(
            *self.models, self.panel.paths, None, downloads=True
        )
        self.refresh()

    def refresh(self):
        saved, selected = (
            self.panel.app.options.model,
            self.panel.controls["model"].text(),
        )
        if (
            self.isVisible()
            and not self.running
            and self.panel.dialog is None
            and (self.models != (saved, selected) or self.paths != self.panel.paths)
        ):
            self.scan()
            return
        app = self.panel.app
        current = "当前使用" if app.ready else ("已暂停" if app.paused else "未运行")
        if not app.options.enabled:
            current = "已停用"
        local = "正在检查…" if self.scanning else "未下载"
        if self.rows:
            local = self.local_label(current)
        if self.missing and (
            app.ready
            or not app.options.enabled
            or app.paused
            or app.options.model != DEFAULT_MODEL
        ):
            # The service can still be using a model that is no longer on disk.
            active = f"{current}（{self.source(self.missing)}）  ·  文件异常"
            local = f"{active}\n{local}" if self.rows else active
        self.local_state.setText("本地  ·  " + local)
        state = (
            "已配置"
            if self.configured
            else ("配置无效" if self.has_config else "未配置")
        )
        if selected == online.ID and saved != online.ID:
            state += "  ·  待应用"
        elif saved == online.ID:
            state += "  ·  " + current
        self.online_state.setText("线上  ·  " + state)
        self.use_online.setEnabled(
            self.configured and selected != online.ID and not self.running
        )
        self.delete_online.setEnabled(
            self.has_config and online.ID not in (saved, selected) and not self.running
        )

        self.render()

    def source(self, row):
        path, sources, *_ = row
        if "Pro 安装" in sources:
            return "Pro 安装" if path == self.managed_path else "旧版 Pro"
        return next(
            (name for name in ("原版", "环境变量", "手动") if name in sources),
            "外部目录",
        )

    def local_label(self, current):
        if len(self.rows) == 1:
            row = self.rows[0]
            label = self.source(row)
            if row[2]:
                label += "  ·  文件异常"
            if "配置" in row[1]:
                label += "  ·  " + current
            elif "表单" in row[1]:
                label += "  ·  待应用"
            return label
        # Browsing another copy must not hide the active or pending choice.
        labels = []
        for i, row in enumerate(self.rows, 1):
            if "配置" in row[1]:
                labels.append(f"{current} {i}（{self.source(row)}）")
            elif "表单" in row[1]:
                labels.append(f"待应用 {i}")
        return "  ·  ".join(labels) or f"{len(self.rows)} 个目录"

    def preview_copy(self, index):
        if index < 0:
            return
        self.preview = self.copies.currentData()
        self.update_buttons()

    def update_buttons(self):
        index = self.copies.currentIndex()
        row = self.rows[index] if index >= 0 else None
        path, sources, errors, _ = row or ("", [], [], 0)
        self.copies.setToolTip(path)
        self.choose.setEnabled(bool(row) and not errors and "表单" not in sources)
        protected = "表单" in sources or "配置" in sources
        managed = path == self.managed_path
        self.delete.setEnabled(managed and not protected and not self.scanning)
        hint = "已配置或待应用的模型不能删除" if protected else ""
        if row and not managed:
            hint = (
                "请在副本菜单中卸载旧版安装包"
                if "Pro 安装" in sources
                else "仅复用此目录，不会删除本地文件"
            )
        self.delete.setToolTip(hint)
        self.render()

    def fill_copies(self, aliases):
        focus = 0
        preview = aliases.get(Path(self.preview)) if self.preview else None
        with QSignalBlocker(self.copies):
            self.copies.clear()
            for i, row in enumerate(self.rows):
                path, sources, errors, _ = row
                if Path(path) == preview or (not preview and "表单" in sources):
                    focus = i
                detail = self.copies.fontMetrics().elidedText(path, Qt.ElideMiddle, 115)
                label = f"{i + 1}  ·  {self.source(row)}  ·  {detail}"
                if errors:
                    label = f"{i + 1}  ·  Pro 文件异常"
                self.copies.addItem(label, path)
                self.copies.setItemData(i, path, Qt.ToolTipRole)
            self.copies.setCurrentIndex(focus)
        self.copies.setVisible(len(self.rows) > 1)
        paths = [f"{i}  {row[0]}" for i, row in enumerate(self.rows, 1)]
        if self.missing:
            paths.insert(0, f"已配置（文件异常）  {self.missing[0]}")
        self.local_state.setToolTip("\n".join(paths))
        self.update_buttons()

    def display_rows(self, generation, payload):
        if generation != self.generation or self.running:
            return
        rows, free, staged, aliases, usage, self.scanning, blocked = payload
        target = aliases.get(models.target())
        self.managed_path = next(
            (
                path
                for path, src, *_ in rows
                if "Pro 安装" in src and Path(path) == target
            ),
            None,
        )
        self.installed = self.managed_path is not None
        # Keep an incomplete managed package accessible for safe removal.
        self.rows = [r for r in rows if not r[2] or r[0] == self.managed_path]
        self.missing = next(
            (
                row
                for row in rows
                if "配置" in row[1] and row[2] and row[0] != self.managed_path
            ),
            None,
        )
        self.fill_copies(aliases)
        self.library = getattr(self.scanner, "library", {}) if not self.scanning else {}
        self.snapshot = None
        self.size = models.display(usage.get(self.managed_path))
        directory = "正在检查…" if self.scanning else "暂无下载"
        if self.installed:
            directory = f"{models.NAME}    ·    {self.size}"
        elif self.rows and not self.scanning:
            directory += "  ·  复用的本地模型不计入此目录"
        self.directory.setText(directory)
        self.other_state.setText(
            "部分目录异常，请检查副本"
            if any(r[2] and ("手动" in r[1] or "Pro 安装" in r[1]) for r in rows)
            else "本地文件原位复用，线上听写会上传音频"
        )
        warning = blocked
        if not self.rows and not self.scanning and not warning:
            if free is None:
                warning = "无法确认可用空间，请检查目标盘后刷新"
            elif free < models.NEEDED:
                warning = f"空间不足，下载需预留 {models.display(models.NEEDED)}"
        self.download.setEnabled(not self.rows and not warning and not self.scanning)
        available = any(not row[2] for row in self.rows)
        self.download.setToolTip("已有本地模型，无需重复下载" if available else "")
        self.space.setText(warning)
        self.space.setVisible(bool(warning))
        self.space_left.setText(
            f"可用 {free / 1024**3:.1f} GiB" if free is not None else ""
        )
        self.root.setToolTip(
            f"{catalog.root()}\n可用 {models.display(free)} · 暂存 {models.display(staged)}"
        )
        self.refresh()

    def edit(self):
        dialog = OnlineDialog(self)
        if dialog.exec():
            self.panel.message("线上配置已保存在本机，未联网验证")
            if dialog.pending_ref:
                self.panel.choose_model(dialog.pending_ref)
            self.scan()
        dialog.key.clear()
        dialog.deleteLater()

    def forget(self):
        if not confirm(
            self,
            "删除本机配置",
            "删除本机保存的 OpenAI API Key 和提示词？\n模型仍会保留在列表中，不影响 OpenAI 账户。",
        ):
            return
        try:
            online.delete()
            self.panel.message("已删除本机线上配置")
        except (OSError, ValueError):
            self.panel.message("删除失败，请检查本机配置权限")
        self.scan()

    def uninstall(self):
        target = models.target()
        if (
            confirm(
                self,
                "删除本地模型",
                f"删除已下载的 {models.NAME}？预计释放 {self.size}。\n{target}",
            )
            and target == models.target()
            and str(target) not in self.models
            and not self.running
        ):
            self.begin_job(target)

    def install(self):
        self.download_pack("F")

    def begin_job(self, path, kind="F", folder=None):
        self.running = True
        self.panel.refresh()
        for button in (
            self.copies,
            self.choose,
            self.download,
            self.delete,
            self.configure,
            self.refresh_button,
            self.other,
        ):
            button.setEnabled(False)
        self.cancel.setVisible(path is None)
        self.cancel.setEnabled(True)
        self.bar.setRange(0, 0)
        self.bar.show()
        self.panel.message("正在核验安装记录…" if path else "正在连接模型下载源…")
        self.job.start(path, self.models, kind, folder)

    def cancel_job(self):
        if (
            not confirm(
                self,
                "停止下载",
                "停止本次下载并清理临时文件？",
                cancel_label="继续下载",
            )
            or not self.running
        ):
            return
        self.job.cancelled.set()
        self.cancel.setEnabled(False)
        self.panel.message("正在取消下载…")

    def progress(self, label, count, size):
        if not self.job.cancelled.is_set():
            self.bar.setRange(0, 100)
            self.bar.setValue(int(count * 100 / size))
            self.panel.message(
                f"{label}　{models.display(count)} / {models.display(size)}"
            )

    def complete(self, installed, message):
        self.running = False
        self.cancel.hide()
        self.bar.hide()
        for button in (self.configure, self.refresh_button, self.other):
            button.setEnabled(True)
        self.panel.message(message)
        self.scan()
        self.panel.refresh()

    def open_folder(self):
        self.open.setEnabled(False)

        def work():
            try:
                models.check_root()
                root = catalog.root()
                os.startfile(root if root.exists() else root.parent)
                ok = True
            except (OSError, ValueError):
                ok = False
            try:
                self.opened.emit(ok)
            except RuntimeError:
                pass

        threading.Thread(target=work, daemon=True).start()

    def folder_opened(self, ok):
        self.open.setEnabled(True)
        if not ok:
            self.panel.message("无法打开模型目录，请检查路径和权限")

    def actions(self, row, get):
        def run():
            self.panel.model_action(
                get(), "停用" if self.panel.app.options.enabled else "启用"
            )

        def clear():
            model = get()
            self.panel.model_action(
                model, "取消选用" if model == self.panel.app.options.model else "撤销"
            )

        return button(row, "停用", run), button(row, "取消选用", clear)

    def set_actions(self, model, stop, clear, choose):
        saved, pending = self.models or ("", "")
        active = bool(model and model == saved)
        selected = active or bool(model and model == pending)
        stop.setText("停用" if self.panel.app.options.enabled else "启用")
        stop.setVisible(active)
        clear.setVisible(selected)
        choose.setVisible(not selected)
        return selected

    def render(self, *_):
        if not self.models:
            return
        a = self.panel.app
        index = self.filter.currentIndex()
        local = self.copies.currentData() or (
            self.missing[0]
            if self.missing
            and (
                a.ready
                or not a.options.enabled
                or a.paused
                or a.options.model != DEFAULT_MODEL
            )
            else ""
        )
        snapshot = (
            self.models,
            index,
            local,
            self.scanning,
            self.running,
            a.ready,
            a.paused,
            a.options.enabled,
            self.has_config,
        )
        if snapshot == self.snapshot:
            return
        self.snapshot = snapshot
        for w in (self.change, self.reset, self.add, self.scroll):
            w.setEnabled(not self.running)
        self.set_actions(local, self.local_stop, self.local_clear, self.choose)
        self.set_actions(online.ID, self.cloud_stop, self.cloud_clear, self.use_online)
        self.use_online.setVisible(self.configured and online.ID not in self.models)
        self.local_widget.setVisible(index != 3 and (index != 1 or bool(local)))
        self.cloud_widget.setVisible(index != 2 and (index != 1 or self.has_config))
        self.location_button.setVisible(bool(self.copies.currentData()))
        self.download.setVisible(not local or self.download.isEnabled())
        self.delete.setVisible(
            bool(local and local == self.managed_path and local not in self.models)
        )
        self.delete_online.setVisible(self.has_config and online.ID not in self.models)
        for group in (self.extra, self.cloud_rows):
            while group.count():
                widget = group.takeAt(0).widget()
                widget.hide()
                widget.deleteLater()
        if index != 3:
            library = self.library.copy()
            for ref in self.models:
                if ref.startswith("local:") and ref not in library:
                    library[ref] = (["位置不可用"], 0, False)
            for value, (errors, size, owned) in library.items():
                status = "文件异常" if errors else ("已安装" if owned else "本地登记")
                row = self.entry(
                    value,
                    catalog.title(value),
                    "本地 · " + status + " · " + models.display(size),
                    not errors,
                )
                menu = QMenu(self.row_widget)
                menu.addAction(
                    "验证模型", lambda checked=False, v=value: self.verify_local(v)
                )
                if catalog.parts(value)[1] != "F":
                    menu.addAction(
                        "下载另一份",
                        lambda checked=False, v=value: self.download_pack(
                            catalog.parts(v)[1]
                        ),
                    )
                menu.addAction(
                    "查看位置", lambda checked=False, v=value: self.location(v)
                )
                external = value in catalog.locations()["items"]
                if not owned and external:
                    menu.addAction(
                        "重新定位", lambda checked=False, v=value: self.import_local(v)
                    )
                if (
                    (owned or external)
                    and value not in self.models
                    and not self.scanning
                ):
                    menu.addAction(
                        "卸载" if owned else "移除登记",
                        lambda checked=False, v=value, o=owned, n=size: (
                            self.remove_local(v, o, n)
                        ),
                    )
                button(row, "更多", lambda: None).setMenu(menu)
            if index != 1:
                for kind, pack in catalog.PACKS.items():
                    if any(
                        catalog.parts(v)[1] == kind and not info[0]
                        for v, info in library.items()
                    ):
                        continue
                    row, state = self.row(self.extra, catalog.NAMES[kind])
                    total = sum(x[0] for x in pack["files"].values())
                    state.setText(
                        "本地 · "
                        + catalog.LANG[kind]
                        + " · "
                        + models.display(total)
                        + (
                            " · 实验"
                            if kind == "Z"
                            else " · 建议指定语言"
                            if kind == "W"
                            else ""
                        )
                    )
                    button(
                        row,
                        "下载",
                        lambda checked=False, k=kind: self.download_pack(k),
                        "action",
                    ).setEnabled(not self.scanning)
        if index != 2:
            items = dict(profiles.all_items())
            for ref in self.models:
                if ref.startswith("cloud:"):
                    items.setdefault(ref, None)
            configured = set()
            for ref, data in items.items():
                if data:
                    configured.add(data["provider"])
                status = (
                    ("测试通过" if data["tested"] else "已配置 · 未测试")
                    if data
                    else "配置异常"
                )
                row = self.entry(
                    ref,
                    data["name"] if data else "线上配置缺失",
                    "线上 · " + status,
                    bool(data),
                )
                if data:
                    button(
                        row,
                        "编辑",
                        lambda checked=False, p=data["provider"], v=ref: (
                            self.edit_profile(p, v)
                        ),
                    )
                if ref not in self.models:
                    button(
                        row,
                        "删除",
                        lambda checked=False, v=ref: self.remove_cloud(v),
                        "remove",
                    )
            if index != 1:
                for k, (name, _, _) in profiles.PRESETS.items():
                    if k in configured or k == "custom":
                        continue
                    row, state = self.row(self.cloud_rows, name)
                    state.setText("线上 · 未配置")
                    button(
                        row,
                        "配置",
                        lambda checked=False, p=k: self.edit_profile(p),
                        "action",
                    )

        self.scroll.fit_rows()

    def entry(self, value, title, status, valid):
        row, label = self.row(
            self.cloud_rows if online.is_online(value) else self.extra, title
        )
        a = self.panel.app
        if value == self.models[0]:
            status += " · " + (
                "已停用"
                if not a.options.enabled
                else "当前使用"
                if a.ready
                else "已暂停"
                if a.paused
                else "未运行"
            )
        elif value == self.models[1]:
            status += " · 待应用"
        label.setText(status)
        label.setToolTip(self.panel.model_info(value))
        stop, clear = self.actions(row, lambda: value)
        choose = button(row, "选用", lambda: self.panel.choose_model(value))
        choose.setEnabled(valid and not self.scanning)
        self.set_actions(value, stop, clear, choose)
        return row

    def change_root(self, restore=False):
        folder = (
            models.ROOT
            if restore
            else QFileDialog.getExistingDirectory(
                self, "选择后续下载位置", str(catalog.root())
            )
        )
        if folder and confirm(
            self, "确认更改", f"{folder}\n后续下载到这里，已有模型不会移动。"
        ):
            try:
                catalog.remember(folder, True)
            except ValueError as exc:
                self.panel.message(str(exc))
            except OSError:
                self.panel.message("无法保存下载位置，请检查目录权限和磁盘空间")
            else:
                self.panel.message("下载位置已更新，已有模型保留在原处")
            self.scan()

    def download_pack(self, kind):
        folder = catalog.root()
        pack = catalog.PACKS.get(kind)
        size = sum(x[0] for x in pack["files"].values()) if pack else models.ARCHIVE[0]
        origin = pack["source"] if pack else models.URL
        self.once = folder
        if not self.confirm_download(kind, folder, size, origin):
            return
        if self.running or self.panel.app.phase:
            return
        self.begin_job(None, kind, self.once)

    def confirm_download(self, kind, folder, size, origin):
        d = QDialog(self)
        d.setWindowTitle("确认下载")
        box = QVBoxLayout(d)
        box.setContentsMargins(24, 20, 24, 20)
        box.setSpacing(14)
        license_url = {
            "W": "https://github.com/openai/whisper/blob/main/LICENSE",
            "Z": "https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-ctc-small-zh-int8-2025-07-16",
        }.get(kind, "https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE")
        license_label = QLabel(f'<a href="{license_url}">查看上游许可与说明</a>')
        license_label.setOpenExternalLinks(True)
        box.addWidget(license_label)
        row = QHBoxLayout()
        box.addLayout(row)

        def change():
            new = QFileDialog.getExistingDirectory(d, "仅更改本次下载位置", str(folder))
            if new:
                update(Path(new))

        button(row, "仅本次更改", change)
        row.addStretch()
        cancel = button(row, "取消", d.reject)
        cancel.setMinimumWidth(88)
        cancel.setFocus()
        cancel.setDefault(True)
        ok = button(row, "确认下载", d.accept, "save")
        details = None

        def update(p):
            nonlocal details
            self.once = p
            needed = models.NEEDED if kind == "F" else size + 16777216
            try:
                free = models.available(p)
            except (ValueError, OSError):
                free = 0
            if details is not None:
                box.removeWidget(details)
                details.hide()
                details.deleteLater()
            details = confirmation_body(
                d,
                f"{catalog.NAMES[kind]} · {models.display(size)}\n保存到\n{p / catalog.NAMES[kind]}\n"
                f"需预留 {models.display(needed)} · 可用 {models.display(free)}\n下载来源\n{origin}",
            )
            box.insertWidget(0, details)
            d.adjustSize()
            ok.setEnabled(free >= needed)

        update(folder)
        result = d.exec()
        d.deleteLater()
        return result

    def verify_local(self, value):
        if not confirm(
            self,
            "验证模型",
            self.panel.model_info(value) + "\n将用随包短句在独立进程验证。",
        ):
            return
        from core.client.service import Service
        from core.settings import Settings

        self.running = True
        self.panel.refresh()
        self.panel.message("正在验证模型…")

        def work():
            try:
                service = Service(Settings(model=value, language="zh"))
                try:
                    service.start()
                finally:
                    service.close()
                msg = "模型已通过本地短句验证"
            except Exception:
                msg = "模型验证失败，请检查格式与文件"
            try:
                self.job.completed.emit("", msg)
            except RuntimeError:
                pass

        threading.Thread(target=work, daemon=True).start()

    def location(self, value):
        p = Path(catalog.path(value))
        if p.is_dir():
            os.startfile(p)
        else:
            self.panel.message("目录不可用")

    def remove_local(self, value, owned, size):
        path = Path(catalog.path(value))
        msg = f"{path}\n" + (
            f"卸载此副本，预计释放 {models.display(size)}"
            if owned
            else "仅移除登记，不删除文件。"
        )
        if (
            not confirm(self, "确认卸载" if owned else "移除登记", msg)
            or value in self.models
        ):
            return
        if owned:
            self.begin_job(path)
        else:
            try:
                catalog.register(value, True)
                self.panel.message("已移除登记，原文件已保留")
            except (ValueError, OSError):
                self.panel.message("无法更新登记")
            self.scan()

    def remove_cloud(self, ref):
        if (
            confirm(
                self,
                "删除本机配置",
                self.panel.model_info(ref) + "\n移除此配置和本机密钥，不撤销平台密钥。",
            )
            and ref not in self.models
        ):
            try:
                profiles.file_for(ref).unlink(missing_ok=True)
                self.panel.message("已删除本机线上配置")
            except (OSError, ValueError):
                self.panel.message("删除失败")
            self.scan()

    def add_model(self):
        d = QDialog(self)
        d.setWindowTitle("添加其他模型")
        col = QVBoxLayout(d)
        button(col, "本地模型   ·   选择电脑上的模型文件", lambda: d.done(1), "action")
        button(col, "线上模型   ·   配置 API 和自定义表单", lambda: d.done(2))
        choice = d.exec()
        d.deleteLater()
        if choice == 1:
            self.import_local()
        elif choice == 2:
            providers = ["custom", "silicon", "groq", "qwen", "openai"]
            names = [
                "自定义接口",
                "硅基流动 · SenseVoice",
                "Groq · Whisper Turbo",
                "百炼 · Qwen3 ASR",
                online.NAME,
            ]
            name = choose_item(self, "添加线上模型", "选择接口模板", names)
            if name:
                provider = providers[names.index(name)]
                if provider == "openai":
                    self.edit()
                else:
                    self.edit_profile(provider)

    def edit_profile(self, provider, ref=None):
        try:
            d = ProfileDialog(self, provider, ref)
        except ValueError:
            self.panel.message("配置读取失败")
            return
        if d.exec():
            self.filter.setCurrentIndex(0)
            self.scan()
            self.panel.message(
                "密钥已更新，下次听写生效"
                if ref and ref == d.saved and ref == self.models[0]
                else "已加密保存，选用并应用后生效"
            )
            if ref and ref in self.models and d.saved != ref:
                self.panel.choose_model(d.saved)
        d.deleteLater()

    def import_local(self, old=None):
        selected = QFileDialog.getExistingDirectory(self, "选择包含模型文件的目录")
        if not selected:
            return
        folder = Path(selected)
        try:

            def detect(p):
                return [
                    k
                    for k in catalog.NAMES
                    if all((p / n).is_file() for n in catalog.files(k))
                ]

            matches = detect(folder)
            if not matches:
                children = [
                    str(p) for p in folder.iterdir() if p.is_dir() and detect(p)
                ]
                if children:
                    child = choose_item(self, "选择模型", "发现以下子目录", children)
                    if not child:
                        return
                    folder = Path(child)
                    matches = detect(folder)
            if models.managed(folder, resolve=True):
                self.panel.message("请在列表直接选用 Pro 安装包")
                return
            dialog = QDialog(self)
            dialog.setWindowTitle("添加本地模型 · 原位使用")
            dialog.setMinimumWidth(520)
            form = QFormLayout(dialog)
            aliases = list(catalog.NAMES)
            guess = next(
                (
                    k
                    for k in matches
                    if all(
                        (folder / n).stat().st_size == v[0]
                        for n, v in catalog.files(k).items()
                    )
                ),
                matches[0] if len(matches) == 1 else None,
            )
            kind = QComboBox()
            kind.addItems(["请选择模型架构", *catalog.NAMES.values()])
            if guess:
                kind.setCurrentIndex(aliases.index(guess) + 1)
            form.addRow("格式", kind)
            label = QLineEdit()
            label.setPlaceholderText("可选，留空使用模型名称")
            form.addRow("显示名称", label)
            path = QLineEdit(str(folder))
            path.setReadOnly(True)
            form.addRow("文件夹", path)
            names = [p.name for p in folder.iterdir() if p.is_file()]
            controls = []
            for i in range(3):
                file_label = QLabel()
                w = QComboBox()
                w.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
                w.addItems(["请选择文件", *names])
                form.addRow(file_label, w)
                controls.append((file_label, w))
            note = QLabel("仅支持上列架构，请使用可信的模型。")
            note.setWordWrap(True)
            form.addRow(note)

            def display():
                files = (
                    list(catalog.files(aliases[kind.currentIndex() - 1]))
                    if kind.currentIndex()
                    else []
                )
                for i, (file_label, w) in enumerate(controls):
                    file_label.setVisible(i < len(files))
                    w.setVisible(i < len(files))
                    if i < len(files):
                        file_label.setText(files[i])
                        w.setCurrentIndex(max(0, w.findText(files[i])))

            kind.currentIndexChanged.connect(display)
            display()
            row = QHBoxLayout()
            form.addRow(row)
            button(row, "取消", dialog.reject)

            def submit(choose):
                if not kind.currentIndex():
                    note.setText("请选择与文件对应的模型架构")
                    return
                engine = aliases[kind.currentIndex() - 1]
                chosen = [
                    w.currentText() for file_label, w in controls if w.isVisible()
                ]
                if not all(n in names for n in chosen):
                    note.setText("请补齐所需文件")
                    return
                try:
                    value = catalog.selection(
                        folder, engine, chosen, label.text().strip()
                    )
                    errors, size = catalog.inspect(value)
                    if errors:
                        raise ValueError("；".join(errors))
                    if not confirm(
                        dialog,
                        "确认添加并选用" if choose else "确认登记",
                        self.panel.model_info(value)
                        + "\n"
                        + catalog.LANG.get(engine, "中英粤日韩")
                        + " · "
                        + models.display(size)
                        + " · 只读引用，保留原文件。",
                    ):
                        return
                    if value.startswith("local:"):
                        value = catalog.register(value)
                    else:
                        items = models.unique(self.panel.paths + [value])
                        models.save_list(items, self.models)
                        self.panel.paths = items
                    if old and old != value:
                        if old not in self.models:
                            catalog.register(old, True)
                        elif choose:
                            self.panel.replacement = (old, value)
                    if choose:
                        self.panel.choose_model(value, confirmed=True)
                    else:
                        self.panel.message("已更新登记" if old else "已登记本地模型")
                    dialog.accept()
                except (ValueError, OSError) as exc:
                    note.setText(str(exc))

            if not old or old not in self.models:
                button(row, "添加到列表", lambda: submit(False))
            button(
                row,
                "重新定位并选用" if old else "添加并选用",
                lambda: submit(True),
                "save",
            )
            if dialog.exec():
                self.filter.setCurrentIndex(0)
                self.scan()
            dialog.deleteLater()
        except (ValueError, OSError):
            self.panel.message("无法读取目录或模型文件")
