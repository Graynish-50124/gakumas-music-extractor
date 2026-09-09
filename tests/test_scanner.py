from __future__ import annotations

import re

from core.config import ConfigStore
from core.extractor import ExtractionEngine
from core.models import KIND_GENERAL, KIND_LIVE, KIND_UNIT, SINGING_INST, SongMetadata
from core.scanner import filter_groups, scan_music_assets


class FakeObject:
    def __init__(self, object_id: int, name: str, bundle: bool = False):
        self.id = object_id
        self.name = name
        self.objectName = f"O{object_id}"
        self.size = 10
        self.md5 = "0" * 32
        self._url = f"https://example.invalid/O{object_id}"
        if bundle:
            self.crc = 1


class FakeManifest:
    def __init__(self, objects: list[FakeObject]):
        self.objects = objects

    def search(self, pattern: str):
        return [obj for obj in self.objects if re.match(pattern, obj.name, re.IGNORECASE)]


def test_groups_formats_live_unit_inst_and_future_number() -> None:
    manifest = FakeManifest(
        [
            FakeObject(1, "sud_music_general_all-018-hrnm_game.acb"),
            FakeObject(2, "sud_music_general_all-018-hrnm_game.awb"),
            FakeObject(3, "sud_music_general_all-018-hrnm_game.mp3"),
            FakeObject(4, "sud_music_live_all-018-hrnm_true-001.unity3d", True),
            FakeObject(5, "sud_music_general_all-019-zzzz_game.awb"),
            FakeObject(6, "sud_music_general_unit-123-newunit_game-inst.awb"),
            FakeObject(7, "sud_music_live_all-018-hrnm_normal-001.unity3d", True),
            FakeObject(8, "img_general_music_jacket_all-hrnm-018.png"),
            FakeObject(9, "img_general_music_jacket_unit-newunit-123.png"),
            FakeObject(10, "tln_live_all-018.unity3d", True),
            FakeObject(11, "tln_live_cmmn_all-018-normal-001.unity3d", True),
        ]
    )
    groups = scan_music_assets(manifest, {"all-018/hrnm": "ねぇ、言っちゃうよ。"})
    vocal = next(group for group in groups if group.base_name.endswith("all-018-hrnm_game"))
    assert set(vocal.assets) == {"ACB", "AWB", "MP3"}
    assert vocal.title == "ねぇ、言っちゃうよ。"
    assert vocal.artwork and vocal.artwork.name == "img_general_music_jacket_all-hrnm-018.png"
    assert len(vocal.related_live_keys) == 2
    true_live = next(group for group in groups if group.data_type == KIND_LIVE and group.version == "true-001")
    short_live = next(group for group in groups if group.data_type == KIND_LIVE and group.version == "normal-001")
    assert not true_live.is_short_version
    assert true_live.lyrics_timeline
    assert true_live.lyrics_timeline.name == "tln_live_all-018.unity3d"
    assert true_live.artwork == vocal.artwork
    assert short_live.is_short_version
    assert short_live.lyrics_timeline
    assert short_live.lyrics_timeline.name == "tln_live_cmmn_all-018-normal-001.unity3d"
    normal_catalog = filter_groups(groups, short_version=False)
    expanded = ExtractionEngine(None)._expand_live([vocal], normal_catalog)
    assert true_live in expanded
    assert short_live not in expanded
    assert any(group.internal_id == "all-019" and group.character_id == "zzzz" for group in groups)
    unit = next(group for group in groups if group.data_type == KIND_UNIT)
    assert unit.internal_id == "unit-123"
    assert unit.singing == SINGING_INST
    assert unit.artwork and unit.artwork.name == "img_general_music_jacket_unit-newunit-123.png"


def test_short_live_timeline_prefers_exact_character_and_avoids_wrong_song() -> None:
    groups = scan_music_assets(
        FakeManifest(
            [
                FakeObject(1, "sud_music_live_all-001-hrnm_normal-002.unity3d", True),
                FakeObject(2, "tln_live_hrnm_all-001-normal-002.unity3d", True),
                FakeObject(3, "tln_live_cmmn_all-001-normal-002.unity3d", True),
                FakeObject(4, "tln_live_hrnm-001-normal-002.unity3d", True),
                FakeObject(5, "sud_music_live_hrnm-001-hrnm_normal-002.unity3d", True),
            ]
        )
    )
    all_song = next(group for group in groups if group.internal_id == "all-001")
    character_song = next(group for group in groups if group.internal_id == "hrnm-001")
    assert all_song.lyrics_timeline
    assert all_song.lyrics_timeline.name == "tln_live_hrnm_all-001-normal-002.unity3d"
    assert character_song.lyrics_timeline
    assert character_song.lyrics_timeline.name == "tln_live_hrnm-001-normal-002.unity3d"


def test_music_master_jackets_fix_character_live_and_do_not_guess_bgm() -> None:
    groups = scan_music_assets(
        FakeManifest(
            [
                FakeObject(1, "sud_music_general_amao-001-amao_game.awb"),
                FakeObject(2, "sud_music_live_amao-001-amao_true-001.unity3d", True),
                FakeObject(3, "img_general_music_jacket_char-amao-001.png"),
                FakeObject(4, "img_general_music_jacket_all-amao-001.png"),
                FakeObject(5, "sud_bgm_general_home-01.awb"),
                FakeObject(6, "img_general_music_jacket_bgm-01.png"),
                FakeObject(7, "sud_music_general_unit-001-reiris_game.awb"),
                FakeObject(8, "sud_music_live_unit-001-unit_true-001.unity3d", True),
                FakeObject(9, "img_general_music_jacket_unit-reiris-001.png"),
            ]
        ),
        song_jackets={
            "sud_music_general_amao-001-amao_game": "char-amao-001",
            "amao-001/amao": "char-amao-001",
            "amao-001": "char-amao-001",
            "sud_music_general_unit-001-reiris_game": "unit-reiris-001",
            "unit-001/reiris": "unit-reiris-001",
            "unit-001": "unit-reiris-001",
        },
    )
    character_live = next(
        group for group in groups if group.key.startswith("live:sud_music_live_amao")
    )
    unit_live = next(
        group for group in groups if group.key.startswith("live:sud_music_live_unit")
    )
    bgm = next(group for group in groups if group.data_type == "BGM")
    assert character_live.artwork
    assert character_live.artwork.name == "img_general_music_jacket_char-amao-001.png"
    assert unit_live.artwork
    assert unit_live.artwork.name == "img_general_music_jacket_unit-reiris-001.png"
    assert bgm.artwork is None


def test_filters_search_character_and_kind() -> None:
    groups = scan_music_assets(
        FakeManifest(
            [
                FakeObject(1, "sud_music_general_all-018-hrnm_game.awb"),
                FakeObject(2, "sud_music_live_all-018-hrnm_true-001.unity3d", True),
                FakeObject(3, "sud_music_live_all-018-hrnm_normal-001.unity3d", True),
            ]
        )
    )
    assert len(filter_groups(groups, character_id="hrnm")) == 3
    assert len(filter_groups(groups, data_type=KIND_LIVE)) == 2
    assert len(filter_groups(groups, data_types=[KIND_GENERAL, KIND_LIVE])) == 3
    assert filter_groups(groups, data_types=[]) == []
    assert len(filter_groups(groups, short_version=True)) == 1
    assert len(filter_groups(groups, short_version=False)) == 2
    assert len(filter_groups(groups, search="短縮版")) == 1
    assert len(filter_groups(groups, search="018")) == 3


def test_official_metadata_is_attached_and_searchable() -> None:
    groups = scan_music_assets(
        FakeManifest([FakeObject(1, "sud_music_general_all-018-hrnm_game.awb")]),
        {"all-018/hrnm": "桜フォトグラフ"},
        {
            "桜フォトグラフ": SongMetadata(
                composer="春川仁志(sixth floor)",
                album="桜フォトグラフ",
            )
        },
    )
    assert groups[0].metadata.composer == "春川仁志(sixth floor)"
    assert filter_groups(groups, search="春川仁志") == groups
    assert filter_groups(groups, search="桜フォトグラフ") == groups


def test_exact_character_release_metadata_wins_and_inherits_credits() -> None:
    groups = scan_music_assets(
        FakeManifest([FakeObject(1, "sud_music_general_all-010-hrnm_game.awb")]),
        {"all-010/hrnm": "桜フォトグラフ"},
        {
            "桜フォトグラフ": SongMetadata(
                performer="葛城リーリヤ、紫雲清夏、花海咲季",
                lyricist="Safari Natsukawa",
                composer="春川仁志(sixth floor)",
                album="桜フォトグラフ",
                release_date="2025-04-02",
            ),
            "all-010/hrnm": SongMetadata(
                track_title="桜フォトグラフ [姫崎莉波 Solo Ver.]",
                performer="姫崎莉波",
                album="Season Solo Collection Vol.7「桜フォトグラフ」",
                release_date="2025-04-09",
                track_number="10",
            ),
        },
    )
    metadata = groups[0].metadata
    assert metadata.track_title == "桜フォトグラフ [姫崎莉波 Solo Ver.]"
    assert metadata.performer == "姫崎莉波"
    assert metadata.album == "Season Solo Collection Vol.7「桜フォトグラフ」"
    assert metadata.release_date == "2025-04-09"
    assert metadata.track_number == "10"
    assert metadata.composer == "春川仁志(sixth floor)"


def test_bundled_catalog_separates_released_and_unreleased_solo_versions(tmp_path) -> None:
    catalog = ConfigStore(tmp_path / "settings").load_song_metadata()
    rinami = catalog["all-010/hrnm"]
    misuzu = catalog["all-010/hmsz"]

    assert rinami.track_title == "桜フォトグラフ [姫崎莉波 Solo Ver.]"
    assert rinami.performer == "姫崎莉波"
    assert rinami.album == "Season Solo Collection Vol.7「桜フォトグラフ」"
    assert rinami.track_number == "10"
    assert rinami.release_date == "2025-04-09"
    assert misuzu.composer == "春川仁志(sixth floor)"
    assert not misuzu.album
    assert not misuzu.performer
