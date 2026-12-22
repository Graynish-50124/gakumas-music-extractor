from __future__ import annotations

import wave
from pathlib import Path

import pytest
from mutagen.flac import FLAC
from mutagen.wave import WAVE

from core.config import ConfigStore
from core.audio import (
    measure_wav_loudness,
    read_flac_embedded_artwork,
    read_flac_tags,
    read_mp3_embedded_artwork,
    read_wav_embedded_artwork,
    read_wav_info_tags,
)
from core.extractor import ExtractionEngine, OctoCacheResolver
from core.lyrics import extract_synced_lyrics
from core.manifest import load_local_manifest, select_latest_manifest
from core.models import KIND_BGM, KIND_LIVE, ExtractionOptions
from core.scanner import scan_music_assets


OCTO_ROOT = Path.home() / "gakumas" / "octo"


@pytest.mark.skipif(not OCTO_ROOT.exists(), reason="学マスPC版ローカルデータなし")
def test_real_manifest_acceptance_and_cache(tmp_path: Path) -> None:
    candidate = select_latest_manifest(OCTO_ROOT)
    manifest = load_local_manifest(candidate.path)
    store = ConfigStore(tmp_path / "settings")
    groups = scan_music_assets(
        manifest,
        store.load_mapping("song_names.json"),
        store.load_song_metadata(),
        store.load_mapping("song_jackets.json"),
    )
    group = next(
        item
        for item in groups
        if item.internal_id == "all-018"
        and item.character_id == "hrnm"
        and item.singing == "歌入り"
    )
    assert set(group.assets) >= {"ACB", "AWB", "MP3"}
    assert group.title in {"「ねえ、言っちゃうよ。」", "ねぇ、言っちゃうよ。"}
    live = next(
        item
        for item in groups
        if item.internal_id == "all-018"
        and item.character_id == "hrnm"
        and item.data_type == "ライブ"
        and item.version == "true-001"
    )
    assert live.title in {"「ねえ、言っちゃうよ。」", "ねぇ、言っちゃうよ。"}
    assert not live.is_short_version
    short_live = next(item for item in groups if item.data_type == "ライブ" and item.version.startswith("normal-"))
    assert short_live.is_short_version
    assert live.lyrics_timeline is not None
    assert short_live.lyrics_timeline is not None
    resolver = OctoCacheResolver(OCTO_ROOT)
    short_timeline = resolver.find(short_live.lyrics_timeline)
    # The manifest can list assets not downloaded on this installation.
    if short_timeline is not None:
        assert extract_synced_lyrics(
            short_live.lyrics_timeline, short_timeline.read_bytes()
        ).lines
    assert resolver.find(group.assets["AWB"]) is not None
    assert group.artwork is not None
    assert group.artwork.name == "img_general_music_jacket_all-hrnm-018.png"
    character_live = next(
        item
        for item in groups
        if item.data_type == KIND_LIVE
        and item.internal_id == "amao-001"
        and item.version == "true-001"
    )
    unit_live = next(
        item
        for item in groups
        if item.data_type == KIND_LIVE
        and item.internal_id == "unit-001"
        and item.version == "true-001"
    )
    assert character_live.artwork
    assert character_live.artwork.name == "img_general_music_jacket_char-amao-001.png"
    assert unit_live.title == "雨上がりのアイリス"
    assert unit_live.artwork
    assert unit_live.artwork.name == "img_general_music_jacket_unit-reiris-001.png"
    assert all(item.artwork is None for item in groups if item.data_type == KIND_BGM)


@pytest.mark.skipif(not OCTO_ROOT.exists(), reason="学マスPC版ローカルデータなし")
def test_real_awb_and_wav_extraction(tmp_path: Path) -> None:
    manifest = load_local_manifest(select_latest_manifest(OCTO_ROOT).path)
    store = ConfigStore()
    groups = scan_music_assets(
        manifest,
        store.load_mapping("song_names.json"),
        store.load_song_metadata(),
        store.load_mapping("song_jackets.json"),
    )
    group = next(
        item
        for item in groups
        if item.internal_id == "all-010"
        and item.character_id == "hrnm"
        and item.singing == "歌入り"
    )
    engine = ExtractionEngine(OCTO_ROOT, {"hrnm": "姫崎莉波"})
    written = engine.extract(
        [group],
        groups,
        ExtractionOptions(
            output_dir=tmp_path,
            save_wav=True,
            save_flac=True,
            save_awb=True,
            save_mp3=True,
            save_artwork=True,
        ),
    )
    awb = tmp_path / f"{group.title}＿姫崎莉波.awb"
    wav = tmp_path / f"{group.title}＿姫崎莉波.wav"
    flac = tmp_path / f"{group.title}＿姫崎莉波.flac"
    mp3 = tmp_path / f"{group.title}＿姫崎莉波.mp3"
    artwork = tmp_path / f"{group.title}＿姫崎莉波.png"
    assert awb in written and awb.read_bytes()[:4] == b"AFS2"
    assert wav in written and wav.read_bytes()[:4] in {b"RIFF", b"RF64"}
    assert flac in written and flac.read_bytes()[:4] == b"fLaC"
    wav_tags = read_wav_info_tags(wav.read_bytes())
    assert wav_tags["INAM"] == group.title
    assert wav_tags["IART"] == "姫崎莉波"
    assert wav_tags["IPRD"] == "姫崎莉波"
    assert wav_tags["IMUS"] == group.metadata.composer
    assert artwork in written and artwork.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert read_wav_embedded_artwork(wav.read_bytes()) == artwork.read_bytes()
    flac_tags = read_flac_tags(flac.read_bytes())
    assert flac_tags["title"] == group.title
    assert read_flac_tags(flac.read_bytes())["artist"] == "姫崎莉波"
    assert flac_tags["album"] == "姫崎莉波"
    assert flac_tags["albumartist"] == "学園アイドルマスター"
    assert not {"tracknumber", "discnumber", "date"}.intersection(flac_tags)
    assert flac_tags["composer"] == group.metadata.composer
    assert read_flac_embedded_artwork(flac.read_bytes()) == artwork.read_bytes()
    assert not WAVE(wav).tags.getall("SYLT")
    assert "syncedlyrics" not in flac_tags
    loudness = measure_wav_loudness(wav.read_bytes())
    assert loudness.integrated_lufs == pytest.approx(-14.0, abs=0.15)
    assert loudness.true_peak_dbtp <= -0.9
    parsed_flac = FLAC(flac)
    with wave.open(str(wav), "rb") as stream:
        assert parsed_flac.info.sample_rate == stream.getframerate()
        assert parsed_flac.info.channels == stream.getnchannels()
        assert parsed_flac.info.total_samples == stream.getnframes()
    assert mp3 in written and mp3.read_bytes().startswith(b"ID3")
    assert read_mp3_embedded_artwork(mp3.read_bytes()) == artwork.read_bytes()


@pytest.mark.skipif(not OCTO_ROOT.exists(), reason="学マスPC版ローカルデータなし")
def test_real_live_true_wav_extraction(tmp_path: Path) -> None:
    manifest = load_local_manifest(select_latest_manifest(OCTO_ROOT).path)
    store = ConfigStore()
    groups = scan_music_assets(
        manifest,
        store.load_mapping("song_names.json"),
        store.load_song_metadata(),
        store.load_mapping("song_jackets.json"),
    )
    live = next(
        item
        for item in groups
        if item.internal_id == "all-010"
        and item.character_id == "hrnm"
        and item.data_type == "ライブ"
        and item.version == "true-001"
    )
    engine = ExtractionEngine(OCTO_ROOT, {"hrnm": "姫崎莉波"})
    written = engine.extract(
        [live],
        groups,
        ExtractionOptions(
            output_dir=tmp_path,
            save_wav=True,
            save_flac=True,
            save_awb=False,
            save_artwork=True,
            include_live=True,
        ),
    )
    wav = tmp_path / f"{live.title}＿姫崎莉波［ライブ］.wav"
    flac = tmp_path / f"{live.title}＿姫崎莉波［ライブ］.flac"
    artwork = tmp_path / f"{live.title}＿姫崎莉波［ライブ］.png"
    assert wav in written and wav.read_bytes()[:4] in {b"RIFF", b"RF64"}
    assert flac in written and flac.read_bytes()[:4] == b"fLaC"
    with wave.open(str(wav), "rb") as stream:
        assert stream.getnchannels() == 2
        assert stream.getframerate() == 48_000
        assert stream.getnframes() > 48_000 * 60
    wav_tags = read_wav_info_tags(wav.read_bytes())
    assert wav_tags["INAM"] == f"{live.title}[ライブ]"
    assert wav_tags["IART"] == "姫崎莉波"
    assert not live.metadata.album
    assert wav_tags["IPRD"] == "姫崎莉波[ライブ]"
    assert read_flac_tags(flac.read_bytes())["album"] == "姫崎莉波[ライブ]"
    assert set(written) == {wav, flac, artwork}
    assert artwork in written and artwork.read_bytes().startswith(b"\x89PNG\r\n\x1a\n")
    assert read_wav_embedded_artwork(wav.read_bytes()) == artwork.read_bytes()
    assert read_flac_embedded_artwork(flac.read_bytes()) == artwork.read_bytes()
    wav_id3 = WAVE(wav).tags
    assert wav_id3 is not None
    assert wav_id3.getall("USLT")
    synced = wav_id3.getall("SYLT")
    assert len(synced) == 1
    assert len(synced[0].text) == 12
    assert synced[0].text[0][1] == 19_300
    flac_tags = read_flac_tags(flac.read_bytes())
    assert flac_tags["syncedlyrics"].startswith("[00:19.300]")
    assert len(flac_tags["lyrics"].splitlines()) == 12
    loudness = measure_wav_loudness(wav.read_bytes())
    assert loudness.integrated_lufs == pytest.approx(-14.0, abs=0.15)
    assert loudness.true_peak_dbtp <= -0.9
    parsed_flac = FLAC(flac)
    assert parsed_flac.info.channels == 2
    assert parsed_flac.info.sample_rate == 48_000
    from UnityPy.export import AudioClipConverter

    assert AudioClipConverter.pyfmodex is None
