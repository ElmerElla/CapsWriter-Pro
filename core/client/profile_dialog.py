"""Edit data-only request mappings and preview their generated form."""

import json
import threading
import time
import uuid
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QDialog,
    QFormLayout,
    QLineEdit,
    QLabel,
    QComboBox,
    QTabWidget,
    QPlainTextEdit,
    QPushButton,
    QHBoxLayout,
    QVBoxLayout,
    QWidget,
    QTableWidget,
    QHeaderView,
    QScrollArea,
    QCheckBox,
)
from core import profiles, online, probe
from .model_dialog import confirm


def combo(items, current):
    w = QComboBox()
    w.addItems(items)
    w.setCurrentText(current)
    return w


def button(row, label, fn):
    w = QPushButton(label)
    w.setAutoDefault(False)
    w.clicked.connect(lambda: fn())
    row.addWidget(w)
    return w


def decode(text):
    def unique(pairs):
        d = dict(pairs)
        if len(d) != len(pairs):
            raise ValueError("JSON 有重复字段")
        return d

    try:
        return json.loads(text, object_pairs_hook=unique)
    except json.JSONDecodeError as exc:
        raise ValueError(f"JSON 第 {exc.lineno} 行格式有误") from None


class ProfileDialog(QDialog):
    finished_test = Signal(str, bool)

    def __init__(self, parent, provider, ref=None, seed=None):
        super().__init__(parent)
        self.ref = ref
        self.saved = None
        self.provider = provider
        self.busy = False
        self.verified = None
        self.setWindowTitle("配置线上模型")
        self.resize(740, 546)
        d = profiles.load(ref) if ref else (seed or profiles.initial(provider))
        self.original_fields = list(d["fields"])
        outer = QVBoxLayout(self)
        self.tabs = tabs = QTabWidget()
        outer.addWidget(tabs)
        main = QWidget()
        tabs.addTab(main, "接口")
        form = QFormLayout(main)
        self.name = QLineEdit(d["name"])
        self.url = QLineEdit(d["url"])
        self.url.setCursorPosition(0)
        self.model = QLineEdit(d["model"])
        self.auth = combo(["Bearer", "X-API-Key", "无"], d["auth"])
        self.auth.setEditable(True)
        self.auth.setCurrentText(d["auth"])
        self.key = QLineEdit(d["key"])
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("密文字段 · 仅用于鉴权请求头")
        self.mode = combo(["multipart", "JSON", "WAV"], d["mode"])
        self.result = QLineEdit(d["result"])
        self.result.setPlaceholderText("留空表示纯文本")
        for title, w in [
            ("名称", self.name),
            ("完整 HTTPS 地址", self.url),
            ("模型 ID", self.model),
            ("鉴权 / 请求头名", self.auth),
            ("API Key", self.key),
            ("请求类型", self.mode),
            ("返回文字路径", self.result),
        ]:
            form.addRow(title, w)
        note = QLabel(
            "保存时在本机加密。修改地址、鉴权会清空密钥。测试将上传随包合成语音，可能计费。",
            objectName="muted",
        )
        note.setWordWrap(True)
        form.addRow(note)
        self.url.textChanged.connect(self.clear_keys)
        self.auth.currentTextChanged.connect(self.clear_keys)
        if provider != "custom":
            for w in [self.url, self.model, self.auth, self.mode, self.result]:
                w.setEnabled(False)
        if provider == "qwen":
            self.region = combo(
                ["北京", "新加坡"], "新加坡" if "southeast" in d["url"] else "北京"
            )
            self.workspace = QLineEdit(
                d["url"].split("//")[1].split(".")[0].replace("{workspace}", "")
            )
            form.insertRow(1, "地域", self.region)
            form.insertRow(2, "业务空间 ID", self.workspace)
            self.region.currentIndexChanged.connect(self.endpoint)
            self.workspace.textChanged.connect(self.endpoint)
        if provider == "custom":
            fields = QWidget()
            tabs.addTab(fields, "表单字段")
            layout = QVBoxLayout(fields)
            self.table = QTableWidget(0, 7)
            self.table.verticalHeader().setSectionsMovable(True)
            self.table.verticalHeader().setToolTip("拖动行号调整顺序")
            self.table.setHorizontalHeaderLabels(
                [
                    "变量名",
                    "显示名称",
                    "类型",
                    "默认值",
                    "选项或范围",
                    "必填",
                    "说明",
                ]
            )
            self.table.horizontalHeaderItem(4).setToolTip(
                "下拉选项或数字上下限，用逗号分隔"
            )
            header = self.table.horizontalHeader()
            header.setSectionResizeMode(QHeaderView.Stretch)
            header.setSectionResizeMode(5, QHeaderView.ResizeToContents)
            self.table.setStyleSheet("QLineEdit,QComboBox{padding:4px 5px}")
            layout.addWidget(self.table)
            layout.addWidget(
                QLabel(
                    "拖动行号排序。下拉选项或数字上下限用逗号分隔，例如 1,5。",
                    objectName="muted",
                )
            )
            row = QHBoxLayout()
            layout.addLayout(row)
            button(row, "新增字段", self.add_field)
            button(
                row,
                "删除选中字段",
                self.remove_field,
            )
            for field in d["fields"]:
                self.add_field(field)
            self.body = QPlainTextEdit(
                json.dumps(d["body"], ensure_ascii=False, indent=2)
            )
            self.extra = QPlainTextEdit(
                json.dumps(
                    {
                        k: d.get(k, {})
                        for k in ("headers", "query", "success", "language_map")
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            for label, editor, note in [
                (
                    "请求体",
                    self.body,
                    "JSON 对象，值可填 $model、$language 或 $变量名。表单文件用 $file，JSON 音频用 $uri 或 $base64，WAV 直传忽略请求体。",
                ),
                (
                    "更多参数",
                    self.extra,
                    'headers 为普通请求头，query 为查询参数，success 为响应成功条件，例如 {"code": 0}。language_map 可将 zh 映射到 zh-CN，空字符串省略。请在接口页填写密钥。',
                ),
            ]:
                w = QWidget()
                col = QVBoxLayout(w)
                tip = QLabel(note)
                tip.setWordWrap(True)
                col.addWidget(tip)
                col.addWidget(editor)
                tabs.addTab(w, label)
            self.preview = QScrollArea()
            self.preview.setWidgetResizable(True)
            tabs.addTab(self.preview, "填写表单")
            self.inputs = {}
            tabs.currentChanged.connect(self.preview_form)
            self.preview_form(tabs.count() - 1)
            example = QWidget()
            ex = QVBoxLayout(example)
            ex.addWidget(QLabel("粘贴示例响应，使用接口页的文字路径离线检查。"))
            self.response = QPlainTextEdit()
            ex.addWidget(self.response)
            button(ex, "提取文字", self.extract)
            tabs.addTab(example, "响应示例")
        if provider == "custom":
            self.include_prompt = QCheckBox("测试时也发送提示词（prompt 字段）")
            outer.addWidget(self.include_prompt)
        self.note = QLabel()
        self.note.setTextFormat(Qt.PlainText)
        self.note.setWordWrap(True)
        outer.addWidget(self.note)
        buttons = QHBoxLayout()
        outer.addLayout(buttons)
        button(buttons, "复制为自定义", self.copy_template)
        button(buttons, "检查配置", lambda: self.submit("check"))
        button(buttons, "测试识别", lambda: self.submit("test"))
        button(buttons, "取消", self.reject)
        button(buttons, "保存配置", lambda: self.submit("save")).setObjectName("save")
        self.finished_test.connect(self.test_result)

    def extra_values(self):
        extra = decode(self.extra.toPlainText())
        if not isinstance(extra, dict) or set(extra) - {
            "headers",
            "query",
            "success",
            "language_map",
        }:
            raise ValueError("更多参数仅支持 headers、query、success、language_map")
        return extra

    def copy_template(self):
        seed = profiles.initial(self.provider)
        if self.provider == "custom":
            try:
                seed.update(
                    body=decode(self.body.toPlainText()),
                    fields=[dict(f, value="") for f in self.fields()],
                    **self.extra_values(),
                )
            except ValueError as exc:
                self.note.setText(str(exc))
                return
        seed.update(
            name=self.name.text() + " 副本",
            provider="custom",
            url=self.url.text(),
            model=self.model.text(),
            result=self.result.text(),
            mode=self.mode.currentText(),
            auth=self.auth.currentText(),
            key="",
        )
        dialog = ProfileDialog(self, "custom", seed=seed)
        if dialog.exec():
            self.saved = dialog.saved
            self.accept()
        dialog.deleteLater()

    def extract(self):
        try:
            data = {
                "result": self.result.text().strip(),
                "success": decode(self.extra.toPlainText()).get("success", {}),
            }
            self.note.setText(
                profiles.result(data, self.response.toPlainText().encode())[:180]
                or "未找到文字"
            )
        except Exception:
            self.note.setText("请核对返回路径和示例格式")

    def endpoint(self):
        region = ["cn-beijing", "ap-southeast-1"][self.region.currentIndex()]
        self.url.setText(
            "https://"
            + self.workspace.text().strip()
            + "."
            + region
            + ".maas.aliyuncs.com/compatible-mode/v1/chat/completions"
        )
        self.url.setCursorPosition(0)

    def clear_keys(self):
        self.key.clear()
        for f in self.original_fields:
            if f["type"] == "密文":
                f["value"] = ""
        for w in getattr(self, "inputs", {}).values():
            if isinstance(w, QLineEdit) and w.echoMode() == QLineEdit.Password:
                w.clear()

    def remove_field(self):
        r = self.table.currentRow()
        if r < 0:
            return
        name = self.table.cellWidget(r, 0).text().strip()

        def references(obj, path):
            if isinstance(obj, (dict, list)):
                for k, v in obj.items() if isinstance(obj, dict) else enumerate(obj):
                    yield from references(v, f"{path}.{k}")
            elif obj == "$" + name:
                yield path

        try:
            paths = [
                *references(decode(self.body.toPlainText()), "请求体"),
                *references(decode(self.extra.toPlainText()), "更多参数"),
            ]
        except ValueError as exc:
            self.note.setText(str(exc))
            return
        if not confirm(
            self,
            "删除表单字段",
            name + ("\n仍被引用，请同步修改：" + "、".join(paths) if paths else ""),
        ):
            return
        self.table.removeRow(r)
        self.inputs.pop(name, None)
        self.original_fields = [f for f in self.original_fields if f["name"] != name]

    def add_field(self, f=None):
        f = f or {}
        t = self.table
        r = t.rowCount()
        t.insertRow(r)
        t.setRowHeight(r, 42)
        req = QCheckBox()
        req.setChecked(f.get("required", False))
        for c, w in enumerate(
            [
                QLineEdit(f.get("name", "")),
                QLineEdit(f.get("label", "")),
                combo(["文本", "密文", "数字", "开关", "下拉"], f.get("type", "文本")),
                QLineEdit(str(f.get("default", ""))),
                QLineEdit(f.get("options", "")),
                req,
                QLineEdit(f.get("description", "")),
            ]
        ):
            t.setCellWidget(r, c, w)
        default = t.cellWidget(r, 3)

        def restrict(kind):
            if kind == "密文":
                default.clear()
            default.setEnabled(kind != "密文")

        t.cellWidget(r, 2).currentTextChanged.connect(restrict)
        restrict(t.cellWidget(r, 2).currentText())

    def fields(self):
        for position in range(self.table.rowCount()):
            r = self.table.verticalHeader().logicalIndex(position)
            name, label, kind, default, opts, req, desc = [
                self.table.cellWidget(r, c) for c in range(7)
            ]
            yield dict(
                name=name.text().strip(),
                label=label.text(),
                type=kind.currentText(),
                default=default.text(),
                options=opts.text(),
                required=req.isChecked(),
                description=desc.text(),
            )

    def preview_form(self, index):
        if self.tabs.widget(index) != self.preview:
            return
        w = QWidget()
        form = QFormLayout(w)
        form.addRow(QLabel("修改表单结构后请重新核对下列值。密钥单独填写在接口页。"))
        old = self.inputs
        self.inputs = {}
        for f in self.fields():
            name = f["name"]
            value = str(f["default"])
            original = next(
                (v for v in self.original_fields if v["name"] == name), None
            )
            if original and original["type"] == f["type"] and original["value"] != "":
                value = str(original["value"])
            if name in old and old[name].property("kind") == f["type"]:
                value = self.input_text(old[name])
            if f["type"] == "下拉":
                field = combo(f["options"].replace("，", ",").split(","), value)
            elif f["type"] == "开关":
                field = QCheckBox()
                field.setChecked(value.lower() in ("true", "1", "开"))
            else:
                field = QLineEdit(value)
                if f["type"] == "密文":
                    field.setEchoMode(QLineEdit.Password)
            field.setProperty("kind", f["type"])
            field.setToolTip(f["description"])
            form.addRow((f["label"] or name) + (" *" if f["required"] else ""), field)
            self.inputs[name] = field
        self.preview.setWidget(w)

    def input_text(self, w):
        if isinstance(w, QCheckBox):
            return str(w.isChecked())
        return w.currentText() if isinstance(w, QComboBox) else w.text()

    def values(self):
        d = profiles.initial(self.provider)
        d.update(
            name=self.name.text().strip(),
            url=self.url.text().strip(),
            model=self.model.text().strip(),
            auth=self.auth.currentText(),
            key=self.key.text().strip(),
            result=self.result.text().strip(),
            mode=self.mode.currentText(),
        )
        if self.provider == "qwen":
            import re

            if not re.fullmatch("[A-Za-z0-9-]+", self.workspace.text().strip()):
                raise ValueError("请填写业务空间 ID")
        if self.provider == "custom":
            self.preview_form(self.tabs.indexOf(self.preview))
            d["body"] = decode(self.body.toPlainText())
            d.update(self.extra_values())
            for f in self.fields():
                v = self.input_text(self.inputs[f["name"]])
                if f["type"] == "开关":
                    v = v == "True"
                if f["type"] == "数字" and v:
                    v = decode(v)
                    if type(v) not in (float, int):
                        raise ValueError("请输入数字")
                d["fields"].append(dict(f, value=v))
        profiles.check(d)
        return d

    def submit(self, action):
        if self.busy:
            return
        try:
            d = self.values()
            summary = (
                d["name"]
                + " · "
                + d["model"]
                + "\n"
                + d["url"]
                + "\n"
                + d["mode"]
                + " · "
                + (", ".join(d["body"]) if d["mode"] != "WAV" else "音频直传")
            )
            if d["fields"]:
                summary += "\n表单字段：" + ", ".join(f["name"] for f in d["fields"])
            if d["headers"] or d["query"]:
                summary += "\n附加参数：" + ", ".join([*d["headers"], *d["query"]])
            if action == "check":
                self.note.setText("格式检查通过，未联网。\n" + summary)
                return
            if action == "save":
                if not confirm(
                    self,
                    "保存配置",
                    summary + "\n仅加密保存到当前电脑，未选用时不会上传。",
                ):
                    return
                d["tested"] = d == self.verified
                self.saved = profiles.save(d, self.ref)
                self.accept()
                return
            if self.provider == "custom" and not self.include_prompt.isChecked():

                def without_prompt(value):
                    if isinstance(value, dict):
                        return {
                            k: without_prompt(v)
                            for k, v in value.items()
                            if k.lower() != "prompt" and v != "$prompt"
                        }
                    if isinstance(value, list):
                        return [without_prompt(v) for v in value if v != "$prompt"]
                    return value

                for key in ("body", "query", "headers"):
                    d[key] = without_prompt(d[key])
                profiles.check(d)
                summary += "\n本次省略 prompt 字段。"
            if not confirm(
                self,
                "测试识别",
                summary
                + "\n将发送合成语音和上述配置参数（含表单值），可能计费。请先移除不希望上传的个人信息。",
            ):
                return
            self.testing = d
            self.busy = True
            self.tabs.setEnabled(False)
            self.note.setText("测试中…")
            threading.Thread(target=self.test, args=(d,), daemon=True).start()
        except ValueError as exc:
            self.note.setText(str(exc))
        except Exception:
            self.note.setText("配置格式错误或保存失败，请检查字段和权限")

    def test(self, d):
        import numpy as np

        try:
            task = uuid.uuid4().hex
            event = online.cancellation(task)
            try:
                text = online.transcribe(
                    np.frombuffer(probe.read("zh"), dtype="<i2").astype("f") / 32768,
                    "zh",
                    task,
                    time.monotonic() + 15,
                    profile=d,
                )
            finally:
                event.Close()
            self.finished_test.emit(text[:180] or "无转写文字", bool(text))
        except Exception:
            self.finished_test.emit("测试失败，请检查地址、参数、权限和网络", False)

    def test_result(self, msg, ok):
        self.verified = self.testing if ok else None
        self.busy = False
        self.tabs.setEnabled(True)
        self.note.setText(msg)

    def reject(self):
        if not self.busy:
            super().reject()
