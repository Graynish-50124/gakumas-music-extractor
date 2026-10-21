from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone

import yaml

from core.config import ConfigStore
from core.music_catalog import parse_music_master
from core.scanner import scan_music_assets


def _music_master() -> bytes:
    records = [
        {
            "gameVersionAssetId": "sud_music_general_all-019-kllj_game",
            "displayTitle": "Agitato",
            "jacketAssetId": "all-kllj-019",
        },
        {
            "gameVersionAssetId": "sud_music_general_all-019-hrnm_game",
            "displayTitle": "Agitato",
            "jacketAssetId": "all-hrnm-019",
        },
        {
            "gameVersionAssetId": "sud_music_general_all-020-kllj_game",
            "displayTitle": "Another Song",
            "jacketAssetId": "all-kllj-020",
        },
        {
            "gameVersionAssetId": "sud_music_general_all-020-hrnm_game",
            "displayTitle": "Different Title",
            "jacketAssetId": "all-hrnm-020",
        },
        {
            "gameVersionAssetId": "sud_music_general_all-021-kllj_game-inst",
            "displayTitle": "Agitato (Instrumental)",
            "jacketAssetId": "all-kllj-021-inst",
        },
    ]
    records.extend(
        {
            "gameVersionAssetId": f"sud_music_general_all-{number:03d}-hrnm_game",
            "displayTitle": f"Track {number}",
            "jacketAssetId": f"all-hrnm-{number:03d}",
        }
        for number in range(100, 200)
    )
    return yaml.safe_dump(records, allow_unicode=True).encode("utf-8")


class _Response:
    status_code = 200
    headers = {"ETag": '"music-master-etag"', "Last-Modified": "Wed, 21 Oct 2026 00:00:00 GMT"}

    def __init__(self, content: bytes):
        self.content = content

    def raise_for_status(self) -> None:
        return None


class _Asset:
    def __init__(self, object_id: int, name: str, *, bundle: bool = False):
        self.id = object_id
        self.name = name
        self.objectName = f"O{object_id}"
        self.size = 10
        self.md5 = "0" * 32
        self._url = f"https://example.invalid/O{object_id}"
        if bundle:
            self.crc = 1


class _Manifest:
    def __init__(self, assets: list[_Asset]):
        self.assets = assets

    def search(self, pattern: str) -> list[_Asset]:
        return [asset for asset in self.assets if re.match(pattern, asset.name, re.IGNORECASE)]


def test_music_master_parser_maps_new_titles_and_exact_jackets() -> None:
    names, jackets = parse_music_master(_music_master())

    assert names["sud_music_general_all-019-kllj_game"] == "Agitato"
    assert names["all-019/kllj"] == "Agitato"
    assert names["all-019"] == "Agitato"
    assert jackets["all-019/kllj"] == "all-kllj-019"
    assert jackets["all-019/hrnm"] == "all-hrnm-019"
    assert "all-019" not in jackets
    assert "all-020" not in names
    assert "all-020" not in jackets
    assert "all-021/kllj" not in names
    assert names["sud_music_general_all-021-kllj_game-inst"] == "Agitato (Instrumental)"


def test_music_master_parser_rejects_incomplete_or_unsafe_data() -> None:
    try:
        parse_music_master(b"not: a list")
    except ValueError:
        pass
    else:
        raise AssertionError("invalid Music master should be rejected")

    records = yaml.safe_load(_music_master())
    records[0]["jacketAssetId"] = "../../wrong-file"
    _names, jackets = parse_music_master(yaml.safe_dump(records, allow_unicode=True).encode())
    assert "all-019/kllj" not in jackets


def test_downloaded_mapping_drives_song_title_and_character_jacket() -> None:
    names, jackets = parse_music_master(_music_master())
    groups = scan_music_assets(
        _Manifest(
            [
                _Asset(1, "sud_music_general_all-019-kllj_game.awb"),
                _Asset(2, "sud_music_live_all-019-kllj_true-001.unity3d", bundle=True),
                _Asset(3, "img_general_music_jacket_all-kllj-019.png"),
            ]
        ),
        song_names=names,
        song_jackets=jackets,
    )

    assert len(groups) == 2
    assert all(group.title == "Agitato" for group in groups)
    assert all(
        group.artwork is not None
        and group.artwork.name == "img_general_music_jacket_all-kllj-019.png"
        for group in groups
    )


def test_catalog_refresh_is_cached_and_user_mapping_wins(tmp_path, monkeypatch) -> None:
    requests = []

    def get(url, *, headers, timeout):
        requests.append((url, headers, timeout))
        return _Response(_music_master())

    monkeypatch.setattr("core.config.requests.get", get)
    store = ConfigStore(tmp_path / "settings")
    store.ensure_mapping_files()

    message = store.refresh_music_catalog()
    assert "最新の曲名・ジャケット情報を更新しました" in message
    assert len(requests) == 1
    assert requests[0][2] == (3, 8)

    # The downloaded catalog adds future songs without requiring a local app
    # rebuild, while explicit user edits remain higher priority.
    user_path = store.root / "song_names.json"
    user_mapping = json.loads(user_path.read_text(encoding="utf-8"))
    user_mapping["all-019/kllj"] = "ユーザー指定タイトル"
    user_path.write_text(json.dumps(user_mapping, ensure_ascii=False), encoding="utf-8")
    names = store.load_mapping("song_names.json")
    jackets = store.load_mapping("song_jackets.json")
    assert names["all-019/kllj"] == "ユーザー指定タイトル"
    assert names["all-019"] == "Agitato"
    assert jackets["all-019/kllj"] == "all-kllj-019"

    assert "直近の更新結果" in store.refresh_music_catalog()
    assert len(requests) == 1


def test_catalog_refresh_keeps_last_good_cache_when_offline(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(
        "core.config.requests.get",
        lambda *_args, **_kwargs: _Response(_music_master()),
    )
    store = ConfigStore(tmp_path / "settings")
    store.refresh_music_catalog()

    cached = json.loads(store.music_catalog_cache_path.read_text(encoding="utf-8"))
    cached["last_attempt_at"] = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    store.music_catalog_cache_path.write_text(
        json.dumps(cached, ensure_ascii=False), encoding="utf-8"
    )
    monkeypatch.setattr(
        "core.config.requests.get",
        lambda *_args, **_kwargs: (_ for _ in ()).throw(OSError("offline")),
    )

    message = store.refresh_music_catalog()
    assert "保存済み情報を使用します" in message
    assert store.load_mapping("song_names.json")["all-019/kllj"] == "Agitato"


def test_catalog_refresh_can_be_disabled_without_network(tmp_path, monkeypatch) -> None:
    def fail(*_args, **_kwargs):
        raise AssertionError("network request should not be made")

    monkeypatch.setattr("core.config.requests.get", fail)
    store = ConfigStore(tmp_path / "settings")

    message = store.refresh_music_catalog(enabled=False)

    assert "自動更新は設定で無効" in message
    assert not store.music_catalog_cache_path.exists()
