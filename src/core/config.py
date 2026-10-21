from __future__ import annotations

import json
import os
import shutil
import sys
import unicodedata
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests

from .music_catalog import MUSIC_MASTER_URL, parse_music_master
from .models import (
    DEFAULT_FILTER_TYPES,
    FILENAME_TITLE_CHARACTER,
    METADATA_FOLDER_FIELDS,
    MUSIC_KINDS,
    SongMetadata,
)
from .song_metadata import (
    credit_metadata,
    merge_song_metadata,
    metadata_key,
    parse_metadata_document,
)


APP_NAME = "GakumasMusicExtractor"

_MOJIBAKE_MARKERS = frozenset("ÃÂã縺繧譁蟄莠蜊螟陦逕險謇髯鬥")


def normalize_mapping_text(value: object) -> str:
    """Normalize catalog text and reject/recover common encoding corruption."""

    text = unicodedata.normalize("NFC", str(value)).strip()
    if not text or "\ufffd" in text or any(
        unicodedata.category(character) == "Cc" for character in text
    ):
        return ""

    marker_count = sum(character in _MOJIBAKE_MARKERS for character in text)
    candidates: list[str] = []
    if marker_count:
        for encoding in ("cp932", "cp1252", "latin1"):
            try:
                candidates.append(text.encode(encoding).decode("utf-8"))
            except (UnicodeEncodeError, UnicodeDecodeError):
                continue
    for candidate in candidates:
        candidate = unicodedata.normalize("NFC", candidate).strip()
        if "\ufffd" not in candidate and sum(
            character in _MOJIBAKE_MARKERS for character in candidate
        ) < marker_count:
            return candidate
    return text


def bundled_root() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent))
    return Path(__file__).resolve().parents[2]


def app_data_dir() -> Path:
    root = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    return root / APP_NAME


def default_music_dir() -> Path:
    music = Path.home() / "Music"
    return music / "GakumasExtracted"


def _parse_utc_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


@dataclass
class AppSettings:
    game_data_dir: str = ""
    manifest_path: str = ""
    output_dir: str = ""
    default_wav: bool = False
    default_flac: bool = True
    default_normalize_loudness: bool = True
    default_awb: bool = False
    default_mp3: bool = False
    default_acb: bool = False
    format_defaults_version: int = 2
    default_artwork: bool = True
    default_artwork_file: bool = False
    default_official_metadata: bool = True
    default_synced_lyrics: bool = True
    filename_format: str = FILENAME_TITLE_CHARACTER
    folder_structure: list[str] = field(default_factory=list)
    filter_types: list[str] = field(default_factory=lambda: list(DEFAULT_FILTER_TYPES))
    auto_scan: bool = True
    online_fallback: bool = True
    online_catalog_updates: bool = True
    manifest_mode: str = "local_preferred"
    theme: str = "system"

    def __post_init__(self) -> None:
        if not isinstance(self.folder_structure, list):
            self.folder_structure = []
        else:
            allowed = set(METADATA_FOLDER_FIELDS)
            self.folder_structure = list(
                dict.fromkeys(
                    str(value) for value in self.folder_structure if str(value) in allowed
                )
            )
        if not isinstance(self.filter_types, list):
            self.filter_types = list(DEFAULT_FILTER_TYPES)
        else:
            selected = set(self.filter_types)
            self.filter_types = [kind for kind in MUSIC_KINDS if kind in selected]

    @property
    def resolved_output_dir(self) -> Path:
        return Path(self.output_dir).expanduser() if self.output_dir else default_music_dir()


class ConfigStore:
    _CATALOG_CACHE_VERSION = 1
    _CATALOG_RETRY_INTERVAL = timedelta(minutes=10)

    def __init__(self, root: Path | None = None):
        self.root = root or app_data_dir()
        self.settings_path = self.root / "settings.json"

    def load_settings(self) -> AppSettings:
        if not self.settings_path.exists():
            return AppSettings(output_dir=str(default_music_dir()))
        try:
            raw = json.loads(self.settings_path.read_text(encoding="utf-8"))
            if not isinstance(raw, dict):
                raise ValueError("Settings must be an object")
            if raw.get("format_defaults_version", 1) < 2:
                # Migrate the previous WAV-only / WAV+AWB default once, while
                # retaining customized FLAC, MP3 and ACB selections.
                if (
                    raw.get("default_wav", True)
                    and not raw.get("default_flac", False)
                    and not raw.get("default_mp3", False)
                    and not raw.get("default_acb", False)
                ):
                    raw.update(default_wav=False, default_flac=True, default_awb=False)
                raw["format_defaults_version"] = 2
            allowed = AppSettings.__dataclass_fields__.keys()
            return AppSettings(**{key: raw[key] for key in allowed if key in raw})
        except (OSError, ValueError, TypeError):
            return AppSettings(output_dir=str(default_music_dir()))

    def save_settings(self, settings: AppSettings) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        self.settings_path.write_text(
            json.dumps(asdict(settings), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )

    def ensure_mapping_files(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        defaults = bundled_root() / "config"
        for name in ("characters.json", "song_names.json"):
            target = self.root / name
            source = defaults / name
            if not target.exists() and source.exists():
                shutil.copy2(source, target)
        metadata_overrides = self.root / "song_metadata.json"
        if not metadata_overrides.exists():
            metadata_overrides.write_text("{}\n", encoding="utf-8")

    @property
    def music_catalog_cache_path(self) -> Path:
        return self.root / "music_catalog_cache.json"

    def _read_music_catalog_cache(self) -> dict[str, Any]:
        try:
            value = json.loads(self.music_catalog_cache_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        if not isinstance(value, dict) or value.get("version") != self._CATALOG_CACHE_VERSION:
            return {}
        if not isinstance(value.get("song_names"), dict) or not isinstance(
            value.get("song_jackets"), dict
        ):
            return {}
        if len(value["song_names"]) < 100 or len(value["song_jackets"]) < 100:
            return {}
        return value

    def _write_music_catalog_cache(self, value: dict[str, Any]) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        temporary = self.music_catalog_cache_path.with_suffix(".tmp")
        temporary.write_text(
            json.dumps(value, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        temporary.replace(self.music_catalog_cache_path)

    def refresh_music_catalog(self, enabled: bool = True) -> str:
        """Refresh titles and exact jacket mappings without rebuilding the app."""

        cache = self._read_music_catalog_cache()
        if not enabled:
            if cache:
                return "最新曲名・ジャケット情報の自動更新は設定で無効です。保存済み情報を使用します"
            return "最新曲名・ジャケット情報の自動更新は設定で無効です。同梱情報を使用します"

        now = datetime.now(timezone.utc)
        last_attempt = _parse_utc_datetime(cache.get("last_attempt_at"))
        if last_attempt and now - last_attempt < self._CATALOG_RETRY_INTERVAL:
            return "曲名・ジャケット情報の直近の更新結果を使用します"

        headers = {"User-Agent": "GakumasMusicExtractor/1.0"}
        if cache.get("etag"):
            headers["If-None-Match"] = str(cache["etag"])
        if cache.get("last_modified"):
            headers["If-Modified-Since"] = str(cache["last_modified"])

        try:
            response = requests.get(MUSIC_MASTER_URL, headers=headers, timeout=(3, 8))
            if response.status_code == 304 and cache:
                cache["last_attempt_at"] = now.isoformat()
                cache["checked_at"] = now.isoformat()
                self._write_music_catalog_cache(cache)
                return "最新曲名・ジャケット情報を確認しました（変更なし）"
            response.raise_for_status()
            if len(response.content) > 8 * 1024 * 1024:
                raise ValueError("Musicマスターのサイズが上限を超えています")
            names, jackets = parse_music_master(response.content)
            updated = {
                "version": self._CATALOG_CACHE_VERSION,
                "source": MUSIC_MASTER_URL,
                "checked_at": now.isoformat(),
                "last_attempt_at": now.isoformat(),
                "etag": response.headers.get("ETag", ""),
                "last_modified": response.headers.get("Last-Modified", ""),
                "song_names": names,
                "song_jackets": jackets,
            }
            self._write_music_catalog_cache(updated)
            return (
                "最新の曲名・ジャケット情報を更新しました "
                f"（曲名 {len(names):,}件／ジャケット {len(jackets):,}件）"
            )
        except Exception as exc:
            if cache:
                cache["last_attempt_at"] = now.isoformat()
                try:
                    self._write_music_catalog_cache(cache)
                except OSError:
                    pass
                return f"曲名情報のオンライン更新に失敗しました。保存済み情報を使用します（{exc}）"
            return f"曲名情報をオンラインから取得できませんでした。同梱情報を使用します（{exc}）"

    def load_mapping(self, name: str) -> dict[str, str]:
        bundled = self._read_mapping(bundled_root() / "config" / name)
        result = dict(bundled)
        if name in {"song_names.json", "song_jackets.json"}:
            cache = self._read_music_catalog_cache()
            cache_key = "song_names" if name == "song_names.json" else "song_jackets"
            result.update(self._normalize_mapping(cache.get(cache_key, {})))

        user_mapping = self._read_mapping(self.root / name)
        if name in {"song_names.json", "song_jackets.json"}:
            # ensure_mapping_files creates an editable copy of the bundled
            # mapping. Treat only edits and additions as user overrides so an
            # old copied catalog cannot mask newly downloaded game-master data.
            result.update(
                {
                    key: value
                    for key, value in user_mapping.items()
                    if bundled.get(key) != value
                }
            )
        else:
            result.update(user_mapping)
        return result

    @staticmethod
    def _normalize_mapping(value: Any) -> dict[str, str]:
        if not isinstance(value, dict):
            return {}
        result = {}
        for key, item in value.items():
            normalized = normalize_mapping_text(item)
            if normalized:
                result[str(key)] = normalized
        return result

    @classmethod
    def _read_mapping(cls, path: Path) -> dict[str, str]:
        try:
            value: Any = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError, TypeError):
            return {}
        return cls._normalize_mapping(value)

    def load_song_metadata(self) -> dict[str, SongMetadata]:
        result: dict[str, SongMetadata] = {}
        for path in (
            bundled_root() / "config" / "official_song_metadata.json",
            self.root / "song_metadata.json",
        ):
            if not path.exists():
                continue
            try:
                document: Any = json.loads(path.read_text(encoding="utf-8"))
                for key, metadata in parse_metadata_document(document).items():
                    result[key] = merge_song_metadata(
                        result.get(key, SongMetadata()),
                        metadata,
                    )
            except (OSError, ValueError, TypeError):
                continue
        # Also index the catalog by stable game IDs from the bundled master.
        # A title released for multiple character recordings may only use the
        # shared writing credits here. Exact Solo Ver. entries loaded above win.
        official_names_path = bundled_root() / "config" / "song_names.json"
        try:
            official_names: Any = json.loads(official_names_path.read_text(encoding="utf-8"))
            if isinstance(official_names, dict):
                title_characters: dict[str, set[str]] = {}
                for game_id, title in official_names.items():
                    parts = str(game_id).split("/")
                    if len(parts) == 2:
                        title_characters.setdefault(metadata_key(str(title)), set()).add(parts[1])
                for game_id, title in official_names.items():
                    if len(str(game_id).split("/")) != 2:
                        continue
                    metadata = result.get(metadata_key(str(title)))
                    if metadata is not None:
                        characters = title_characters.get(metadata_key(str(title)), set())
                        alias = metadata if len(characters) <= 1 else credit_metadata(metadata)
                        result.setdefault(metadata_key(str(game_id)), alias)
        except (OSError, ValueError, TypeError):
            pass
        return result
