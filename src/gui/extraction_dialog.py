from __future__ import annotations

from pathlib import Path

from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from core.config import AppSettings
from core.models import (
    FILENAME_ORIGINAL,
    FILENAME_TITLE,
    FILENAME_TITLE_CHARACTER,
    ExtractionOptions,
)
from gui.metadata_folder_picker import MetadataFolderPicker


class ExtractionDialog(QDialog):
    def __init__(self, selected_count: int, settings: AppSettings, parent: QWidget | None = None):
        super().__init__(parent)
        self.setWindowTitle("抽出オプション")
        self.setMinimumWidth(560)

        title = QLabel(f"選択した {selected_count} 曲を抽出します")
        title.setObjectName("dialogTitle")

        formats = QGroupBox("保存形式")
        formats_layout = QVBoxLayout(formats)
        self.wav = QCheckBox("WAV（ゲーム音源をPCMへデコード）")
        self.flac = QCheckBox("FLAC（WAVから変換）")
        self.awb = QCheckBox("元AWB")
        self.mp3 = QCheckBox("Manifest収録MP3")
        self.acb = QCheckBox("元ACB")
        self.wav.setChecked(settings.default_wav)
        self.flac.setChecked(settings.default_flac)
        self.awb.setChecked(settings.default_awb)
        self.mp3.setChecked(settings.default_mp3)
        self.acb.setChecked(settings.default_acb)
        for item in (self.flac, self.wav, self.awb, self.mp3, self.acb):
            formats_layout.addWidget(item)

        extras = QGroupBox("追加オプション")
        extras_layout = QVBoxLayout(extras)
        self.live = QCheckBox("通常曲の選択に、関連するライブ音源も追加")
        self.live.setToolTip("ライブ曲を選んだ場合に通常曲が追加されることはありません")
        self.normalize_loudness = QCheckBox(
            "音量を一般的な配信音源にそろえる（-14 LUFS、WAV／FLACのみ）"
        )
        self.official_metadata = QCheckBox("確認済みの作詞・作曲・編曲情報を書き込む")
        self.synced_lyrics = QCheckBox(
            "ライブ音源にゲーム内の同期歌詞を埋め込む（確認できた版のみ）"
        )
        self.artwork = QCheckBox("アルバムアートをWAV／FLAC／MP3に埋め込む")
        self.artwork_file = QCheckBox("アルバムアートを画像ファイルでも保存")
        self.official_metadata.setChecked(settings.default_official_metadata)
        self.synced_lyrics.setChecked(settings.default_synced_lyrics)
        self.normalize_loudness.setChecked(settings.default_normalize_loudness)
        self.artwork.setChecked(settings.default_artwork)
        self.artwork_file.setChecked(settings.default_artwork_file)
        self.official_metadata.setToolTip(
            "確認できた作詞・作曲・編曲情報と出典などを付与します。"
            "曲名・アルバム名・アーティストはこの設定に関係なく指定の規則で書き込みます"
        )
        self.synced_lyrics.setToolTip(
            "フル／短縮ライブ専用タイムラインを特定できた場合だけWAV／FLACへ埋め込みます。"
            "通常音源には波形推測で付与しません"
        )
        self.normalize_loudness.setToolTip(
            "聴感上の音量を-14 LUFSへ調整し、音割れ防止のため最大ピークを-1 dBTPに抑えます。"
            "元AWB／ACB／MP3の音声には音量補正をかけません"
        )
        self.artwork.setToolTip("対応画像がない曲は画像を埋め込まず音源のみ保存します")
        self.artwork_file.setToolTip("ゲーム内画像の形式（通常はPNG）のまま音源とは別に保存します")
        extras_layout.addWidget(self.live)
        extras_layout.addWidget(self.normalize_loudness)
        extras_layout.addWidget(self.official_metadata)
        extras_layout.addWidget(self.synced_lyrics)
        extras_layout.addWidget(self.artwork)
        extras_layout.addWidget(self.artwork_file)

        self.filename_format = QComboBox()
        self.filename_format.addItem("楽曲名＿キャラクター名［ライブ・短縮版など］", FILENAME_TITLE_CHARACTER)
        self.filename_format.addItem("元のファイル名そのまま", FILENAME_ORIGINAL)
        self.filename_format.addItem("楽曲名［ライブ・短縮版など］", FILENAME_TITLE)
        format_index = self.filename_format.findData(settings.filename_format)
        self.filename_format.setCurrentIndex(format_index if format_index >= 0 else 0)
        self.folder_structure = MetadataFolderPicker(settings.folder_structure)

        self.output = QLineEdit(str(settings.resolved_output_dir))
        browse = QPushButton("参照...")
        browse.clicked.connect(self._browse)
        output_row = QHBoxLayout()
        output_row.addWidget(self.output, 1)
        output_row.addWidget(browse)

        form = QFormLayout()
        form.addRow("ファイル名", self.filename_format)
        form.addRow("フォルダ分け", self.folder_structure)
        form.addRow("出力先", output_row)

        note = QLabel(
            "曲名・アルバム名: 曲名[ライブ・短縮]（該当する区分のみ）\n"
            "アーティスト: キャラクター名／アルバムアーティスト: 学園アイドルマスター\n"
            "発売日・曲順・ディスク番号は書き込みません。\n"
            "FLACはWAV相当のPCMから可逆変換します。"
        )
        note.setToolTip(
            "WAVはゲーム内のHCA等の圧縮音源をPCMへデコードしたものです。\n"
            "FLACはそのWAV相当のPCMデータから可逆圧縮で変換します。\n"
            "音量補正はWAV／FLACだけに適用し、元AWB／ACB／MP3の音声は変更しません。\n"
            "同期歌詞は対応するゲーム内ライブ用タイムラインが確認できた場合だけ付与します。\n"
            "CD等のロスレスマスターを復元するものではありません。\n"
            "曲名が未登録の場合は内部名を使用します。同名衝突時だけ識別子を補います。"
        )
        note.setWordWrap(True)
        note.setObjectName("noteLabel")

        buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Ok).setText("抽出開始")
        buttons.button(QDialogButtonBox.Cancel).setText("キャンセル")
        buttons.accepted.connect(self._validate)
        buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(formats)
        layout.addWidget(extras)
        layout.addLayout(form)
        layout.addWidget(note)
        layout.addWidget(buttons)

    def _browse(self) -> None:
        value = QFileDialog.getExistingDirectory(
            self, "出力先を選択", self.output.text() or str(Path.home())
        )
        if value:
            self.output.setText(value)

    def _validate(self) -> None:
        if not any(
            item.isChecked() for item in (self.wav, self.flac, self.awb, self.mp3, self.acb)
        ):
            QMessageBox.warning(self, "保存形式", "保存形式を1つ以上選択してください。")
            return
        if not self.output.text().strip():
            QMessageBox.warning(self, "出力先", "出力先を指定してください。")
            return
        self.accept()

    def options(self) -> ExtractionOptions:
        return ExtractionOptions(
            output_dir=Path(self.output.text().strip()).expanduser(),
            save_wav=self.wav.isChecked(),
            save_flac=self.flac.isChecked(),
            normalize_loudness=self.normalize_loudness.isChecked(),
            save_awb=self.awb.isChecked(),
            save_mp3=self.mp3.isChecked(),
            save_acb=self.acb.isChecked(),
            embed_artwork=self.artwork.isChecked(),
            embed_official_metadata=self.official_metadata.isChecked(),
            embed_synced_lyrics=self.synced_lyrics.isChecked(),
            save_artwork=self.artwork_file.isChecked(),
            include_live=self.live.isChecked(),
            filename_format=str(self.filename_format.currentData()),
            folder_structure=self.folder_structure.fields(),
        )
