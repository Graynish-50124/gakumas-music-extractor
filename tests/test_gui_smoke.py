from __future__ import annotations

import os
import time
from pathlib import Path
from types import SimpleNamespace

import pytest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QCheckBox, QDialog

from core.config import AppSettings, ConfigStore
from core.models import (
    DEFAULT_FILTER_TYPES,
    FILENAME_TITLE_CHARACTER,
    FOLDER_ALBUM,
    FOLDER_ARTIST,
    KIND_BGM,
    KIND_GENERAL,
    KIND_LIVE,
    SINGING_VOCAL,
    SongGroup,
)
from gui.extraction_dialog import ExtractionDialog
from gui.main_window import MainWindow
from gui.settings_dialog import SettingsDialog


def test_main_window_constructs(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(tmp_path / "config")
    window = MainWindow(AppSettings(auto_scan=False), store, auto_start=False)
    assert window.windowTitle() == "Gakumas Music Extractor"
    assert window.table.columnCount() == len(window.COLUMNS)
    assert window.short_filter.count() == 3
    assert window.short_filter.itemText(2) == "短縮版のみ"
    assert window.short_filter.currentData() is False
    assert window.character_filter.minimumWidth() >= 220
    assert window.type_filter.checked_data() == list(DEFAULT_FILTER_TYPES)
    assert all(window.type_filter.itemText(row) != "すべて" for row in range(window.type_filter.count()))
    assert window.table.columnWidth(3) >= 175
    assert window.result_count_label.text() == "表示: 0 / 0件"
    window.apply_theme("system")
    assert "#badgeLabel { color:" in app.styleSheet()
    window.close()
    app.processEvents()


def test_extraction_dialog_uses_new_filename_default() -> None:
    app = QApplication.instance() or QApplication([])
    dialog = ExtractionDialog(1, AppSettings())
    assert dialog.filename_format.currentData() == FILENAME_TITLE_CHARACTER
    assert dialog.filename_format.count() == 3
    assert dialog.flac.text() == "FLAC（WAVから変換）"
    assert dialog.flac.isChecked()
    assert not dialog.wav.isChecked()
    assert not dialog.awb.isChecked()
    assert dialog.flac.parentWidget().layout().indexOf(dialog.flac) == 0
    assert dialog.artwork.isChecked()
    assert not dialog.artwork_file.isChecked()
    assert dialog.official_metadata.isChecked()
    assert dialog.synced_lyrics.isChecked()
    assert dialog.normalize_loudness.isChecked()
    assert dialog.options().normalize_loudness
    assert dialog.options().embed_official_metadata
    assert dialog.options().embed_synced_lyrics
    assert dialog.options().folder_structure == []
    assert all("曲名マッピングが" not in item.text() for item in dialog.findChildren(QCheckBox))
    dialog.close()
    app.processEvents()


def test_settings_dialog_persists_extraction_defaults(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(tmp_path / "config")
    dialog = SettingsDialog(
        AppSettings(
            default_flac=True,
            folder_structure=[FOLDER_ARTIST, FOLDER_ALBUM],
        ),
        store,
    )
    assert dialog.flac.text() == "FLAC（WAVから変換）"
    assert dialog.flac.isChecked()
    defaults_layout = dialog.flac.parentWidget().layout()
    assert defaults_layout.indexOf(dialog.flac) < defaults_layout.indexOf(dialog.wav)
    assert dialog.result_settings().default_flac
    assert not dialog.result_settings().default_artwork_file
    assert dialog.result_settings().default_official_metadata
    assert dialog.result_settings().default_synced_lyrics
    assert dialog.result_settings().default_normalize_loudness
    assert dialog.result_settings().folder_structure == [FOLDER_ARTIST, FOLDER_ALBUM]
    dialog.close()
    app.processEvents()


def test_type_filter_is_multi_select_and_persisted(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(tmp_path / "config")
    window = MainWindow(AppSettings(auto_scan=False), store, auto_start=False)
    window.type_filter.set_checked_data([KIND_LIVE, KIND_BGM])
    window._type_filter_changed()
    assert window.type_filter.checked_data() == [KIND_LIVE, KIND_BGM]
    assert store.load_settings().filter_types == [KIND_LIVE, KIND_BGM]
    window.close()
    app.processEvents()


def test_selection_cell_hit_area_range_and_visible_batch(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(tmp_path / "config")
    window = MainWindow(AppSettings(auto_scan=False), store, auto_start=False)
    groups = [
        SongGroup(
            key=f"song-{index}",
            internal_id=f"all-{index:03d}",
            character_id="all",
            data_type=KIND_GENERAL,
            singing=SINGING_VOCAL,
            version="game",
            base_name=f"song-{index}",
            title=f"Song {index}",
        )
        for index in range(3)
    ]
    window.scan_result = SimpleNamespace(groups=groups)
    window.refresh_table()
    window.show()
    app.processEvents()

    first = window.table.item(0, 0)
    first_rect = window.table.visualItemRect(first)
    first_far_edge = first_rect.center()
    first_far_edge.setX(first_rect.right() - 3)
    QTest.mouseClick(window.table.viewport(), Qt.LeftButton, Qt.NoModifier, first_far_edge)
    assert groups[0].key in window.checked_keys

    third = window.table.item(2, 0)
    third_rect = window.table.visualItemRect(third)
    third_far_edge = third_rect.center()
    third_far_edge.setX(third_rect.right() - 3)
    QTest.mouseClick(window.table.viewport(), Qt.LeftButton, Qt.ShiftModifier, third_far_edge)
    assert window.checked_keys == {group.key for group in groups}

    window.clear_visible_button.click()
    assert not window.checked_keys

    window.select_all_button.click()
    assert window.checked_keys == {group.key for group in groups}

    drag_start = window.table.visualItemRect(window.table.item(0, 2)).center()
    drag_end = window.table.visualItemRect(window.table.item(2, 2)).center()
    drag_shrunk_end = window.table.visualItemRect(window.table.item(1, 2)).center()
    QTest.mousePress(window.table.viewport(), Qt.LeftButton, Qt.NoModifier, drag_start)
    QTest.mouseMove(window.table.viewport(), drag_end)
    QTest.mouseMove(window.table.viewport(), drag_shrunk_end)
    QTest.mouseRelease(window.table.viewport(), Qt.LeftButton, Qt.NoModifier, drag_shrunk_end)
    app.processEvents()
    assert window.checked_keys == {groups[0].key, groups[1].key}
    assert window.table.item(2, 0).checkState() == Qt.Unchecked
    assert {index.row() for index in window.table.selectionModel().selectedRows()} == {0, 1}

    window.clear_visible_button.click()
    assert not window.checked_keys
    window.select_all_button.click()
    assert window.checked_keys == {group.key for group in groups}
    window.close()
    app.processEvents()


def test_sorting_preserves_checked_keys(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    window = MainWindow(AppSettings(auto_scan=False), ConfigStore(tmp_path / "config"), auto_start=False)
    groups = [
        SongGroup("z", "all-001", "", KIND_GENERAL, SINGING_VOCAL, "game", "z", title="Z"),
        SongGroup("a", "all-002", "", KIND_GENERAL, SINGING_VOCAL, "game", "a", title="A"),
    ]
    window.scan_result = SimpleNamespace(groups=groups)
    window.checked_keys.add("z")
    window.refresh_table()
    assert window.table.item(0, 0).data(Qt.UserRole) == "a"
    window.sort_order.setCurrentIndex(window.sort_order.findData("filename"))
    assert window.checked_keys == {"z"}
    assert window.table.item(1, 0).checkState() == Qt.Checked
    window.close()
    app.processEvents()


@pytest.mark.parametrize("filter_kind", ["type", "search", "character", "short"])
def test_hidden_checked_songs_cannot_leak_into_extraction(tmp_path, monkeypatch, filter_kind) -> None:
    app = QApplication.instance() or QApplication([])
    window = MainWindow(
        AppSettings(auto_scan=False, filter_types=[KIND_GENERAL, KIND_LIVE]),
        ConfigStore(tmp_path / "config"), auto_start=False,
    )
    normal = SongGroup("normal", "all-010", "hrnm", KIND_GENERAL, SINGING_VOCAL,
                       "game", "normal", title="通常曲")
    live = SongGroup("live", "all-010", "amao", KIND_LIVE, SINGING_VOCAL,
                     "normal-001" if filter_kind == "short" else "true-001",
                     "live", title="ライブ曲")
    window.scan_result = SimpleNamespace(groups=[normal, live])
    window._rebuild_character_filter()
    window.short_filter.setCurrentIndex(0)
    window.refresh_table()
    window._set_visible_checks(True)
    assert window.checked_keys == {"normal", "live"}
    if filter_kind == "type":
        window.type_filter.set_checked_data([KIND_LIVE])
        window._type_filter_changed()
    elif filter_kind == "search":
        window.search.setText("ライブ曲")
    elif filter_kind == "character":
        window.character_filter.setCurrentIndex(window.character_filter.findData("amao"))
    else:
        window.short_filter.setCurrentIndex(2)
    app.processEvents()
    assert window.checked_keys == {"live"}
    assert window._selected_visible_groups() == [live]
    assert window.selection_label.text() == "選択: 1曲"
    # Defense in depth: even a stale hidden key cannot enter the dialog/worker.
    window.checked_keys.add("normal")
    assert window._selected_visible_groups() == [live]
    captured = {}

    class AcceptedDialog(ExtractionDialog):
        def __init__(self, count, *args):
            super().__init__(count, *args)
            captured["count"] = count

        def exec(self):
            captured["related_enabled"] = self.live.isEnabled()
            return QDialog.Accepted

    monkeypatch.setattr("gui.main_window.ExtractionDialog", AcceptedDialog)
    monkeypatch.setattr(window, "_start_extraction",
                        lambda selected, options: captured.update(selected=selected, options=options))
    window.open_extraction()
    assert captured["count"] == 1
    assert captured["selected"] == [live]
    assert not captured["related_enabled"]
    assert captured["options"].save_flac and not captured["options"].save_wav
    window.close()
    app.processEvents()


@pytest.mark.skipif(not (Path.home() / "gakumas" / "octo").exists(), reason="学マスPC版ローカルデータなし")
def test_main_window_async_scan_and_filter(tmp_path) -> None:
    app = QApplication.instance() or QApplication([])
    store = ConfigStore(tmp_path / "config")
    window = MainWindow(
        AppSettings(
            auto_scan=False,
            online_fallback=False,
            online_catalog_updates=False,
        ),
        store,
        auto_start=False,
    )
    window.start_scan()
    deadline = time.monotonic() + 20
    while window._scan_thread is not None and time.monotonic() < deadline:
        app.processEvents()
        time.sleep(0.01)
    assert window.scan_result is not None
    assert window.table.rowCount() > 0
    hrnm_index = window.character_filter.findData("hrnm")
    window.character_filter.setCurrentIndex(hrnm_index)
    window.search.setText("018")
    app.processEvents()
    assert window.table.rowCount() >= 1
    window.type_filter.set_checked_data([*DEFAULT_FILTER_TYPES, KIND_LIVE])
    window._type_filter_changed()
    assert window.table.rowCount() >= 2
    assert window.result_count_label.text().startswith("表示: ")
    window._reset_filters()
    assert window.character_filter.currentIndex() == 0
    assert window.type_filter.checked_data() == list(DEFAULT_FILTER_TYPES)
    assert window.singing_filter.currentIndex() == 0
    assert window.short_filter.currentIndex() == 1
    assert window.search.text() == ""
    window.close()
    app.processEvents()
