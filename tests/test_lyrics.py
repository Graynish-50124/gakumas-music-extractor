from __future__ import annotations

import pytest

from core.lyrics import LyricsExtractionError, parse_subtitle_records


def test_subtitle_records_preserve_game_times_and_make_lrc() -> None:
    lyrics = parse_subtitle_records(
        [
            {"from": 3.536, "to": 7.125, "text": "一行目\r\n"},
            {"from": 8.0, "to": 10.25, "text": "二行目"},
        ],
        source="tln_live_test.unity3d",
    )
    assert lyrics.source == "tln_live_test.unity3d"
    assert lyrics.lines[0].start_ms == 3_536
    assert lyrics.lines[0].end_ms == 7_125
    assert lyrics.plain_text == "一行目\n二行目"
    assert lyrics.lrc_text == "[00:03.536]一行目\n[00:08.000]二行目"


@pytest.mark.parametrize(
    "records",
    [
        [],
        [{"from": 1.0, "to": 0.5, "text": "逆転"}],
        [
            {"from": 2.0, "to": 3.0, "text": "後"},
            {"from": 1.0, "to": 2.0, "text": "前"},
        ],
        [{"from": 1.0, "to": 2.0, "text": ""}],
    ],
)
def test_invalid_subtitle_records_are_rejected(records) -> None:
    with pytest.raises(LyricsExtractionError):
        parse_subtitle_records(records)
