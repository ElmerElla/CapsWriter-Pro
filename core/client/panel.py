from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QStackedWidget,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from core.settings import BASE, LANGUAGES, LOCALES, Settings

from .audio.stream import devices
from .shortcut_button import ShortcutButton


class Panel(QWidget):
    def __init__(self, app):
        super().__init__()
        self.app = app
        self.controls = {}
        self.setWindowTitle("CapsWriter Pro · 控制面板")
        self.setWindowIcon(app.tray.icon())
        self.setMinimumSize(720, 520)
        self.resize(764, 552)
        self.setStyleSheet("""
        QWidget{font:14px 'Microsoft YaHei UI';color:#1c2c39;background:#ffffff}
        QLabel,QCheckBox{background:transparent}
        #title{font: bold 21px 'Segoe UI'}
        #muted{font-size:13px;color:#617286}
        #head{font-weight:bold;font-size:19px}
        #sidebar,QListWidget{background:#f2f6f7;border:none;border-radius:16px}
        QListWidget::item{padding:11px 14px;margin:2px 0;border-radius:9px}
        QListWidget::item:selected{background:#d9eee9;color:#075e52;font-weight:bold}
        QPushButton,QComboBox,QSpinBox,QDoubleSpinBox,QLineEdit,QPlainTextEdit{background:white;border:1px solid #d5dfe4;border-radius:8px;padding:7px 9px}
        QPushButton{padding:8px 14px;font-weight:600}
        QPushButton:hover{background:#edf6f4}
        QPushButton#save{background:#09695c;color:white;border:1px solid #09695c;padding:8px 24px}
        QPushButton#save:hover{background:#075349}
        QPushButton:disabled{color:#93a1aa}
        QComboBox:focus,QLineEdit:focus,QPlainTextEdit:focus{border-color:#087e71}
        QTabWidget::pane{border:0} QTabBar::tab{padding:9px;background:#f1f4f5}
        QTabBar::tab:selected{background:#def1eb;color:#065d50}
        """)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 16, 22, 18)
        layout.setSpacing(15)
        top = QHBoxLayout()
        logo = QLabel()
        logo.setPixmap(self.windowIcon().pixmap(34, 34))
        top.addWidget(logo)
        top.addSpacing(4)
        top.addWidget(QLabel("CapsWriter Pro", objectName="title"))
        top.addStretch()
        self.status = QLabel()
        top.addWidget(self.status)
        layout.addLayout(top)
        body = QHBoxLayout()
        layout.addLayout(body, 1)
        side = QFrame(objectName="sidebar")
        side.setFixedWidth(172)
        left = QVBoxLayout(side)
        left.setContentsMargins(12, 12, 12, 14)
        self.nav = QListWidget()
        self.nav.setFocusPolicy(Qt.NoFocus)
        self.stack = QStackedWidget()
        self.nav.currentRowChanged.connect(self.stack.setCurrentIndex)
        left.addWidget(self.nav)
        self.pause = QPushButton()
        self.pause.clicked.connect(self.toggle)
        left.addWidget(self.pause)
        retry = QPushButton("重启服务")
        retry.clicked.connect(app.retry)
        left.addWidget(retry)
        body.addWidget(side)
        body.addSpacing(16)
        body.addWidget(self.stack, 1)
        self.page("听写与快捷键", "按住说话，松开识别。识别完成时填入当前输入框。")
        self.combo(
            "device", "麦克风", {"": "系统默认输入设备", **{k: k for k in devices()}}
        )
        recorder = self.bind("key", ShortcutButton())
        self.form.addRow("按住听写", recorder)
        self.number("hold", "长按时间", 100, 2000, " 毫秒", 50)
        self.combo(
            "placement",
            "浮层位置",
            {
                "cursor": "底部居中 · 鼠标所在屏幕（Codex）",
                "input": "底部居中 · 输入窗口所在屏幕",
                "center": "屏幕正中 · 输入窗口所在屏幕",
            },
        )
        self.combo(
            "motion",
            "浮层动效",
            {"system": "跟随系统", "normal": "完整动效", "reduced": "减少动效"},
        )
        self.hint("听写和识别期间可切换窗口。按 Esc 取消，短按保留原键功能。")
        self.page("识别与模型", "SenseVoice Small   ·   本机 CPU 离线识别")
        self.combo("language", "识别语言", LANGUAGES)
        self.check("itn", "识别时规范化数字、日期等表达")
        self.number("top_k", "热词候选数", 1, 100)
        self.number("segment", "长语音分段", 5, 120, " 秒")
        self.number("overlap", "分段重叠", 0, 119, " 秒")
        path = self.line("model", "模型目录")
        browse = QPushButton("选择模型目录")
        browse.clicked.connect(
            lambda: path.setText(
                QFileDialog.getExistingDirectory(self, "选择模型目录", path.text())
                or path.text()
            )
        )
        self.form.addRow("", browse)
        self.page(
            "文字与输出", "默认直接写入输入框。无法写入时，将结果复制到剪贴板。"
        )
        self.check("paste", "所有应用均使用剪贴板粘贴")
        self.line("paste_apps", "强制粘贴应用", "用逗号分隔进程名，例如 app.exe")
        self.line("trash_punc", "删除末尾标点", "留空保留所有标点")
        self.number("trash_punc_thresh", "短句长度上限", 0, 999, " 个单位")
        self.line("trash_punc_apps", "总是去标点", "用逗号分隔进程名")
        self.combo("traditional", "繁简转换", LOCALES)
        self.check("format_spell", "调整中英文间距，合并拼读字母")
        self.hint("长度按汉字、英文单词和数字组计算。填 0 表示不限长度。")
        self.page("热词与规则", "支持原版三个词表。可直接编辑，也可以从文件导入。")
        tabs = QTabWidget()
        self.form.addRow(tabs)
        for field, title, desc in [
            ("words", "客户端热词", "目标词 | 别名 ~~~ 排除词"),
            ("server_words", "模型热词", "每行一个词，建议使用较长的专有名称。"),
            ("replacements", "替换规则", "正则表达式 = 替换文本，等号两侧各留空格。"),
        ]:
            pane = QWidget()
            col = QVBoxLayout(pane)
            if field == "words":
                row = QHBoxLayout()
                row.addWidget(self.bind("hot", QCheckBox("启用音素匹配")))
                row.addStretch()
                row.addWidget(QLabel("相似度门槛"))
                score = self.bind("hot_thresh", QDoubleSpinBox())
                score.setRange(0.5, 1)
                score.setSingleStep(0.01)
                row.addWidget(score)
                col.addLayout(row)
            if field == "replacements":
                col.addWidget(self.bind("hot_rule", QCheckBox("启用规则替换")))
            col.addWidget(QLabel(desc, objectName="muted"))
            editor = self.bind(field, QPlainTextEdit())
            editor.setPlaceholderText("每行一条，# 开头的行会被忽略")
            col.addWidget(editor)
            button = QPushButton("从文件导入…")
            button.clicked.connect(lambda _, widget=editor: self.import_words(widget))
            col.addWidget(button, 0, Qt.AlignRight)
            tabs.addTab(pane, title)
        self.page("服务与配置", "服务只监听本机。修改识别服务参数后，保存时自动重启。")
        self.number("port", "本机端口", 0, 65535)
        self.controls["port"].setSpecialValueText("自动选择空闲端口")
        self.combo(
            "log_level",
            "日志级别",
            {"INFO": "状态与耗时", "WARNING": "警告及错误", "ERROR": "仅错误"},
        )
        self.hint(
            "不记录录音或转录正文。导入原版时，只读取支持的选项与词表，不执行配置脚本。"
        )
        for title, handler in [
            ("从原版目录导入…", self.import_legacy),
            ("导入 Pro 设置…", self.import_pro),
            ("导出当前设置…", self.export),
            ("编辑原版配置副本…", self.edit_legacy),
        ]:
            b = QPushButton(title)
            b.clicked.connect(handler)
            self.form.addRow("", b)
        bottom = QHBoxLayout()
        reset = QPushButton("恢复默认")
        reset.clicked.connect(
            lambda: self.populate(Settings(), "已载入默认值，保存后生效")
        )
        bottom.addWidget(reset)
        self.note = QLabel(objectName="muted")
        self.note.setWordWrap(True)
        recorder.feedback.connect(self.message)
        bottom.addWidget(self.note, 1)
        save = QPushButton("保存并应用", objectName="save")
        save.clicked.connect(self.apply)
        bottom.addWidget(save)
        layout.addLayout(bottom)
        self.nav.setCurrentRow(0)

    def page(self, name, description):
        page = QWidget()
        self.stack.addWidget(page)
        self.nav.addItem(name)
        self.form = QFormLayout(page)
        self.form.setContentsMargins(0, 8, 6, 0)
        self.form.setHorizontalSpacing(22)
        self.form.setVerticalSpacing(11)
        self.form.setLabelAlignment(Qt.AlignLeft | Qt.AlignVCenter)
        self.form.setFieldGrowthPolicy(QFormLayout.AllNonFixedFieldsGrow)
        self.form.addRow(QLabel(name, objectName="head"))
        self.hint(description)

    def hint(self, text):
        label = QLabel(text, objectName="muted")
        label.setWordWrap(True)
        self.form.addRow(label)

    def bind(self, key, widget):
        widget.setObjectName(key)
        self.controls[key] = widget
        return widget

    def combo(self, k, label, items):
        widget = self.bind(k, QComboBox())
        widget.setSizeAdjustPolicy(QComboBox.AdjustToMinimumContentsLengthWithIcon)
        for value, title in items.items():
            widget.addItem(title, value)
        self.form.addRow(label, widget)

    def check(self, k, text):
        self.form.addRow(self.bind(k, QCheckBox(text)))

    def number(self, k, label, lo, hi, suffix="", step=1):
        spin = self.bind(k, QSpinBox())
        spin.setRange(lo, hi)
        spin.setSuffix(suffix)
        spin.setSingleStep(step)
        self.form.addRow(label, spin)

    def line(self, k, label, placeholder=""):
        line = self.bind(k, QLineEdit())
        line.setPlaceholderText(placeholder)
        self.form.addRow(label, line)
        return line

    def populate(self, options, note=""):
        for key, value in asdict(options).items():
            w = self.controls[key]
            if isinstance(w, QComboBox):
                if w.findData(value) < 0:
                    w.addItem("未连接 · " + str(value), value)
                w.setCurrentIndex(w.findData(value))
            elif isinstance(w, QCheckBox):
                w.setChecked(value)
            elif isinstance(w, QPlainTextEdit):
                w.setPlainText(value)
            elif isinstance(w, QLineEdit):
                w.setText(value)
                w.setCursorPosition(0)
            else:
                w.setValue(value)
        self.message(note)

    def options(self):
        values = {}
        for k, w in self.controls.items():
            if isinstance(w, QComboBox):
                values[k] = w.currentData()
            elif isinstance(w, QCheckBox):
                values[k] = w.isChecked()
            elif isinstance(w, QPlainTextEdit):
                values[k] = w.toPlainText()
            elif isinstance(w, QLineEdit):
                values[k] = w.text()
            else:
                values[k] = w.value()
        return Settings(**values)

    def message(self, text):
        self.note.setStyleSheet(
            "color:#b42318;font-weight:600" if "冲突" in text else ""
        )
        self.note.setText(text)

    def apply(self):
        try:
            options = self.options()
            if options.device and options.device not in devices():
                raise ValueError("所选麦克风未连接")
            self.app.apply_settings(options)
            self.message("已保存，服务就绪后生效")
        except ValueError as e:
            self.message(str(e))
        except OSError:
            self.message("保存失败，请检查目录权限")

    def import_words(self, widget):
        path = QFileDialog.getOpenFileName(self, "导入词表", str(BASE), "文本 (*.txt)")[
            0
        ]
        if path:
            try:
                widget.setPlainText(Path(path).read_text("utf-8-sig"))
                self.message("已载入，保存后生效")
            except (OSError, UnicodeError):
                self.message("无法读取，请选择 UTF-8 文本")

    def edit_legacy(self):
        from .legacy import LegacyEditor

        LegacyEditor(self).exec()

    def import_legacy(self):
        path = QFileDialog.getExistingDirectory(
            self, "选择 CapsWriter-Offline 目录", str(BASE)
        )
        if path:
            try:
                self.populate(
                    self.options().import_legacy(Path(path)),
                    "已载入兼容项及词表，保存后生效",
                )
            except Exception:
                self.message("导入失败，请检查原版配置文件与词表格式")

    def import_pro(self):
        import json

        path = QFileDialog.getOpenFileName(self, "导入设置", "", "JSON (*.json)")[0]
        if path:
            try:
                self.populate(
                    Settings(**json.loads(Path(path).read_text("utf-8-sig"))).validate(
                        False
                    ),
                    "已载入，保存后生效",
                )
            except Exception:
                self.message("无法读取这份设置")

    def export(self):
        path = QFileDialog.getSaveFileName(
            self, "导出设置", "CapsWriterPro.json", "JSON (*.json)"
        )[0]
        if path:
            try:
                self.options().save(Path(path))
                self.message("已导出设置和词表")
            except (OSError, ValueError):
                self.message("无法导出，请检查目录与参数")

    def showEvent(self, event):
        self.populate(self.app.options)
        self.refresh()

    def toggle(self):
        if self.app.ready:
            self.app.stop("已暂停")
        else:
            self.app.retry()
        self.refresh()

    def refresh(self):
        a = self.app
        self.status.setText("●  " + a.status.text())
        self.status.setStyleSheet("color:#086454" if a.ready else "color:#87591a")
        self.pause.setText("暂停听写" if a.ready else "恢复听写")
        self.pause.setEnabled(a.ready or a.service is None)
