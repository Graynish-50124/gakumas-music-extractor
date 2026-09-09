from __future__ import annotations

from collections.abc import Iterable

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.models import (
    FOLDER_ALBUM,
    FOLDER_ALBUM_ARTIST,
    FOLDER_ARRANGER,
    FOLDER_ARTIST,
    FOLDER_COMPOSER,
    FOLDER_LYRICIST,
    FOLDER_RELEASE_YEAR,
    METADATA_FOLDER_FIELDS,
)


FOLDER_FIELD_LABELS = {
    FOLDER_ARTIST: "アーティスト",
    FOLDER_ALBUM: "アルバム",
    FOLDER_ALBUM_ARTIST: "アルバムアーティスト",
    FOLDER_COMPOSER: "作曲者",
    FOLDER_LYRICIST: "作詞者",
    FOLDER_ARRANGER: "編曲者",
    FOLDER_RELEASE_YEAR: "発売年",
}


def _valid_fields(values: Iterable[str]) -> list[str]:
    allowed = set(METADATA_FOLDER_FIELDS)
    return list(dict.fromkeys(str(value) for value in values if str(value) in allowed))


class MetadataFolderDialog(QDialog):
    """Choose metadata folders and their outer-to-inner order."""

    def __init__(self, selected: Iterable[str], parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("メタデータ別フォルダ")
        self.setMinimumWidth(470)

        selected_fields = _valid_fields(selected)
        ordered_fields = selected_fields + [
            field for field in METADATA_FOLDER_FIELDS if field not in selected_fields
        ]

        description = QLabel(
            "使う項目をチェックしてください。上から順にフォルダ階層を作ります。\n"
            "出力タグの値で分類します。値のない項目は省略します。\n"
            "発売日は書き込まないため、発売年の階層は生成されません。"
        )
        description.setWordWrap(True)

        self.list = QListWidget()
        self.list.setMinimumHeight(230)
        self.list.viewport().installEventFilter(self)
        for field in ordered_fields:
            item = QListWidgetItem(FOLDER_FIELD_LABELS[field])
            item.setData(Qt.UserRole, field)
            item.setFlags(Qt.ItemIsEnabled | Qt.ItemIsSelectable | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if field in selected_fields else Qt.Unchecked)
            self.list.addItem(item)

        up = QPushButton("↑ 上へ")
        down = QPushButton("↓ 下へ")
        up.clicked.connect(lambda: self._move_current(-1))
        down.clicked.connect(lambda: self._move_current(1))
        order_buttons = QVBoxLayout()
        order_buttons.addWidget(up)
        order_buttons.addWidget(down)
        order_buttons.addStretch(1)

        choices = QHBoxLayout()
        choices.addWidget(self.list, 1)
        choices.addLayout(order_buttons)

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("適用")
        buttons.button(QDialogButtonBox.Cancel).setText("キャンセル")
        buttons.accepted.connect(self.accept)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(description)
        layout.addLayout(choices)
        layout.addWidget(buttons)

    def eventFilter(self, watched, event) -> bool:
        if watched is self.list.viewport() and event.type() == QEvent.MouseButtonRelease:
            if event.button() == Qt.LeftButton:
                item = self.list.itemAt(event.position().toPoint())
                if item is not None:
                    self.list.setCurrentItem(item)
                    item.setCheckState(
                        Qt.Unchecked if item.checkState() == Qt.Checked else Qt.Checked
                    )
                    return True
        return super().eventFilter(watched, event)

    def _move_current(self, offset: int) -> None:
        row = self.list.currentRow()
        destination = row + offset
        if row < 0 or destination < 0 or destination >= self.list.count():
            return
        item = self.list.takeItem(row)
        self.list.insertItem(destination, item)
        self.list.setCurrentRow(destination)

    def selected_fields(self) -> list[str]:
        return [
            str(item.data(Qt.UserRole))
            for row in range(self.list.count())
            if (item := self.list.item(row)) is not None and item.checkState() == Qt.Checked
        ]


class MetadataFolderPicker(QWidget):
    def __init__(self, selected: Iterable[str], parent: QWidget | None = None):
        super().__init__(parent)
        self._fields = _valid_fields(selected)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.button = QPushButton("選択・並べ替え...")
        self.button.clicked.connect(self._open_dialog)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.summary, 1)
        layout.addWidget(self.button)
        self._update_summary()

    def fields(self) -> list[str]:
        return list(self._fields)

    def set_fields(self, values: Iterable[str]) -> None:
        self._fields = _valid_fields(values)
        self._update_summary()

    def _open_dialog(self) -> None:
        dialog = MetadataFolderDialog(self._fields, self)
        if dialog.exec() == QDialog.Accepted:
            self.set_fields(dialog.selected_fields())

    def _update_summary(self) -> None:
        if self._fields:
            text = " → ".join(FOLDER_FIELD_LABELS[field] for field in self._fields)
            tooltip = "出力先\\" + "\\".join(
                FOLDER_FIELD_LABELS[field] for field in self._fields
            )
        else:
            text = "使用しない（出力先直下）"
            tooltip = "フォルダを自動生成せず、出力先直下へ保存します"
        self.summary.setText(text)
        self.setToolTip(tooltip)
