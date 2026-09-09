from __future__ import annotations

import base64
import io
import math
import struct
import wave
from dataclasses import replace

import pytest
from mutagen.flac import FLAC
from mutagen.id3 import ID3
from mutagen.wave import WAVE

from core.audio import (
    ConvertedAudio,
    convert_wav_to_flac,
    measure_wav_loudness,
    normalize_wav_loudness,
    read_flac_embedded_artwork,
    read_flac_tags,
    read_mp3_embedded_artwork,
    read_wav_embedded_artwork,
    read_wav_info_tags,
    verify_audio_components,
    write_flac_tags,
    write_mp3_tags,
    write_wav_info_tags,
)
from core.extractor import ExtractionEngine
from core.lyrics import SyncedLyricLine, SyncedLyrics
from core.song_metadata import export_metadata, export_title
from core.models import (
    FILENAME_ORIGINAL,
    FILENAME_TITLE,
    FILENAME_TITLE_CHARACTER,
    FOLDER_ALBUM,
    FOLDER_ALBUM_ARTIST,
    FOLDER_ARTIST,
    FOLDER_COMPOSER,
    FOLDER_RELEASE_YEAR,
    KIND_GENERAL,
    KIND_LIVE,
    SINGING_INST,
    SINGING_VOCAL,
    AssetRef,
    ExtractionOptions,
    SongGroup,
    SongMetadata,
)


def _chunk(chunk_id: bytes, payload: bytes) -> bytes:
    return chunk_id + len(payload).to_bytes(4, "little") + payload + (b"\x00" if len(payload) & 1 else b"")


def _wav_with_album() -> bytes:
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(8_000)
        wav.writeframes(b"\x00\x00" * 16)
    data = bytearray(output.getvalue())
    data.extend(_chunk(b"LIST", b"INFO" + _chunk(b"IPRD", "既存アルバム".encode("utf-8") + b"\x00")))
    data[4:8] = (len(data) - 8).to_bytes(4, "little")
    return bytes(data)


def _quiet_sine_wav(duration: float = 3.0, sample_rate: int = 44_100) -> bytes:
    output = io.BytesIO()
    frames = bytearray()
    for index in range(round(duration * sample_rate)):
        sample = round(math.sin(2 * math.pi * 440 * index / sample_rate) * 0.03 * 32767)
        frames.extend(struct.pack("<hh", sample, sample))
    with wave.open(output, "wb") as wav:
        wav.setnchannels(2)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(frames)
    return output.getvalue()


PNG_ARTWORK = b"\x89PNG\r\n\x1a\n" + b"test-cover-art"
MINIMAL_FLAC = base64.b64decode(
    "ZkxhQwAAACIAEAAQAAAMAAAMAfQA8AAAABBwvI9LcqhpIUaL+OhEHc5RhAAALAwAAABM"
    "YXZmNjMuMS4xMDEBAAAAFAAAAGVuY29kZXI9TGF2ZjYzLjEuMTAx//hkCAAPzgAAAA6F"
)
HAS_FFMPEG = verify_audio_components()["ffmpeg"] is not None
OFFICIAL_METADATA = SongMetadata(
    performer="初星学園",
    lyricist="作詞者",
    composer="作曲者",
    arranger="編曲者",
    album="正式リリース名",
    release_date="2025-04-02",
    track_number="2",
    disc_number="1",
    label="ASOBINOTES",
    copyright="権利表記",
    source_url="https://gakuen-label.idolmaster-official.jp/discography/example",
)
SYNCED_LYRICS = SyncedLyrics(
    lines=(
        SyncedLyricLine("一行目", 1_234, 2_500),
        SyncedLyricLine("二行目", 3_456, 4_800),
    ),
    source="tln_live_test.unity3d",
)


def _asset(name: str = "sud_music_general_amao-001-amao_game.awb") -> AssetRef:
    return AssetRef(name, 1, name, 0, "", "", "resource", object())


def _group(
    *,
    key: str = "normal",
    character_id: str = "amao",
    data_type: str = KIND_GENERAL,
    version: str = "game",
    title: str = "Fluorite",
    singing: str = SINGING_VOCAL,
) -> SongGroup:
    return SongGroup(
        key=key,
        internal_id="amao-001",
        character_id=character_id,
        data_type=data_type,
        singing=singing,
        version=version,
        base_name="sud_music_general_amao-001-amao_game",
        title=title,
    )


def test_wav_title_and_artist_tags_preserve_other_info() -> None:
    original = _wav_with_album()
    tagged = write_wav_info_tags(
        original,
        title="Fluorite",
        artist="有村麻央",
        artwork=PNG_ARTWORK,
    )
    assert read_wav_info_tags(tagged) == {
        "IPRD": "既存アルバム",
        "INAM": "Fluorite",
        "IART": "有村麻央",
    }
    assert "有村麻央".encode("cp932") in tagged
    assert "有村麻央".encode("utf-8") not in tagged
    assert read_wav_embedded_artwork(tagged) == PNG_ARTWORK
    assert not WAVE(io.BytesIO(tagged)).tags.getall("TALB")
    with wave.open(io.BytesIO(tagged), "rb") as wav:
        assert wav.getnframes() == 16
        assert wav.readframes(16) == b"\x00\x00" * 16

    updated = write_wav_info_tags(tagged, title="新タイトル", artist="花海咲季")
    assert read_wav_info_tags(updated)["INAM"] == "新タイトル"
    assert read_wav_info_tags(updated)["IART"] == "花海咲季"
    assert updated.count(b"INAM") == 1
    assert updated.count(b"IART") == 1
    assert read_wav_embedded_artwork(updated) == PNG_ARTWORK


def test_mp3_title_artist_and_cover_art_tags() -> None:
    original = b"\xff\xfb\x90\x64" + b"\x00" * 256
    tagged = write_mp3_tags(
        original,
        title="Fluorite",
        artist="有村麻央",
        artwork=PNG_ARTWORK,
    )
    tags = ID3(io.BytesIO(tagged))
    assert str(tags["TIT2"]) == "Fluorite"
    assert str(tags["TPE1"]) == "有村麻央"
    assert not tags.getall("TALB")
    assert read_mp3_embedded_artwork(tagged) == PNG_ARTWORK


def test_official_metadata_is_written_to_wav_and_id3() -> None:
    tagged = write_wav_info_tags(
        _wav_with_album(),
        title="桜フォトグラフ",
        artist="姫崎莉波",
        metadata=OFFICIAL_METADATA,
    )
    info = read_wav_info_tags(tagged)
    assert info["IPRD"] == "正式リリース名"
    assert info["IMUS"] == "作曲者"
    assert info["IWRI"] == "作詞者"
    assert info["ICRD"] == "2025-04-02"
    assert info["ITRK"] == "2"
    tags = WAVE(io.BytesIO(tagged)).tags
    assert tags is not None
    assert str(tags["TALB"]) == "正式リリース名"
    assert str(tags["TCOM"]) == "作曲者"
    assert str(tags["TEXT"]) == "作詞者"
    assert str(tags["TXXX:ARRANGER"]) == "編曲者"


def test_synced_lyrics_are_written_to_wav_id3() -> None:
    tagged = write_wav_info_tags(
        _wav_with_album(),
        title="テスト曲",
        artist="テスト歌手",
        lyrics=SYNCED_LYRICS,
    )
    tags = WAVE(io.BytesIO(tagged)).tags
    assert tags is not None
    uslt = tags.getall("USLT")
    sylt = tags.getall("SYLT")
    assert len(uslt) == 1 and uslt[0].text == "一行目\n二行目"
    assert len(sylt) == 1
    assert sylt[0].format == 2
    assert sylt[0].type == 1
    assert sylt[0].text == [("一行目", 1_234), ("二行目", 3_456)]


def test_official_metadata_is_written_to_mp3() -> None:
    tagged = write_mp3_tags(
        b"\xff\xfb\x90\x64" + b"\x00" * 256,
        title="桜フォトグラフ",
        artist="姫崎莉波",
        metadata=OFFICIAL_METADATA,
    )
    tags = ID3(io.BytesIO(tagged))
    assert str(tags["TALB"]) == "正式リリース名"
    assert str(tags["TPE2"]) == "初星学園"
    assert str(tags["TCOM"]) == "作曲者"
    assert str(tags["TEXT"]) == "作詞者"
    assert str(tags["TXXX:ARRANGER"]) == "編曲者"
    assert str(tags["TRCK"]) == "2"
    assert str(tags["TPOS"]) == "1"
    assert str(tags["TPUB"]) == "ASOBINOTES"


def test_flac_metadata_writer_does_not_require_ffmpeg() -> None:
    flac = write_flac_tags(
        MINIMAL_FLAC,
        title="Fluorite",
        artist="有村麻央",
        artwork=PNG_ARTWORK,
    )
    assert read_flac_tags(flac)["title"] == "Fluorite"
    assert read_flac_tags(flac)["artist"] == "有村麻央"
    assert "album" not in read_flac_tags(flac)
    assert read_flac_embedded_artwork(flac) == PNG_ARTWORK


def test_official_metadata_is_written_to_flac() -> None:
    flac = write_flac_tags(
        MINIMAL_FLAC,
        title="桜フォトグラフ",
        artist="姫崎莉波",
        artwork=None,
        metadata=OFFICIAL_METADATA,
    )
    tags = read_flac_tags(flac)
    assert tags["album"] == "正式リリース名"
    assert tags["albumartist"] == "初星学園"
    assert tags["composer"] == "作曲者"
    assert tags["lyricist"] == "作詞者"
    assert tags["arranger"] == "編曲者"
    assert tags["date"] == "2025-04-02"
    assert tags["tracknumber"] == "2"
    assert tags["organization"] == "ASOBINOTES"


def test_synced_lyrics_are_written_to_flac() -> None:
    flac = write_flac_tags(
        MINIMAL_FLAC,
        title="テスト曲",
        artist="テスト歌手",
        artwork=None,
        lyrics=SYNCED_LYRICS,
    )
    tags = read_flac_tags(flac)
    assert tags["lyrics"] == "一行目\n二行目"
    assert tags["syncedlyrics"] == "[00:01.234]一行目\n[00:03.456]二行目"


@pytest.mark.skipif(not HAS_FFMPEG, reason="同梱FFmpegなし")
def test_wav_to_flac_preserves_pcm_and_writes_metadata() -> None:
    source = _wav_with_album()
    flac = convert_wav_to_flac(
        source,
        title="Fluorite",
        artist="有村麻央",
        artwork=PNG_ARTWORK,
    )
    parsed = FLAC(io.BytesIO(flac))
    assert flac.startswith(b"fLaC")
    assert parsed.info.sample_rate == 8_000
    assert parsed.info.channels == 1
    assert parsed.info.total_samples == 16
    assert read_flac_tags(flac)["title"] == "Fluorite"
    assert read_flac_tags(flac)["artist"] == "有村麻央"
    assert "album" not in read_flac_tags(flac)
    assert read_flac_embedded_artwork(flac) == PNG_ARTWORK


@pytest.mark.skipif(not HAS_FFMPEG, reason="同梱FFmpegなし")
def test_loudness_normalization_reaches_streaming_level_without_clipping() -> None:
    source = _quiet_sine_wav()
    before = measure_wav_loudness(source)
    normalized = normalize_wav_loudness(source)
    after = measure_wav_loudness(normalized.data)

    assert before.integrated_lufs < -20.0
    assert normalized.applied
    assert after.integrated_lufs == pytest.approx(-14.0, abs=0.15)
    assert after.true_peak_dbtp <= -0.9
    assert normalized.output_lufs == pytest.approx(after.integrated_lufs, abs=0.15)
    with wave.open(io.BytesIO(source), "rb") as original_wav:
        original_spec = (
            original_wav.getframerate(),
            original_wav.getnchannels(),
            original_wav.getsampwidth(),
            original_wav.getnframes(),
        )
    with wave.open(io.BytesIO(normalized.data), "rb") as normalized_wav:
        normalized_spec = (
            normalized_wav.getframerate(),
            normalized_wav.getnchannels(),
            normalized_wav.getsampwidth(),
            normalized_wav.getnframes(),
        )
    assert normalized_spec == original_spec


@pytest.mark.skipif(not HAS_FFMPEG, reason="同梱FFmpegなし")
def test_flac_only_does_not_leave_wav_file(tmp_path) -> None:
    engine = ExtractionEngine(None, {"amao": "有村麻央"})
    group = _group()
    written = engine._save_converted(
        group,
        _asset(),
        _wav_with_album(),
        "audio/wav",
        ExtractionOptions(
            output_dir=tmp_path,
            save_wav=False,
            save_flac=True,
            save_awb=False,
        ),
        PNG_ARTWORK,
    )
    flac = tmp_path / "Fluorite＿有村麻央.flac"
    assert written == [flac]
    assert flac.read_bytes().startswith(b"fLaC")
    assert not (tmp_path / "Fluorite＿有村麻央.wav").exists()


def test_metadata_folder_hierarchy_is_used_for_every_output(tmp_path) -> None:
    engine = ExtractionEngine(None, {"amao": "有村麻央"})
    group = _group()
    group.metadata = replace(
        OFFICIAL_METADATA,
        track_title="Fluorite [有村麻央 Solo Ver.]",
    )
    options = ExtractionOptions(
        output_dir=tmp_path,
        save_wav=True,
        save_flac=False,
        save_awb=False,
        normalize_loudness=False,
        folder_structure=[
            FOLDER_ARTIST,
            FOLDER_ALBUM,
            FOLDER_ALBUM_ARTIST,
            FOLDER_COMPOSER,
            FOLDER_RELEASE_YEAR,
        ],
    )

    written = engine._save_converted(
        group,
        _asset(),
        _wav_with_album(),
        "audio/wav",
        options,
        None,
    )

    expected = (
        tmp_path
        / "有村麻央"
        / "有村麻央"
        / "学園アイドルマスター"
        / "作曲者"
        / "Fluorite＿有村麻央.wav"
    )
    assert written == [expected]
    assert expected.is_file()
    assert read_wav_info_tags(expected.read_bytes())["INAM"] == "Fluorite"


def test_missing_metadata_folder_is_skipped_and_directories_scope_collisions(tmp_path) -> None:
    engine = ExtractionEngine(None, {"amao": "有村麻央", "hrnm": "姫崎莉波"})
    first = _group(key="amao")
    second = _group(key="hrnm", character_id="hrnm")
    options = ExtractionOptions(
        output_dir=tmp_path,
        filename_format=FILENAME_TITLE,
        folder_structure=[FOLDER_ALBUM, FOLDER_ARTIST],
    )
    first_dir = engine._output_directory(first, options)
    second_dir = engine._output_directory(second, options)

    assert first_dir == tmp_path / "有村麻央" / "有村麻央"
    assert second_dir == tmp_path / "姫崎莉波" / "姫崎莉波"
    assert engine._output_filename(
        first, _asset(), "wav", FILENAME_TITLE, first_dir
    ) == "Fluorite.wav"
    assert engine._output_filename(
        second, _asset(), "wav", FILENAME_TITLE, second_dir
    ) == "Fluorite.wav"


def test_artwork_is_embedded_without_saving_a_separate_image(tmp_path, monkeypatch) -> None:
    import core.extractor as extractor_module

    artwork_asset = AssetRef(
        "img_general_music_jacket_amao-001.png",
        2,
        "artwork",
        len(PNG_ARTWORK),
        "",
        "",
        "resource",
        object(),
    )
    group = _group()
    group.artwork = artwork_asset
    group.assets["AWB"] = _asset()
    engine = ExtractionEngine(None, {"amao": "有村麻央"})
    monkeypatch.setattr(
        engine,
        "_obtain",
        lambda asset, _index, _total: PNG_ARTWORK if asset is artwork_asset else b"raw",
    )
    monkeypatch.setattr(
        extractor_module,
        "decode_game_audio_to_wav",
        lambda _asset_ref, _raw: ConvertedAudio(_wav_with_album(), "audio/wav"),
    )

    written = engine.extract(
        [group],
        [group],
        ExtractionOptions(output_dir=tmp_path, save_wav=True, save_flac=False, save_awb=False),
    )
    wav = tmp_path / "Fluorite＿有村麻央.wav"
    image = tmp_path / "Fluorite＿有村麻央.png"
    assert written == [wav]
    assert not image.exists()
    assert read_wav_embedded_artwork(wav.read_bytes()) == PNG_ARTWORK


def test_three_filename_formats_and_live_marker() -> None:
    engine = ExtractionEngine(None, {"amao": "有村麻央"})
    group = _group()
    asset = _asset()
    assert engine._output_filename(group, asset, "wav", FILENAME_TITLE_CHARACTER) == "Fluorite＿有村麻央.wav"
    assert engine._output_filename(group, asset, "awb", FILENAME_ORIGINAL) == (
        "sud_music_general_amao-001-amao_game.awb"
    )
    assert engine._output_filename(group, asset, "mp3", FILENAME_TITLE) == "Fluorite.mp3"
    assert engine._output_filename(group, asset, "flac", FILENAME_TITLE) == "Fluorite.flac"

    live = _group(key="live", data_type=KIND_LIVE, version="true-001")
    live_asset = _asset("sud_music_live_amao-001-amao_true-001.unity3d")
    assert engine._output_filename(live, live_asset, "wav", FILENAME_TITLE_CHARACTER) == (
        "Fluorite＿有村麻央［ライブ］.wav"
    )

    short_live = _group(key="short", data_type=KIND_LIVE, version="normal-001")
    assert engine._output_filename(short_live, live_asset, "wav", FILENAME_TITLE_CHARACTER) == (
        "Fluorite＿有村麻央［ライブ・短縮版］.wav"
    )

    instrumental = _group(title="Fluorite [Instrumental]", singing=SINGING_INST)
    assert engine._output_filename(instrumental, asset, "wav", FILENAME_TITLE_CHARACTER) == (
        "Fluorite＿有村麻央［インスト］.wav"
    )


def test_windows_invalid_title_characters_become_readable_fullwidth_forms() -> None:
    engine = ExtractionEngine(None, {"amao": "有村麻央"})
    group = _group(title='A/B? C:D* "E"')
    assert engine._output_filename(group, _asset(), "wav", FILENAME_TITLE_CHARACTER) == (
        "A／B？ C：D＊ ”E”＿有村麻央.wav"
    )


def test_title_only_collision_gets_character_discriminator() -> None:
    engine = ExtractionEngine(None, {"amao": "有村麻央", "hrnm": "姫崎莉波"})
    first = _group(key="amao")
    second = _group(key="hrnm", character_id="hrnm")
    assert engine._output_filename(first, _asset(), "wav", FILENAME_TITLE) == "Fluorite.wav"
    assert engine._output_filename(second, _asset(), "wav", FILENAME_TITLE) == "Fluorite＿姫崎莉波.wav"


def test_unit_character_names_are_expanded() -> None:
    engine = ExtractionEngine(None, {"amao": "有村麻央", "hrnm": "姫崎莉波"})
    unit = _group(character_id="amaohrnm")
    assert engine._character_name(unit) == "有村麻央・姫崎莉波"


@pytest.mark.parametrize("kind,version,expected_title,expected_album", [
    (KIND_GENERAL, "game", "Fluorite", "有村麻央"),
    (KIND_LIVE, "true-001", "Fluorite[ライブ]", "有村麻央[ライブ]"),
    (KIND_LIVE, "normal-001", "Fluorite[ライブ・短縮]", "有村麻央[ライブ]"),
])
@pytest.mark.parametrize("include_credits", [True, False])
@pytest.mark.skipif(not HAS_FFMPEG, reason="同梱FFmpegなし")
def test_export_tag_policy_in_actual_wav_flac_and_mp3_files(
    tmp_path, monkeypatch, kind, version, expected_title, expected_album, include_credits
) -> None:
    group = _group(data_type=kind, version=version)
    group.metadata = replace(OFFICIAL_METADATA, track_title="別の正式Solo Ver.名")
    engine = ExtractionEngine(None, {"amao": "有村麻央"})
    old_wav = write_wav_info_tags(
        _wav_with_album(), title="旧題名", artist="旧歌手", metadata=OFFICIAL_METADATA,
    )
    options = ExtractionOptions(
        output_dir=tmp_path, save_wav=True, save_flac=True, normalize_loudness=False,
        embed_official_metadata=include_credits,
    )
    written = engine._save_converted(group, _asset(), old_wav, "audio/wav", options, None)
    wav = next(path for path in written if path.suffix == ".wav")
    flac = next(path for path in written if path.suffix == ".flac")
    info = read_wav_info_tags(wav.read_bytes())
    assert info["INAM"] == expected_title
    assert info["IPRD"] == expected_album
    assert info["IART"] == "有村麻央"
    assert not {"ICRD", "ITRK"}.intersection(info)

    old_mp3 = write_mp3_tags(
        b"\xff\xfb\x90\x64" + b"\x00" * 256,
        title="旧題名", artist="旧歌手", metadata=OFFICIAL_METADATA,
    )
    group.assets["MP3"] = _asset("original.mp3")
    monkeypatch.setattr(engine, "_obtain", lambda *_args: old_mp3)
    mp3 = engine._save_raw(group, "MP3", options, {}, 0, 1, None)[0]
    for tags in (WAVE(wav).tags, ID3(mp3)):
        assert str(tags["TIT2"]) == expected_title
        assert str(tags["TALB"]) == expected_album
        assert str(tags["TPE1"]) == "有村麻央"
        assert str(tags["TPE2"]) == "学園アイドルマスター"
        assert not any(tags.getall(key) for key in ("TDRC", "TRCK", "TPOS"))
        for key, value in (("TCOM", "作曲者"), ("TEXT", "作詞者"), ("TXXX:ARRANGER", "編曲者")):
            assert str(tags.get(key, "")) == (value if include_credits else "")
    tags = read_flac_tags(flac.read_bytes())
    assert tags["title"] == expected_title
    assert tags["album"] == expected_album
    assert tags["artist"] == "有村麻央"
    assert tags["albumartist"] == "学園アイドルマスター"
    assert not {"date", "tracknumber", "discnumber"}.intersection(tags)
    for key, value in (("composer", "作曲者"), ("lyricist", "作詞者"), ("arranger", "編曲者")):
        assert tags.get(key, "") == (value if include_credits else "")
    assert group.metadata.album == "正式リリース名"  # Reference data is never mutated.
    assert group.metadata.release_date == "2025-04-02"


def test_flac_export_removes_preexisting_release_fields_and_aliases() -> None:
    stream = io.BytesIO(write_flac_tags(
        MINIMAL_FLAC, title="旧題名", artist="旧歌手", artwork=None, metadata=OFFICIAL_METADATA,
    ))
    old = FLAC(stream)
    aliases = ("year", "originaldate", "tracktotal", "totaltracks", "disctotal", "totaldiscs")
    for key in aliases:
        old[key] = ["99"]
    old["comment"] = ["残すメモ"]
    stream.seek(0)
    old.save(stream)
    group = _group()
    data = write_flac_tags(
        stream.getvalue(), title=export_title(group), artist="有村麻央", artwork=None,
        metadata=export_metadata(group, artist="有村麻央"),
    )
    tags = read_flac_tags(data)
    assert not set((*aliases, "date", "tracknumber", "discnumber")).intersection(tags)
    assert tags["comment"] == "残すメモ"


@pytest.mark.parametrize("include_live", [False, True])
def test_live_selection_never_fetches_or_exports_normal_audio(tmp_path, monkeypatch, include_live) -> None:
    import core.extractor as extractor_module

    normal = _group(key="normal")
    live = _group(key="live", data_type=KIND_LIVE, version="true-001")
    normal.assets["AWB"] = _asset()
    live.assets["LIVE"] = _asset("sud_music_live_amao-001-amao_true-001.unity3d")
    normal.related_live_keys = ["live"]
    live.related_live_keys = ["normal"]  # Reject even an invalid reverse association.
    engine = ExtractionEngine(None, {"amao": "有村麻央"})
    obtained = []

    def obtain(asset, *_args):
        obtained.append(asset)
        return b"raw"

    monkeypatch.setattr(engine, "_obtain", obtain)
    monkeypatch.setattr(extractor_module, "decode_game_audio_to_wav",
                        lambda *_args: ConvertedAudio(_wav_with_album(), "audio/wav"))
    written = engine.extract([live], [normal, live], ExtractionOptions(
        output_dir=tmp_path, save_wav=True, save_flac=False, normalize_loudness=False,
        include_live=include_live,
    ))
    assert obtained == [live.assets["LIVE"]]
    assert written == [tmp_path / "Fluorite＿有村麻央［ライブ］.wav"]
