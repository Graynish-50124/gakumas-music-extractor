from __future__ import annotations

import hashlib
import io
import os
import re
import threading
import zipfile
from pathlib import Path

import requests

from .audio import (
    convert_wav_to_flac,
    decode_game_audio_to_wav,
    detect_image_mime,
    normalize_wav_loudness,
    write_mp3_tags,
    write_wav_info_tags,
)
from .lyrics import LyricsExtractionError, SyncedLyrics, extract_synced_lyrics
from .song_metadata import export_artist, export_metadata, export_title
from .models import (
    FILENAME_ORIGINAL,
    FILENAME_TITLE,
    FILENAME_TITLE_CHARACTER,
    FOLDER_ALBUM,
    FOLDER_ALBUM_ARTIST,
    FOLDER_ARRANGER,
    FOLDER_ARTIST,
    FOLDER_COMPOSER,
    FOLDER_LYRICIST,
    FOLDER_RELEASE_YEAR,
    METADATA_FOLDER_FIELDS,
    VALID_FILENAME_FORMATS,
    KIND_LIVE,
    SINGING_INST,
    AssetRef,
    ExtractionOptions,
    LogCallback,
    ProgressCallback,
    SongGroup,
)


class ExtractionError(RuntimeError):
    pass


class ExtractionCancelled(ExtractionError):
    pass


class OctoCacheResolver:
    def __init__(self, octo_root: Path | None):
        self.octo_root = octo_root

    def find(self, asset: AssetRef) -> Path | None:
        if not self.octo_root or not self.octo_root.is_dir():
            return None
        prefix = "A" if asset.object_type == "assetbundle" else "R"
        encoded_id = f"{prefix}{asset.object_id}".encode("ascii").hex()
        shard = str(asset.object_id % 10)
        for version_root in sorted(self.octo_root.glob("v*"), reverse=True):
            folder = version_root / "400" / shard / encoded_id
            if not folder.is_dir():
                continue
            for candidate in folder.glob(f"{asset.md5}*"):
                if candidate.is_file() and candidate.name != ".meta" and candidate.stat().st_size == asset.size:
                    return candidate
        return None


def _safe_filename(value: str) -> str:
    value = value.translate(
        str.maketrans(
            {
                "<": "＜",
                ">": "＞",
                ':': "：",
                '"': "”",
                "/": "／",
                "\\": "＼",
                "|": "｜",
                "?": "？",
                "*": "＊",
            }
        )
    )
    value = re.sub(r'[\x00-\x1f]', "_", value).strip().rstrip(". ")
    if not value:
        value = "unnamed"
    if value.casefold() in {
        "con", "prn", "aux", "nul", "com1", "com2", "com3", "com4", "com5",
        "com6", "com7", "com8", "com9", "lpt1", "lpt2", "lpt3", "lpt4",
        "lpt5", "lpt6", "lpt7", "lpt8", "lpt9",
    }:
        value = f"_{value}"
    return value[:180]


class ExtractionEngine:
    def __init__(
        self,
        octo_root: Path | None,
        characters: dict[str, str] | None = None,
        progress: ProgressCallback | None = None,
        log: LogCallback | None = None,
        cancel_event: threading.Event | None = None,
    ):
        self.octo_root = octo_root
        self.cache = OctoCacheResolver(octo_root)
        self.characters = characters or {}
        self.progress = progress or (lambda percent, message: None)
        self.log = log or (lambda message: None)
        self.cancel_event = cancel_event or threading.Event()
        self.session = requests.Session()
        self._claimed_filenames: dict[tuple[str, str], str] = {}

    def extract(
        self,
        selected: list[SongGroup],
        catalog: list[SongGroup],
        options: ExtractionOptions,
    ) -> list[Path]:
        groups = self._expand_live(selected, catalog) if options.include_live else list(selected)
        groups = list({group.key: group for group in groups}.values())
        self._claimed_filenames.clear()
        self._validate_output(options.output_dir)
        options.output_dir.mkdir(parents=True, exist_ok=True)

        written: list[Path] = []
        artwork_cache: dict[tuple[int, str], bytes] = {}
        lyrics_cache: dict[tuple[int, str], SyncedLyrics] = {}
        total = max(len(groups), 1)
        for index, group in enumerate(groups):
            self._check_cancel()
            display = self._display_name(group)
            self.progress(int(index / total * 100), f"{display} を処理中...")
            self.log(f"{display} の抽出を開始")
            raw_cache: dict[str, bytes] = {}
            artwork: bytes | None = None

            if options.embed_artwork or options.save_artwork:
                if group.artwork:
                    artwork_key = (group.artwork.object_id, group.artwork.md5)
                    artwork = artwork_cache.get(artwork_key)
                    if artwork is None:
                        artwork = self._obtain(group.artwork, index, total)
                        detect_image_mime(artwork)
                        artwork_cache[artwork_key] = artwork
                    if options.save_artwork:
                        written.extend(self._save_artwork(group, artwork, options))
                else:
                    self.log(f"{display}: 対応するアルバムアートがありません")

            embedded_artwork = artwork if options.embed_artwork else None
            synced_lyrics: SyncedLyrics | None = None
            if (
                options.embed_synced_lyrics
                and (options.save_wav or options.save_flac)
                and group.data_type == KIND_LIVE
            ):
                if group.lyrics_timeline is None:
                    self.log(f"{display}: 対応を確認できた同期歌詞タイムラインがありません")
                else:
                    lyrics_key = (group.lyrics_timeline.object_id, group.lyrics_timeline.md5)
                    synced_lyrics = lyrics_cache.get(lyrics_key)
                    if synced_lyrics is None:
                        try:
                            lyrics_raw = self._obtain(group.lyrics_timeline, index, total)
                            synced_lyrics = extract_synced_lyrics(
                                group.lyrics_timeline, lyrics_raw
                            )
                            lyrics_cache[lyrics_key] = synced_lyrics
                        except LyricsExtractionError as exc:
                            self.log(
                                f"{display}: 同期歌詞を安全に確認できなかったため埋め込みを省略: {exc}"
                            )
                    if synced_lyrics is not None:
                        self.log(
                            f"{display}: ゲーム内タイムラインから同期歌詞"
                            f"{len(synced_lyrics.lines)}行を確認"
                        )

            if options.save_awb and "AWB" in group.assets:
                written.extend(
                    self._save_raw(group, "AWB", options, raw_cache, index, total, embedded_artwork)
                )
            if options.save_mp3 and "MP3" in group.assets:
                written.extend(
                    self._save_raw(group, "MP3", options, raw_cache, index, total, embedded_artwork)
                )
            if options.save_acb and "ACB" in group.assets:
                written.extend(
                    self._save_raw(group, "ACB", options, raw_cache, index, total, embedded_artwork)
                )
            if options.save_wav or options.save_flac:
                source_key = next(
                    (key for key in ("AWB", "LIVE", "ACB") if key in group.assets),
                    None,
                )
                if source_key:
                    asset = group.assets[source_key]
                    raw = raw_cache.get(source_key)
                    if raw is None:
                        raw = self._obtain(asset, index, total)
                        raw_cache[source_key] = raw
                    self.progress(
                        int((index + 0.75) / total * 100),
                        f"{display}: 音源をWAVへデコード中...",
                    )
                    converted = decode_game_audio_to_wav(asset, raw)
                    if options.normalize_loudness:
                        self.progress(
                            int((index + 0.85) / total * 100),
                            f"{display}: 音量を測定・調整中...",
                        )
                    written.extend(
                        self._save_converted(
                            group,
                            asset,
                            converted.data,
                            converted.mimetype,
                            options,
                            embedded_artwork,
                            synced_lyrics,
                        )
                    )
                    formats = "WAV／FLAC" if options.save_wav and options.save_flac else (
                        "WAV" if options.save_wav else "FLAC"
                    )
                    self.log(f"{display} {formats}変換成功")
                elif group.data_type == KIND_LIVE:
                    self.log(f"{display}: WAV／FLAC変換可能なライブ音源がありません")

            self.progress(int((index + 1) / total * 100), f"{display} 完了")

        self.progress(100, f"抽出完了: {len(written)}ファイル")
        return written

    def _expand_live(self, selected: list[SongGroup], catalog: list[SongGroup]) -> list[SongGroup]:
        by_key = {group.key: group for group in catalog}
        result = list(selected)
        for group in selected:
            if group.data_type == KIND_LIVE:
                continue
            result.extend(
                by_key[key] for key in group.related_live_keys
                if key in by_key and by_key[key].data_type == KIND_LIVE
            )
        return result

    def _validate_output(self, output_dir: Path) -> None:
        output = output_dir.expanduser().resolve()
        if self.octo_root:
            game_root = self.octo_root.expanduser().resolve()
            if output == game_root or output.is_relative_to(game_root):
                raise ExtractionError("ゲームデータフォルダ内は出力先に指定できません")

    def _save_raw(
        self,
        group: SongGroup,
        format_key: str,
        options: ExtractionOptions,
        raw_cache: dict[str, bytes],
        index: int,
        total: int,
        artwork: bytes | None,
    ) -> list[Path]:
        asset = group.assets[format_key]
        raw = raw_cache.get(format_key)
        if raw is None:
            raw = self._obtain(asset, index, total)
            raw_cache[format_key] = raw
        target_dir = self._output_directory(group, options)
        filename = self._output_filename(
            group,
            asset,
            asset.extension,
            options.filename_format,
            target_dir,
        )
        target = target_dir / filename
        output = raw
        artist = self._character_name(group)
        metadata = export_metadata(
            group,
            options.embed_official_metadata,
            artist=artist,
        )
        if format_key == "MP3":
            output = write_mp3_tags(
                raw,
                title=export_title(group),
                artist=artist,
                artwork=artwork,
                metadata=metadata,
            )
        if self._write_new(target, output):
            self.log(f"{asset.name} を保存")
            return [target]
        self.log(f"既存ファイルをスキップ: {target.name}")
        return []

    def _save_converted(
        self,
        group: SongGroup,
        source: AssetRef,
        data: bytes,
        mimetype: str,
        options: ExtractionOptions,
        artwork: bytes | None,
        lyrics: SyncedLyrics | None = None,
    ) -> list[Path]:
        artist = self._character_name(group)
        metadata = export_metadata(
            group,
            options.embed_official_metadata,
            artist=artist,
        )
        title = export_title(group)
        samples: list[tuple[int | None, bytes]] = []
        if mimetype != "application/zip":
            samples.append((None, data))
        else:
            with zipfile.ZipFile(io.BytesIO(data)) as archive:
                samples.extend(
                    (counter, archive.read(member))
                    for counter, member in enumerate(archive.infolist(), start=1)
                    if not member.is_dir()
                )

        def target_for(extension: str, counter: int | None) -> Path:
            target_dir = self._output_directory(group, options)
            filename = self._output_filename(
                group,
                source,
                extension,
                options.filename_format,
                target_dir,
            )
            target = target_dir / filename
            if counter is None:
                return target
            return target.with_name(f"{target.stem}_{counter:02d}{target.suffix}")

        written: list[Path] = []
        for counter, wav_data in samples:
            if options.normalize_loudness:
                normalized = normalize_wav_loudness(wav_data)
                wav_data = normalized.data
                sample_suffix = f" #{counter}" if counter is not None else ""
                if normalized.applied:
                    self.log(
                        f"{title}{sample_suffix}: 音量を "
                        f"{normalized.before.integrated_lufs:.2f} → "
                        f"{normalized.output_lufs:.2f} LUFSへ調整 "
                        f"（最大 {normalized.output_true_peak_dbtp:.2f} dBTP）"
                    )
                else:
                    self.log(f"{title}{sample_suffix}: 無音または調整不要のため音量を維持")
            if options.save_wav:
                target = target_for("wav", counter)
                tagged = write_wav_info_tags(
                    wav_data,
                    title=title,
                    artist=artist,
                    artwork=artwork,
                    metadata=metadata,
                    lyrics=lyrics,
                )
                if self._write_new(target, tagged):
                    written.append(target)
                    self.log(f"WAVを保存: {target.name}")
                else:
                    self.log(f"既存WAVをスキップ: {target.name}")
            if options.save_flac:
                target = target_for("flac", counter)
                if target.exists():
                    self.log(f"既存FLACをスキップ: {target.name}")
                    continue
                flac = convert_wav_to_flac(
                    wav_data,
                    title=title,
                    artist=artist,
                    artwork=artwork,
                    metadata=metadata,
                    lyrics=lyrics,
                )
                if self._write_new(target, flac):
                    written.append(target)
                    self.log(f"FLACを保存: {target.name}")
        return written

    def _save_artwork(
        self,
        group: SongGroup,
        artwork: bytes,
        options: ExtractionOptions,
    ) -> list[Path]:
        asset = group.artwork
        if asset is None:
            return []
        mime = detect_image_mime(artwork)
        extension = {"image/png": "png", "image/jpeg": "jpg", "image/webp": "webp"}[mime]
        target_dir = self._output_directory(group, options)
        filename = self._output_filename(
            group,
            asset,
            extension,
            options.filename_format,
            target_dir,
        )
        target = target_dir / filename
        if self._write_new(target, artwork):
            self.log(f"アルバムアートを保存: {target.name}")
            return [target]
        self.log(f"既存アルバムアートをスキップ: {target.name}")
        return []

    def _obtain(self, asset: AssetRef, index: int, total: int) -> bytes:
        self._check_cancel()
        cached = self.cache.find(asset)
        if cached:
            self.progress(int((index + 0.25) / total * 100), f"{asset.name}: ローカルキャッシュを確認中...")
            data = cached.read_bytes()
            self._verify(asset, data)
            self.log(f"ローカルOctoキャッシュを使用: {asset.name}")
            return data

        self.log(f"キャッシュ未検出、ゲームサーバーから取得: {asset.name}")
        try:
            with self.session.get(asset.url, stream=True, timeout=(10, 60)) as response:
                response.raise_for_status()
                chunks: list[bytes] = []
                downloaded = 0
                for chunk in response.iter_content(256 * 1024):
                    self._check_cancel()
                    if not chunk:
                        continue
                    chunks.append(chunk)
                    downloaded += len(chunk)
                    fraction = min(downloaded / max(asset.size, 1), 1.0)
                    percent = int((index + 0.1 + fraction * 0.45) / total * 100)
                    self.progress(percent, f"{asset.name}: 取得中 {fraction:.0%}")
                data = b"".join(chunks)
        except requests.RequestException as exc:
            raise ExtractionError(f"{asset.name} の取得に失敗しました: {exc}") from exc
        self._verify(asset, data)
        return data

    @staticmethod
    def _verify(asset: AssetRef, data: bytes) -> None:
        if len(data) != asset.size:
            raise ExtractionError(
                f"{asset.name} のサイズが一致しません（期待 {asset.size:,} / 実際 {len(data):,}）"
            )
        if asset.md5 and hashlib.md5(data).hexdigest().casefold() != asset.md5:
            raise ExtractionError(f"{asset.name} のMD5確認に失敗しました")

    @staticmethod
    def _write_new(path: Path, data: bytes) -> bool:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            return False
        path.write_bytes(data)
        return True

    def _display_name(self, group: SongGroup) -> str:
        return f"{self._character_name(group)} / {group.title or group.internal_id}"

    def _character_name(self, group: SongGroup) -> str:
        return export_artist(group, self.characters)

    def _output_directory(self, group: SongGroup, options: ExtractionOptions) -> Path:
        metadata = export_metadata(
            group,
            options.embed_official_metadata,
            artist=self._character_name(group),
        )
        values = {
            FOLDER_ARTIST: self._character_name(group),
            FOLDER_ALBUM: metadata.album,
            FOLDER_ALBUM_ARTIST: metadata.album_artist,
            FOLDER_COMPOSER: metadata.composer,
            FOLDER_LYRICIST: metadata.lyricist,
            FOLDER_ARRANGER: metadata.arranger,
            FOLDER_RELEASE_YEAR: self._release_year(metadata.release_date),
        }
        directory = options.output_dir
        allowed = set(METADATA_FOLDER_FIELDS)
        for field in dict.fromkeys(options.folder_structure):
            if field not in allowed:
                continue
            value = values.get(field, "").strip()
            if value:
                directory /= _safe_filename(value)[:80]
        return directory

    @staticmethod
    def _release_year(release_date: str) -> str:
        match = re.search(r"(?<!\d)(\d{4})(?!\d)", release_date)
        return match.group(1) if match else ""

    def _output_filename(
        self,
        group: SongGroup,
        asset: AssetRef,
        extension: str,
        filename_format: str,
        directory: Path | None = None,
    ) -> str:
        if filename_format not in VALID_FILENAME_FORMATS:
            filename_format = FILENAME_TITLE_CHARACTER
        if filename_format == FILENAME_ORIGINAL:
            stem = Path(asset.name).stem
        else:
            title, variant = self._filename_title_and_variant(group)
            if filename_format == FILENAME_TITLE_CHARACTER:
                stem = f"{title}＿{self._character_name(group)}{variant}"
            else:
                stem = f"{title}{variant}"
        return self._claim_filename(stem, extension, group, filename_format, directory)

    @staticmethod
    def _filename_title_and_variant(group: SongGroup) -> tuple[str, str]:
        title = group.title or group.internal_id
        labels: list[str] = []
        if group.singing == SINGING_INST:
            title = re.sub(
                r"\s*[\[［](?:instrumental|インスト)[\]］]\s*$",
                "",
                title,
                flags=re.IGNORECASE,
            )
        if group.data_type == KIND_LIVE:
            labels.append("ライブ")
            if group.is_short_version:
                labels.append("短縮版")
        if group.singing == SINGING_INST:
            labels.append("インスト")
        variant = f"［{'・'.join(labels)}］" if labels else ""
        return title or group.internal_id, variant

    def _claim_filename(
        self,
        stem: str,
        extension: str,
        group: SongGroup,
        filename_format: str,
        directory: Path | None = None,
    ) -> str:
        extension = extension.casefold()
        candidate = f"{_safe_filename(stem)}.{extension}"
        scope = str(directory or "").casefold()
        key = (scope, candidate.casefold())
        owner = self._claimed_filenames.get(key)
        if owner in {None, group.key}:
            self._claimed_filenames[key] = group.key
            return candidate

        if group.data_type == KIND_LIVE and group.version:
            discriminator = group.version
        elif filename_format == FILENAME_TITLE:
            discriminator = self._character_name(group)
        else:
            discriminator = group.internal_id
        collision_stem = f"{stem}＿{discriminator}"
        counter = 1
        while True:
            suffix = "" if counter == 1 else f"＿{counter}"
            candidate = f"{_safe_filename(collision_stem + suffix)}.{extension}"
            key = (scope, candidate.casefold())
            owner = self._claimed_filenames.get(key)
            if owner in {None, group.key}:
                self._claimed_filenames[key] = group.key
                return candidate
            counter += 1

    def _check_cancel(self) -> None:
        if self.cancel_event.is_set():
            raise ExtractionCancelled("ユーザー操作によりキャンセルしました")
