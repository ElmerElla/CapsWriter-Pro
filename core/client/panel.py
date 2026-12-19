import os
from dataclasses import asdict, replace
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

from core import models, online, catalog, profiles
from .model_dialog import ModelDialog, confirm
from .model_page import ModelPage
from core.settings import BASE, LANGUAGES, LOCALES, Settings

from .audio.stream import devices
from .shortcut_button import ShortcutButton


class Panel(QWidget):
    _ready = False

    def __init__(self, app):
        super().__init__()
        self.app = app
        self.controls = {}
        self.paths, self.bad_list = models.read_list()
        self.list_dirty = False
        self.relocated_to = self.retain = None
        self.dialog = None
        self.replacement = None
        self.model_enabled = app.options.enabled
        self.setWindowTitle("CapsWriter Pro · 控制面板")
        self.setWindowIcon(app.tray.icon())
        self.setMinimumSize(720, 520)
        self.resize(862, 646)
        self.setStyleSheet("""
        QWidget{font:14px 'Microsoft YaHei UI';color:#1c2c39;background:#ffffff}
        QLabel,QCheckBox{background:transparent}
        #title{font: bold 21px 'Segoe UI'}
        #muted{font-size:13px;color:#617286}
        #head{font-weight:bold;font-size:19px}
        #sidebar,QListWidget{background:#f2f6f7;border:none;border-radius:16px}
        QListWidget::item{padding:6px 14px;margin:2px 0;border-radius:9px}
        QListWidget::item:selected{background:#d9eee9;color:#075e52;font-weight:bold}
        QPushButton,QComboBox,QSpinBox,QDoubleSpinBox,QLineEdit,QPlainTextEdit{background:white;border:1px solid #d5dfe4;border-radius:8px;padding:7px 9px}
        QPushButton{padding:8px 14px;font-weight:600}
        QPushButton:hover{background:#edf6f4}
        QPushButton#save{background:#09695c;color:white;border:1px solid #09695c;padding:8px 24px}
        QPushButton#save:hover{background:#075349}
        QPushButton:disabled{color:#93a1aa}
        QSpinBox:disabled,QDoubleSpinBox:disabled,QLineEdit:disabled,QPlainTextEdit:disabled,QComboBox:disabled{
            background:#eef2f5;border-color:#e1e7eb;color:#687887
        }
        QCheckBox:disabled{color:#687887}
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
        self.status.setMinimumWidth(332)
        self.status.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.PlainText)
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
        self.retry = retry = QPushButton("重启服务")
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
        self.model_page = ModelPage(self)
        self.stack.addWidget(self.model_page)
        self.nav.addItem("模型管理")
        self.model_state = self.page("识别设置", "")
        self.model_state.setTextFormat(Qt.PlainText)
        self.pending_model = QLabel()
        self.pending_model.setTextFormat(Qt.PlainText)
        self.pending_model.setWordWrap(True)
        self.form.addRow(self.pending_model)
        self.combo("language", "识别语言", LANGUAGES)
        self.check("itn", "识别时规范化数字、日期等表达")
        self.number("top_k", "热词候选数", 1, 100)
        self.number("segment", "长语音分段", 5, 120, " 秒")
        self.number("overlap", "分段重叠", 0, 119, " 秒")
        model = self.bind("model", QLineEdit(self))
        model.hide()
        self.recognition_hint = QLabel(objectName="muted")
        self.recognition_hint.setWordWrap(True)
        self.form.addRow(self.recognition_hint)
        self.verify = QPushButton("重新验证并应用")
        self.verify.clicked.connect(lambda: self.apply(force=True))
        self.form.addRow("", self.verify)
        self.page("文字与输出", "默认直接写入输入框。无法写入时，将结果复制到剪贴板。")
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
            if field == "server_words":
                self.model_words_hint = pane.findChild(QLabel)
        self.page(
            "服务与配置",
            "服务监听本机端口。启用线上模型后，听写音频会发送给所选服务商。",
        )
        self.service_page = self.form.parentWidget()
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
        self.reset = reset = QPushButton("恢复默认")
        reset.clicked.connect(
            lambda: self.populate(Settings(), "已载入默认值，保存后生效")
        )
        bottom.addWidget(reset)
        self.note = QLabel(objectName="muted")
        recorder.feedback.connect(self.message)
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        bottom.addWidget(self.note, 1)
        self.discard = QPushButton("放弃待应用更改")
        self.discard.clicked.connect(self.confirm_discard)
        bottom.addWidget(self.discard)
        self.partial = QPushButton("仅保存普通设置")
        self.partial.setToolTip(
            "保留已配置的模型、设备、热键、端口、识别参数及模型热词"
        )
        self.partial.clicked.connect(lambda: self.apply(ordinary=True))
        bottom.addWidget(self.partial)
        self.save = save = QPushButton("保存并应用", objectName="save")
        save.clicked.connect(self.apply)
        bottom.addWidget(save)
        layout.addLayout(bottom)
        self.nav.setCurrentRow(0)
        for field in (
            "model",
            "device",
            "language",
            "itn",
            "top_k",
            "segment",
            "overlap",
            "port",
            "server_words",
        ):
            control = self.controls[field]
            if isinstance(control, QComboBox):
                control.currentIndexChanged.connect(self.show_partial)
            elif isinstance(control, QCheckBox):
                control.toggled.connect(self.show_partial)
            elif isinstance(control, QSpinBox):
                control.valueChanged.connect(self.show_partial)
            else:
                control.textChanged.connect(self.show_partial)
        recorder.feedback.connect(self.show_partial)

    def show_partial(self, *_):
        self.partial.setVisible(
            not self.app.phase
            and not self.model_page.running
            and self.options().changed_service(self.app.options)
        )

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
        return self.hint(description)

    def hint(self, text):
        label = QLabel(text, objectName="muted")
        label.setWordWrap(True)
        self.form.addRow(label)
        return label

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
        self.model_enabled = options.enabled
        for key, value in asdict(options).items():
            if key == "enabled":
                continue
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
        self.refresh()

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
        return Settings(**values, enabled=self.model_enabled)

    def message(self, text):
        self.note.setStyleSheet(
            "color:#b42318;font-weight:600" if "冲突" in text else ""
        )
        self.note.setText(text)

    def manage(self):
        self.dialog = ModelDialog(self)
        if self.dialog.exec():
            path = self.dialog.selected
            self.relocated_to = self.dialog.relocated_to
            self.list_dirty |= self.paths != self.dialog.paths
            self.paths = self.dialog.paths
            self.choose_model(path, confirmed=True)
        self.dialog.deleteLater()
        self.dialog = None
        if self.model_page.isVisible():
            self.model_page.scan()
        self.refresh()

    def model_name(self, value):
        if value == online.ID:
            return online.NAME
        if online.is_online(value):
            try:
                return profiles.load(value)["name"]
            except ValueError:
                return "线上配置缺失"
        return catalog.title(value)

    def model_info(self, value):
        if value == online.ID:
            return online.NAME + " · api.openai.com"
        if online.is_online(value):
            try:
                data = profiles.load(value)
                return (
                    data["name"]
                    + " · "
                    + data["model"]
                    + "\n"
                    + data["url"]
                    + "\n发送字段："
                    + (
                        ", ".join([*data["body"], *data["query"], *data["headers"]])
                        if data["mode"] != "WAV"
                        else "WAV 音频"
                    )
                )
            except ValueError:
                return "线上配置缺失"
        return catalog.title(value) + "\n" + catalog.path(value)

    def model_action(self, model, action):
        a = self.app
        old = a.options
        pending = self.options().model
        messages = {
            "停用": "停止听写，保留选择。重启后仍停用。",
            "取消选用": "停止使用并清空选择，保留文件和配置。",
            "撤销": "仅撤销待应用的模型，不影响当前听写。",
            "启用": "启用此模型。",
        }
        prompt = messages[action]
        if action == "启用" and online.is_online(model):
            prompt += "听写时上传音频和已配置的字段，可能计费。"
        if not confirm(
            self,
            "确认" + ("取消选用" if action == "撤销" else action),
            self.model_info(model) + "\n" + prompt,
        ):
            return
        if (
            a.options != old
            or pending != self.options().model
            or a.phase
            or self.model_page.running
        ):
            return
        if action == "撤销" and pending == model:
            self.replacement = None
            self.model_enabled = old.enabled
            self.controls["model"].setText(old.model)
            self.relocated_to = None
            if a.draft:
                a.draft = replace(self.options(), model=old.model, enabled=old.enabled)
            self.message("已撤销待选模型")
        elif old.model == model:
            if a.busy() or a.service and not a.ready:
                self.message("请等待本次听写或服务启动结束")
                return
            if action == "启用":
                if pending != model:
                    self.message("请先取消待选模型")
                    return
                self.enable_draft = self.options()
                a.apply_settings(replace(old, enabled=True))
                return
            clear = action == "取消选用"
            if (
                clear
                and Path(model).is_absolute()
                and model not in self.paths
                and not models.managed(model)
                and Path(model)
                != BASE / "models" / "SenseVoice-Small" / "Sensevoice-Small-ONNX"
                and model != os.getenv("CAPSWRITER_MODEL")
            ):
                try:
                    kept, _ = models.read_list()
                    models.save_list(kept + [model])
                    self.paths.append(model)
                except (ValueError, OSError):
                    self.message("无法保留原目录登记，已取消操作")
                    return
            if not a.deactivate(clear):
                self.message(a.note or "停止失败，请重试")
                return
            if pending == old.model:
                self.model_enabled = False
                self.controls["model"].setText(a.options.model)
                if a.draft:
                    a.draft = self.options()
            self.message("已取消选用" if clear else "模型已停用")
        self.refresh()

    def choose_model(self, model, confirmed=False):
        if not model:
            return
        before = self.options().model
        if not confirmed:
            msg = self.model_info(model) + "\n点击「保存并应用」后，才会切换到此模型。"
            if before != self.app.options.model:
                msg += "\n将替换待选的 " + self.model_name(before)
            if not confirm(self, "确认选用", msg):
                return
        if self.app.phase or self.model_page.running or before != self.options().model:
            return
        self.model_enabled = True
        self.controls["model"].setText(model)
        self.message(
            "已选用，请保存并应用"
            if model != self.app.options.model
            else "已选回当前配置"
        )
        self.refresh()

    def cancel_download(self):
        self.model_page.job.cancelled.set()

    def apply(self, ordinary=False, force=False):
        if self.model_page.running or self.app.phase:
            return
        options = self.options()
        cloud = online.is_online(options.model)
        kind = catalog.parts(options.model)[1] if options.model and not cloud else ""
        adjust_overlap = kind == "F" and options.overlap >= options.segment
        language = options.language
        if kind == "Z" and language not in ("auto", "zh"):
            language = "zh"
        elif (kind == "P" and language not in ("auto", "zh", "en")) or (
            kind == "W" and language == "yue"
        ):
            language = "auto"
        if not ordinary and (
            adjust_overlap
            or language != options.language
            or options.model != self.app.options.model
            or force
            or options.enabled != self.app.options.enabled
        ):
            title = "启用线上识别" if cloud else "确认应用模型"
            note = (
                "当前："
                + self.model_name(self.app.options.model)
                + "\n应用："
                + self.model_info(options.model)
            )
            if adjust_overlap:
                note += (
                    f"\n分段为 {options.segment} 秒，重叠为 {options.overlap} 秒。"
                    "\n此模型要求重叠短于分段。确认后将重叠改为 1 秒，分段不变。"
                    "\n也可取消后在「识别设置」手动调整。"
                )
            if language != options.language:
                note += f"\n此模型不支持指定{LANGUAGES[options.language]}，确认后识别语言将改为{LANGUAGES[language]}。"
            if cloud:
                note += "\n听写时将上传音频和已配置的字段，可能计费。应用时不联网。"
            if (
                not confirm(self, title, note)
                or self.options() != options
                or self.app.phase
            ):
                self.message("已取消切换，当前模型未更改")
                return
            if adjust_overlap:
                self.controls["overlap"].setValue(1)
                options = replace(options, overlap=1)
            if language != options.language:
                control = self.controls["language"]
                control.setCurrentIndex(control.findData(language))
                options = replace(options, language=language)
        if options == self.app.options and self.list_dirty and not force:
            self.save_paths(False)
            return
        # Older releases persisted only the selected path. Stage it separately
        # so a failed switch or "save list only" cannot commit the migration.
        self.retain = None
        previous = Path(self.app.options.model)
        target = Path(options.model)
        if (
            not ordinary
            and target != previous
            and previous.is_absolute()
            and previous not in map(Path, self.paths)
            and previous != Path(os.getenv("CAPSWRITER_MODEL", ""))
            and previous
            != BASE / "models" / "SenseVoice-Small" / "Sensevoice-Small-ONNX"
            and not models.managed(previous)
            and not (self.relocated_to and target == Path(self.relocated_to))
        ):
            self.retain = str(previous)
        self.app.apply_settings(options, ordinary=ordinary, force=force)

    def save_paths(self, applied):
        try:
            models.save_list(self.paths, [self.app.options.model])
            self.list_dirty = self.bad_list = False
            if not applied:
                self.app.note = "列表已保存"
        except (ValueError, OSError):
            self.app.note = (
                "设置已应用，" if applied else ""
            ) + "列表未保存，请单独重试"
        self.message(self.app.note)
        self.refresh()

    def applied(self, result):
        if getattr(self, "enable_draft", None) is not None:
            draft = self.enable_draft
            self.enable_draft = None
            self.app.draft = None
            self.populate(
                replace(draft, enabled=self.app.options.enabled), self.app.note
            )
            return
        if result == "COMMITTED":
            if self.replacement and self.app.options.model == self.replacement[1]:
                try:
                    catalog.register(self.replacement[0], True)
                except (OSError, ValueError):
                    self.app.note = "设置已应用，原位置登记未移除"
                self.replacement = None
            if self.retain:
                self.paths.append(self.retain)
                self.list_dirty = True
            self.relocated_to = None
            if self.list_dirty:
                self.save_paths(True)
        self.retain = None
        self.message(self.app.note)
        self.refresh()

    def confirm_discard(self):
        if self.options().model != self.app.options.model and not confirm(
            self, "放弃更改", "撤销待选模型和其他未应用的修改？"
        ):
            return
        self.abandon()

    def abandon(self):
        self.app.draft = None
        self.relocated_to = self.retain = self.replacement = None
        self.app.note = ""
        self.paths, self.bad_list = models.read_list()
        self.list_dirty = False
        self.populate(self.app.options)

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
                self.options().export(Path(path))
                self.message("已导出设置和词表")
            except (OSError, ValueError):
                self.message("无法导出，请检查目录与参数")

    def showEvent(self, event):
        if not self.app.draft and not self.list_dirty:
            self.relocated_to = None
            self.paths, self.bad_list = models.read_list()
        self.populate(self.app.draft or self.app.options, self.app.note)

    def hideEvent(self, event):
        if self.app.draft and not self.app.phase:
            self.app.draft = self.options()
        super().hideEvent(event)

    def toggle(self):
        if self.app.ready:
            self.app.pause()
        else:
            self.app.retry()
        self.refresh()

    def status_changed(self):
        # Dictation changes only the label. A full refresh also reads the
        # entire hotword editor and decrypts both model descriptions.
        if self.app.ready and self._ready:
            self.status.setText("●  " + self.app.status.text())
        else:
            self.refresh()

    def refresh(self):
        a = self.app
        self._ready = a.ready
        self.status.setText("●  " + a.status.text())
        self.status.setStyleSheet("color:#086454" if a.ready else "color:#87591a")
        self.pause.setText("暂停听写" if a.ready else "恢复听写")
        unlocked = not a.phase
        self.stack.setEnabled(unlocked)
        self.retry.setEnabled(unlocked and a.options.enabled and bool(a.options.model))
        editable = unlocked and not self.model_page.running
        self.save.setEnabled(editable)
        self.reset.setEnabled(editable)
        self.service_page.setEnabled(editable)
        self.verify.setEnabled(editable)
        self.pause.setEnabled(
            unlocked
            and a.options.enabled
            and bool(a.options.model)
            and (a.ready or a.service is None)
        )
        self.discard.setVisible(
            editable
            and bool(
                a.draft
                or self.list_dirty
                or self.controls["model"].text() != a.options.model
            )
        )
        self.show_partial()
        if a.phase:
            self.message(a.note)
        self.model_page.refresh()
        selected = self.controls["model"].text()
        local = not online.is_online(selected)
        kind = catalog.parts(selected)[1] if local else ""
        for key in ("itn", "top_k", "segment", "overlap", "server_words"):
            supported = local and (
                kind == "F" or key == "itn" and kind == "S" or key == "segment"
            )
            control = self.controls[key]
            control.setEnabled(supported)
            if isinstance(control, QSpinBox):
                control.setButtonSymbols(
                    QSpinBox.UpDownArrows if supported else QSpinBox.NoButtons
                )
        self.model_words_hint.setText(
            "每行一个词，建议使用较长的专有名称。"
            if local
            else "模型热词仅用于本地识别。线上模型可在配置中填写提示词。"
        )
        self.recognition_hint.setText(
            "这些参数用于本地模型。分段重叠时间须短于每段时长。"
            if kind == "F"
            else "此模型不使用分段重叠。灰色参数不可编辑，已保留原值。"
        )
        current = "当前使用" if a.ready else ("已暂停" if a.paused else "未运行")
        if not a.options.enabled:
            current = "已停用" if a.options.model else "未启用"
        active = self.model_name(a.options.model)
        if online.is_online(a.options.model):
            active += " · 听写时会上传音频"
        self.model_state.setText(f"{current}   ·   {active}")
        self.model_state.setToolTip(self.model_info(a.options.model))
        self.pending_model.setText("待应用 · " + self.model_name(selected))
        self.pending_model.setToolTip(self.model_info(selected))
        self.pending_model.setVisible(selected != a.options.model)
