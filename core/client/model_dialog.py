import logging
import os
import threading
from html import escape
from pathlib import Path

from PySide6.QtCore import QObject, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QFileDialog,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTextEdit,
    QVBoxLayout,
)

from core import models, catalog
from core.settings import offline_root


def confirmation_body(box, text):
    screen = box.screen().availableGeometry()
    width = min(488, screen.width() - 96)
    # Keep the entire message selectable. Only our markup is interpreted.
    body = QTextEdit(box)
    body.setReadOnly(True)
    body.setFixedWidth(width)
    body.setStyleSheet("border:0; padding:0; color:#263b48; background:white")
    body.document().setDocumentMargin(0)
    blocks = []
    for i, line in enumerate(text.splitlines()):
        value = escape(line)
        if Path(line).is_absolute() or line.lower().startswith("https://"):
            blocks.append(
                f'<table style="margin-top:{10 if i else 0}px" width="100%" '
                'cellspacing="0" cellpadding="10" bgcolor="#f1f6f6">'
                '<tr><td style="color:#395566; white-space:pre-wrap">'
                + value
                + "</td></tr></table>"
            )
        else:
            heading = i == 0 or line.startswith("应用：")
            style = "font-size:17px;font-weight:600;color:#152e3c" if heading else ""
            blocks.append(
                f'<p style="margin:8px 0;white-space:pre-wrap;{style}">{value}</p>'
            )
    body.setHtml("".join(blocks))
    body.document().setTextWidth(width)
    height = int(body.document().size().height()) + 4
    body.setFixedHeight(min(height, int(screen.height() * 0.6)))
    return body


def confirm(parent, action, text, *, cancel_label="取消"):
    box = QDialog(parent)
    box.setWindowTitle(action)
    layout = QVBoxLayout(box)
    layout.setContentsMargins(24, 20, 24, 20)
    layout.setSpacing(18)
    layout.addWidget(confirmation_body(box, text))
    row = QHBoxLayout()
    layout.addLayout(row)
    row.setSpacing(10)
    row.addStretch()
    cancel = QPushButton(cancel_label)
    cancel.setMinimumWidth(88)
    cancel.setDefault(True)
    cancel.clicked.connect(box.reject)
    row.addWidget(cancel)
    proceed = QPushButton(action, objectName="save")
    proceed.setMinimumWidth(94)
    proceed.setAutoDefault(False)
    if any(word in action for word in ("删除", "卸载", "移除")):
        proceed.setStyleSheet("""
            QPushButton#save {background:#b63832; border-color:#b63832}
            QPushButton#save:hover {background:#972b26}
        """)
    proceed.clicked.connect(box.accept)
    row.addWidget(proceed)
    cancel.setFocus()
    accepted = box.exec() == QDialog.Accepted
    box.deleteLater()
    return accepted


def _sources(saved, selected, paths, automatic=()):
    entries = [
        (saved, "配置"),
        (selected, "表单"),
        (os.getenv("CAPSWRITER_MODEL"), "环境变量"),
        *automatic,
        *((p, "手动") for p in paths),
    ]
    return [(Path(p), label) for p, label in entries if p and Path(p).is_absolute()]


def _automatic():
    original = offline_root() / "models" / "SenseVoice-Small" / "Sensevoice-Small-ONNX"
    entries = [(original, "原版" if original.exists() else None)]
    entries.extend((p, "Pro 安装") for p in models.packages())
    return entries


def _inventory(downloads):
    entries = _automatic()
    usage = {p: models.allocated(p) for p, label in entries if label == "Pro 安装"}
    if not downloads:
        return entries, usage, None, None, ""
    path = models.target()
    blocked = ""
    if path not in usage and os.path.lexists(path):
        blocked = "目标位置被占用，无法覆盖"
    try:
        free = models.available()
        stages = [
            models.allocated(p)
            for p in (
                models.ROOT.parent if catalog.root() == models.ROOT else catalog.root()
            ).glob(".stage-*")
            if not p.is_junction() and not p.is_symlink()
        ]
        staged = sum(stages) if None not in stages else None
    except (OSError, ValueError):
        free, staged = None, None
    return entries, usage, free, staged, blocked


def _probe(path):
    key = models.identity(str(path))
    errors, size = models.inspect(str(path))
    # The worker refuses unregistered files inside the managed package roots.
    if (
        not errors
        and models.managed(path, resolve=True)
        and not models.owned(path.resolve())
    ):
        errors = ["无法确认安装记录"]
    return key, errors, size


def discover(saved, selected, paths, aliases=None, *, automatic=None, checks=None):
    # The dialog supplies background results. Merge them in source order,
    # independent of the order in which the individual volumes responded.
    if automatic is None:
        automatic = _automatic()
    entries = _sources(saved, selected, paths, automatic)
    if checks is None:
        checks = {p: _probe(p) for p in dict.fromkeys(p for p, _ in entries)}
    rows = {}
    for path, label in entries:
        if path not in checks:
            continue
        key, errors, size = checks[path]
        if label is None and key not in rows:
            continue
        row = rows.setdefault(key, [str(path), [], errors, size])
        if aliases is not None:
            aliases[path] = Path(row[0])
        label = label or "原版"
        if label not in row[1]:
            row[1].append(label)
    return list(rows.values())


class DirectoryScanner(QObject):
    """One queue per panel, shared across refreshes and dialog lifetimes."""

    finished = Signal(int, object, object)
    scanned = Signal(int, object)
    LIMIT = 4

    def __init__(self, panel):
        super().__init__(panel)
        self.generation = 0
        self.active = {}
        self.pending = {}
        self.finished.connect(self.receive)

    def scan(self, saved, selected, paths, focus, *, downloads=False):
        self.generation += 1
        self.args = saved, selected, paths.copy()
        self.downloads = downloads
        self.checks = {}
        self.inventory = None
        # The catalogue and the directory editor must agree on which local
        # copies exist, even before the first Pro download.
        known = [path for path, _ in _sources(*self.args)]
        # None is the automatic inventory. It must not gate a local import.
        first = [Path(focus)] if focus and Path(focus) in known else []
        self.pending = dict.fromkeys([*first, None, *known])
        self.pump()
        return self.generation

    def cancel(self, generation):
        if generation == self.generation:
            self.pending.clear()
            self.generation += 1

    def pump(self):
        # A blocked call cannot be interrupted safely. Queue at most one new
        # check for that path and never wait for it on the GUI or at exit.
        for key in list(self.pending):
            if len(self.active) >= self.LIMIT:
                break
            if key in self.active:
                continue
            del self.pending[key]
            self.active[key] = self.generation
            threading.Thread(
                target=self.read,
                args=(self.generation, key, self.downloads),
                daemon=True,
            ).start()

    def read(self, generation, key, downloads):
        try:
            result = _inventory(downloads) if key is None else _probe(key)
            if key is None and downloads:
                library = {}
                for item in [*catalog.installed(), *catalog.locations()["items"]]:
                    p = Path(catalog.path(item))
                    errors, size = catalog.inspect(item)
                    owned = models.owned(p)
                    if not owned and models.managed(p, resolve=True):
                        errors = ["安装凭据无效或目标盘离线"]
                    library[item] = errors, size, owned
                result = (*result, library)
        except (OSError, ValueError):
            result = (
                ([], {}, None, None, "") if key is None else (key, ["目录检查失败"], 0)
            )
        try:
            self.finished.emit(generation, key, result)
        except RuntimeError:
            pass  # The panel was destroyed during shutdown.

    def receive(self, generation, key, result):
        del self.active[key]
        if generation != self.generation:
            self.pump()
            return
        if key is None:
            self.library = result[5] if len(result) > 5 else {}
            self.inventory = result[:5]
            for path, _ in result[0]:
                if path not in self.checks and self.active.get(path) != generation:
                    self.pending[path] = None
        else:
            self.checks[key] = result
        self.pump()
        automatic, sizes, free, staged, blocked = self.inventory or (
            [],
            {},
            None,
            None,
            "",
        )
        aliases = {}
        rows = discover(*self.args, aliases, automatic=automatic, checks=self.checks)
        usage = {str(aliases[p]): size for p, size in sizes.items() if p in aliases}
        scanning = bool(self.pending) or generation in self.active.values()
        self.scanned.emit(
            generation, (rows, free, staged, aliases, usage, scanning, blocked)
        )


class PackageJob(QObject):
    progress = Signal(str, int, int)
    completed = Signal(str, str)

    def __init__(self, parent):
        super().__init__(parent)
        self.cancelled = threading.Event()

    def start(self, path=None, protected=(), kind="F", folder=None):
        self.cancelled.clear()

        def work():
            installed = ""
            try:
                if path:
                    models.uninstall(path, protected)
                    message = "已卸载"
                else:
                    installed = str(
                        models.install(
                            self.progress.emit, self.cancelled.is_set, kind, folder
                        )
                    )
                    message = "已安装。点击「选用」后保存并应用"
            except ValueError as exc:
                message = str(exc)
            except Exception as exc:
                logging.getLogger("CapsWriterPro").warning(
                    "PACKAGE %s", type(exc).__name__
                )
                message = (
                    f"卸载失败，剩余占用 {models.display(models.allocated(path))}。请解除占用后重试"
                    if path
                    else "下载或安装失败，请检查网络和磁盘后重试，或导入本地目录"
                )
            try:
                self.completed.emit(installed, message)
            except RuntimeError:
                pass

        threading.Thread(target=work, daemon=True).start()


class ModelDialog(QDialog):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.saved = panel.app.options.model
        self.selected = panel.options().model
        self.paths = panel.paths.copy()
        self.focus_path = self.selected
        self.relocated_to = panel.relocated_to
        self.aliases = {}
        self.usage = {}
        self.generation = 0
        self.running = False
        self.job = PackageJob(self)
        self.rows = []
        self.setWindowTitle("SenseVoice Small · 副本与登记")
        self.resize(848, 552)
        self.setStyleSheet("""
            QTableWidget{border:1px solid #d5dfe4; border-radius:8px; gridline-color:#edf2f4}
            QTableWidget::item{padding:4px}
            QTableWidget::item:selected{background:#def1eb;color:#075e52}
            QHeaderView::section{padding:6px;background:#f2f6f7;border:none;color:#45596b}
            QProgressBar{background:#edf2f4;border:none;border-radius:4px;text-align:center}
            QProgressBar::chunk{background:#9dd9c3;border-radius:4px}
        """)
        layout = QVBoxLayout(self)
        layout.setSpacing(10)
        self.summary = QLabel(objectName="head")
        self.summary.setTextFormat(Qt.PlainText)
        layout.addWidget(self.summary)
        top = QHBoxLayout()
        layout.addLayout(top)
        self.bar = QProgressBar()
        self.bar.hide()
        top.addWidget(self.bar, 1)
        top.addStretch()
        self.button(top, "下载到其他位置", self.extra_download)
        self.refresh_button = self.button(top, "刷新", self.scan)
        self.table = QTableWidget(0, 4)
        self.table.setHorizontalHeaderLabels(["目录", "来源", "三文件大小", "文件检查"])
        self.table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QAbstractItemView.SingleSelection)
        self.table.verticalHeader().hide()
        self.table.verticalHeader().setDefaultSectionSize(38)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeToContents)
        self.table.horizontalHeader().setSectionResizeMode(0, QHeaderView.Stretch)
        self.table.currentCellChanged.connect(self.change_focus)
        layout.addWidget(self.table, 1)
        self.path = QLineEdit()
        self.path.setReadOnly(True)
        layout.addWidget(self.path)
        self.info = QLabel()
        self.info.setTextFormat(Qt.PlainText)
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        actions = QHBoxLayout()
        layout.addLayout(actions)
        self.add = self.button(actions, "导入本地目录", self.import_path)
        self.move = self.button(actions, "重新定位", lambda: self.import_path(True))
        self.remove = self.button(actions, "从列表移除", self.forget)
        self.delete = self.button(actions, "卸载", self.uninstall)
        actions.addStretch()
        self.save = self.button(actions, "仅保存列表", self.save_paths)
        bottom = QHBoxLayout()
        layout.addLayout(bottom)
        self.status = QLabel("列表损坏，保存时会保留原件" if panel.bad_list else "")
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
        bottom.addWidget(self.status, 1)
        self.button(bottom, "取消", self.reject)
        self.choose = self.button(bottom, "选用", self.select)
        self.choose.setObjectName("save")
        self.scanner = panel.findChild(DirectoryScanner) or DirectoryScanner(panel)
        self.scanner.scanned.connect(self.display_rows)
        self.finished.connect(self.stop_scan)
        self.job.completed.connect(self.complete)
        self.scan()

    def extra_download(self):
        if not self.running:
            self.reject()
            self.panel.model_page.download_pack("F")

    def button(self, layout, label, callback):
        button = QPushButton(label)
        button.setAutoDefault(False)
        button.clicked.connect(lambda: callback())
        layout.addWidget(button)
        return button

    def reject(self):
        if self.running:
            self.status.setText("正在卸载，请等待完成")
            return
        super().reject()

    def stop_scan(self):
        self.scanner.cancel(self.generation)

    def scan(self):
        self.scanning = True
        self.rows = []
        self.table.setRowCount(0)
        self.update_buttons()
        self.summary.setText("正在检查本地目录…")
        self.generation = self.scanner.scan(
            self.saved, self.selected, self.paths, self.focus_path
        )

    def change_focus(self, *_):
        if self.current():
            self.focus_path = self.current()[0]
        self.update_buttons()

    def display_rows(self, generation, payload):
        if generation != self.generation:
            return
        self.rows, _, _, *extra = payload
        self.aliases, self.usage, self.scanning = extra[:3] or ({}, {}, False)
        self.summary.setText("本地目录" + ("　·　扫描中…" if self.scanning else ""))
        with QSignalBlocker(self.table):
            self.fill_table()
        self.update_buttons()

    def fill_table(self):
        self.table.setRowCount(len(self.rows))
        focus = -1 if self.scanning and self.focus_path else 0
        focus_path = Path(self.focus_path)
        for i, (path, sources, errors, size) in enumerate(self.rows):
            if Path(path) == self.aliases.get(focus_path, focus_path):
                focus = i
            for j, label in enumerate(
                [
                    path,
                    " / ".join(sources),
                    models.display(size) if not errors else "不完整",
                    f"{len(errors)} 项异常" if errors else "文件齐全",
                ]
            ):
                item = QTableWidgetItem(label)
                item.setToolTip(label)
                self.table.setItem(i, j, item)
        self.table.setCurrentCell(focus, 0)

    def current(self):
        index = self.table.currentRow()
        return self.rows[index] if 0 <= index < len(self.rows) else None

    def update_buttons(self, *_):
        row = self.current()
        path, sources, errors, _ = row or ("", [], [], 0)
        protected = "配置" in sources or "表单" in sources
        self.path.setText(path)
        self.path.setToolTip(path)
        self.path.setCursorPosition(0)
        state = "尚未加载"
        if "配置" in sources:
            state = "使用中" if self.panel.app.ready else "已配置，未运行"
        if "表单" in sources and self.saved != self.selected:
            state = "待应用"
        space = "只读复用，Pro 新增占用 0"
        if "Pro 安装" in sources:
            space = "安装占用 " + models.display(self.usage.get(path))
        self.info.setText("；".join(errors) if errors else f"{state}　·　{space}")
        idle = not self.running
        self.choose.setEnabled(idle and bool(row) and not errors)
        # Until all identities are known a manual or installed path may
        # still turn out to be an alias of the active model or draft.
        editable = idle and not self.scanning
        self.remove.setEnabled(editable and not protected and "手动" in sources)
        self.move.setEnabled(editable and bool(row))
        self.delete.setEnabled(editable and not protected and "Pro 安装" in sources)
        for button in (self.save, self.add, self.refresh_button):
            button.setEnabled(idle)

    def import_path(self, move=False):
        directory = QFileDialog.getExistingDirectory(
            self, "选择直接包含三个文件的目录", self.path.text()
        )
        if not directory or not confirm(
            self,
            "确认重新定位" if move else "确认登记",
            directory + "\n只登记位置，不修改文件。",
        ):
            return
        if move and self.current():
            old, sources, *_ = self.current()
            if "配置" in sources:
                self.relocated_to = directory
            if "手动" in sources:
                self.drop(old)
            if "配置" in sources or "表单" in sources:
                self.status.setText("请选择新目录并保存应用，切换成功后才替换原记录")
        self.paths = models.unique(self.paths + [directory])
        self.focus_path = directory
        self.scan()

    def drop(self, path):
        self.paths = [
            p for p in self.paths if self.aliases.get(Path(p), Path(p)) != Path(path)
        ]

    def forget(self):
        if not confirm(self, "移除登记", self.current()[0] + "\n保留全部文件。"):
            return
        self.drop(self.current()[0])
        self.status.setText("仅取消登记，文件不会删除。请保存列表。")
        self.scan()

    def save_paths(self):
        try:
            if self.relocated_to:
                raise ValueError("请先应用重新定位的路径")
            models.save_list(self.paths, (self.saved, self.selected))
        except (ValueError, OSError):
            self.status.setText("列表保存失败，请检查目录权限或先应用重新定位的路径")
            return
        self.panel.paths = self.paths.copy()
        self.panel.list_dirty = self.panel.bad_list = False
        self.panel.refresh()
        self.status.setText("列表已保存，当前设置未更改")

    def select(self):
        if (
            self.current()
            and not self.current()[2]
            and not self.running
            and confirm(self, "确认选用", self.current()[0] + "\n保存并应用后切换")
        ):
            self.selected = self.current()[0]
            self.accept()

    def uninstall(self):
        path = Path(self.current()[0])
        if confirm(
            self,
            "卸载模型",
            f"确定卸载以下 Pro 安装包？预计释放 {models.display(self.usage.get(str(path)))}\n{path}",
        ):
            self.begin_job(path)

    def begin_job(self, path):
        self.running = True
        self.update_buttons()
        self.bar.show()
        self.status.setText("正在核验安装记录…")
        self.bar.setRange(0, 0)
        self.job.start(path, (self.saved, self.selected))

    def complete(self, installed, message):
        self.running = False
        self.bar.hide()
        self.status.setText(message)
        self.scan()
