"""Edit literal settings in a separate copy of a CapsWriter-Offline configuration."""

import ast
from pathlib import Path
from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFileDialog,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QHBoxLayout,
)
from core.settings import BASE


def entries(source):
    lines = source.splitlines(keepends=True)
    offsets = [0]
    for line in lines:
        offsets.append(offsets[-1] + len(line.encode()))
    for group in ast.parse(source).body:
        if not isinstance(group, ast.ClassDef):
            continue
        for node in group.body:
            if not isinstance(node, ast.Assign) or not isinstance(
                node.targets[0], ast.Name
            ):
                continue
            value = node.value
            start = offsets[value.lineno - 1] + value.col_offset
            end = offsets[value.end_lineno - 1] + value.end_col_offset
            original = source.encode()[start:end].decode()
            try:
                literal = ast.literal_eval(value)
                kind = type(literal).__name__
                shown = literal if kind == "str" else repr(literal)
            except (ValueError, TypeError):
                shown = original
                kind = (
                    "path"
                    if group.name == "ModelPaths" or original.startswith("Path(")
                    else "reference"
                )
            comment = (
                lines[node.end_lineno - 1]
                .encode()[value.end_col_offset :]
                .decode()
                .strip()
                .lstrip("#")
                .strip()
            )
            yield group.name, node.targets[0].id, comment, kind, shown, start, end


def render(source, changes):
    data = source.encode()
    for item, text in reversed(changes):
        group, key, _, kind, shown, start, end = item
        if text == shown:
            continue
        if kind in ("str", "reference"):
            new = repr(text)
        elif kind == "path":
            new = f"Path({text!r})"
        else:
            try:
                value = ast.literal_eval(text)
                if type(value).__name__ != kind and not (
                    kind == "NoneType" and isinstance(value, int)
                ):
                    raise ValueError
                new = repr(value)
            except (ValueError, SyntaxError) as e:
                raise ValueError(f"{group}.{key} 需要 {kind} 类型") from e
        data = data[:start] + new.encode() + data[end:]
    ast.parse(data.decode())
    return data


class LegacyEditor(QDialog):
    def __init__(self, parent):
        super().__init__(parent)
        self.setWindowTitle("原版配置编辑器")
        self.resize(840, 570)
        col = QVBoxLayout(self)
        col.addWidget(
            QLabel(
                "编辑原版 Python 配置副本。这里的选项仅供原版使用，不会更改 Pro 的运行设置。"
            )
        )
        row = QHBoxLayout()
        select = QPushButton("打开配置文件…")
        select.clicked.connect(self.choose)
        row.addWidget(select)
        self.search = QLineEdit()
        self.search.setPlaceholderText("按参数名、分组或说明筛选")
        self.search.textChanged.connect(self.filter)
        row.addWidget(self.search)
        col.addLayout(row)
        self.table = QTableWidget(0, 3)
        self.table.setHorizontalHeaderLabels(["分组 / 参数", "值", "原版说明"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.verticalHeader().hide()
        col.addWidget(self.table)
        self.message = QLabel()
        col.addWidget(self.message)
        save = QPushButton("另存为配置副本…")
        save.clicked.connect(self.export)
        col.addWidget(save)
        self.items = []
        self.load(BASE / "config_client.py")

    def choose(self):
        path = QFileDialog.getOpenFileName(
            self, "打开原版配置", str(BASE), "配置文件 (*.py)"
        )[0]
        if path:
            self.load(Path(path))

    def load(self, path):
        try:
            source = path.read_bytes().decode("utf-8-sig")
            items = list(entries(source))
            if not items:
                raise ValueError
        except (OSError, ValueError, SyntaxError):
            self.message.setText("请选择有效的 config_client.py 或 config_server.py")
            return
        self.path, self.source, self.items = path, source, items
        self.table.setRowCount(0)
        self.table.setRowCount(len(items))
        for row, (group, key, desc, kind, shown, *_) in enumerate(items):
            for column, text in [(0, group + "." + key), (2, desc or kind)]:
                cell = QTableWidgetItem(text)
                cell.setFlags(cell.flags() & ~Qt.ItemIsEditable)
                cell.setToolTip(text)
                self.table.setItem(row, column, cell)
            if kind == "bool":
                w = QComboBox()
                w.addItems(["True", "False"])
                w.setCurrentText(shown)
                self.table.setCellWidget(row, 1, w)
            else:
                cell = QTableWidgetItem(shown)
                cell.setToolTip(shown)
                self.table.setItem(row, 1, cell)
            self.table.setRowHeight(row, 40)
        self.filter(self.search.text())
        self.message.setText(
            f"{path.name} · {len(items)} 项。字符串无需加引号，列表保留 Python 格式。"
        )

    def filter(self, text):
        for row, item in enumerate(self.items):
            self.table.setRowHidden(
                row, text.casefold() not in " ".join(item[:3]).casefold()
            )

    def export(self):
        if not self.items:
            return
        edits = []
        for row, item in enumerate(self.items):
            w = self.table.cellWidget(row, 1)
            edits.append(
                (item, w.currentText() if w else self.table.item(row, 1).text())
            )
        try:
            data = render(self.source, edits)
            path = QFileDialog.getSaveFileName(
                self, "保存配置副本", self.path.name, "配置文件 (*.py)"
            )[0]
            if not path:
                return
            dest = Path(path).resolve()
            if dest == self.path.resolve() or dest.is_relative_to(BASE.resolve()):
                raise ValueError("请选择原版目录以外的新文件")
            dest.write_bytes(data)
            self.message.setText("已保存副本 · " + str(dest))
        except ValueError as e:
            self.message.setText(str(e))
        except OSError:
            self.message.setText("无法保存，请检查写入权限")
