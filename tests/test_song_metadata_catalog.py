from __future__ import annotations

from tools.update_song_metadata import build_catalog


def test_solo_tracks_are_cataloged_by_game_song_and_character() -> None:
    records = [
        {
            "id": "season-vol7",
            "title": "Season Solo Collection Vol.7「桜フォトグラフ」",
            "category": ["ALBUM"],
            "release_date": "2025-04-08T15:00:00.000Z",
            "artist": "作詞：Safari Natsukawa\n作曲・編曲：春川仁志(sixth floor)",
            "tracks": [
                {"index": "1", "name": "桜フォトグラフ"},
                {"index": " 10 ", "name": "桜フォトグラフ [姫崎莉波 Solo Ver.]"},
                {"index": "13", "name": "桜フォトグラフ [Instrumental]"},
            ],
        }
    ]
    catalog = build_catalog(
        records,
        {
            "all-010/hrnm": "桜フォトグラフ",
            "all-010/hmsz": "桜フォトグラフ",
            "sud_music_general_all-010-all_game-inst": "桜フォトグラフ [Instrumental]",
        },
        {"hrnm": "姫崎莉波", "hmsz": "秦谷美鈴"},
    )

    solo = catalog["songs"]["all-010/hrnm"]
    assert catalog["_meta"]["schema"] == 2
    assert solo["track_title"] == "桜フォトグラフ [姫崎莉波 Solo Ver.]"
    assert solo["performer"] == "姫崎莉波"
    assert solo["album"] == "Season Solo Collection Vol.7「桜フォトグラフ」"
    assert solo["release_date"] == "2025-04-09"
    assert solo["track_number"] == "10"
    assert solo["lyricist"] == "Safari Natsukawa"
    assert solo["composer"] == "春川仁志(sixth floor)"
    assert solo["arranger"] == "春川仁志(sixth floor)"
    assert "all-010/hmsz" not in catalog["songs"]
