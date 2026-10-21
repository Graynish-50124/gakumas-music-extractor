from __future__ import annotations

import argparse
import io
import json
import os
import sys
import tempfile
import traceback
import wave
from collections import Counter
from pathlib import Path

from app_bootstrap import bundle_root, component_paths, configure_runtime


configure_runtime()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Gakumas Music Extractor")
    parser.add_argument("--scan-only", action="store_true", help="GUIを開かずPhase 1スキャンを実行")
    parser.add_argument("--manifest", help="手動octocacheevaiパス")
    parser.add_argument("--game-data-dir", help="学マスのoctoフォルダまたは親フォルダ")
    parser.add_argument("--online", action="store_true", help="オンラインPC版Manifestを使用")
    parser.add_argument("--limit", type=int, default=30, help="コンソール表示件数")
    parser.add_argument("--self-test", action="store_true", help="同梱ランタイムとコンポーネントを診断")
    parser.add_argument(
        "--acceptance-test",
        action="store_true",
        help="実データで指定曲のAWB/WAV/FLAC/ライブ抽出を診断",
    )
    parser.add_argument("--output", help="受け入れテストの出力先")
    parser.add_argument("--report", help="診断/スキャン結果をJSONファイルにも保存")
    return parser


def _emit_report(payload: dict, path: str | None) -> None:
    text = json.dumps(payload, ensure_ascii=False, indent=2)
    if sys.stdout:
        print(text)
    if path:
        Path(path).write_text(text, encoding="utf-8")


def run_self_test(report_path: str | None) -> int:
    result: dict[str, object] = {
        "python": sys.version,
        "frozen": bool(getattr(sys, "frozen", False)),
        "executable": sys.executable,
    }
    errors: list[str] = []
    try:
        import PySide6
        import GkmasObjectManager
        import cryptography
        import google.protobuf
        import mutagen

        result["PySide6"] = PySide6.__version__
        result["GkmasObjectManager"] = str(Path(GkmasObjectManager.__file__).resolve())
        result["cryptography"] = cryptography.__version__
        result["protobuf"] = google.protobuf.__version__
        result["mutagen"] = mutagen.version_string
    except Exception as exc:
        errors.append(f"Pythonモジュール: {exc}")

    try:
        from PySide6.QtWidgets import QApplication, QWidget

        app = QApplication.instance() or QApplication([])
        probe = QWidget()
        probe.setWindowTitle("Gakumas Music Extractor GUI self-test")
        probe.resize(320, 120)
        probe.show()
        app.processEvents()
        result["QtWidgets"] = {
            "ok": True,
            "platform": app.platformName(),
            "visible": probe.isVisible(),
        }
        probe.close()
        app.processEvents()
    except Exception as exc:
        errors.append(f"Qt GUI: {type(exc).__name__}: {exc}")

    paths = component_paths()
    result["components"] = {name: str(path) if path else None for name, path in paths.items()}
    for name, path in paths.items():
        if not path or not path.is_file():
            errors.append(f"{name} が見つかりません")
    bundled_fmod: list[str] = []
    if getattr(sys, "frozen", False):
        runtime_root = bundle_root()
        for path in runtime_root.rglob("*"):
            if not path.is_file():
                continue
            name = path.name.casefold()
            is_fmod_runtime = name == "fmod.dll" or (
                name.startswith("libfmod")
                and path.suffix.casefold() in {".so", ".dylib"}
            )
            if is_fmod_runtime:
                bundled_fmod.append(str(path.relative_to(runtime_root)))
    result["bundled_fmod_runtime_files"] = bundled_fmod
    if bundled_fmod:
        errors.append("配布物にFMODランタイムが含まれています")
    result["errors"] = errors
    result["ok"] = not errors
    _emit_report(result, report_path)
    return 0 if not errors else 2


def run_scan(args: argparse.Namespace) -> int:
    from core.config import ConfigStore
    from core.manifest import load_preferred_manifest
    from core.scanner import scan_music_assets

    store = ConfigStore()
    store.ensure_mapping_files()
    catalog_update = store.refresh_music_catalog(
        enabled=store.load_settings().online_catalog_updates
    )
    manifest, info = load_preferred_manifest(
        octo_root=args.game_data_dir or None,
        manifest_path=args.manifest or None,
        mode="online" if args.online else "local_preferred",
        online_fallback=False if args.manifest else True,
    )
    groups = scan_music_assets(
        manifest,
        store.load_mapping("song_names.json"),
        store.load_song_metadata(),
        store.load_mapping("song_jackets.json"),
    )
    kinds = Counter(group.data_type for group in groups)
    hrnm_018 = [
        group
        for group in groups
        if group.internal_id == "all-018" and group.character_id == "hrnm"
        and group.data_type != "ライブ"
    ]
    live_018 = [
        group
        for group in groups
        if group.internal_id == "all-010"
        and group.character_id == "hrnm"
        and group.data_type == "ライブ"
    ]
    payload = {
        "music_catalog_update": catalog_update,
        "source": info.source,
        "revision": info.revision,
        "updated_at": info.updated_at.isoformat() if info.updated_at else None,
        "manifest_path": str(info.manifest_path) if info.manifest_path else None,
        "object_count": info.object_count,
        "music_group_count": len(groups),
        "kinds": dict(kinds),
        "acceptance": {
            "all_018_hrnm": [
                {
                    "key": group.key,
                    "singing": group.singing,
                    "formats": sorted(group.assets),
                    "artwork": group.artwork.name if group.artwork else None,
                }
                for group in hrnm_018
            ],
            "live_true_001": any(group.version == "true-001" for group in live_018),
        },
        "sample": [
            {
                "id": group.internal_id,
                "title": group.title or None,
                "character": group.character_id,
                "type": group.data_type,
                "singing": group.singing,
                "version": group.version,
                "short_version": group.is_short_version,
                "formats": sorted(group.assets),
                "artwork": group.artwork.name if group.artwork else None,
                "composer": group.metadata.composer or None,
                "album": group.metadata.album or None,
            }
            for group in groups[: max(args.limit, 0)]
        ],
    }
    _emit_report(payload, args.report)
    accepted = bool(hrnm_018) and payload["acceptance"]["live_true_001"]
    return 0 if accepted else 3


def run_acceptance_test(args: argparse.Namespace) -> int:
    if not args.output:
        _emit_report({"ok": False, "errors": ["--output が必要です"]}, args.report)
        return 4

    from mutagen.flac import FLAC
    from mutagen.id3 import ID3
    from mutagen.wave import WAVE

    from core.audio import (
        measure_wav_loudness,
        read_flac_embedded_artwork,
        read_flac_tags,
        read_mp3_embedded_artwork,
        read_wav_embedded_artwork,
        read_wav_info_tags,
    )
    from core.config import ConfigStore
    from core.extractor import ExtractionEngine
    from core.manifest import load_preferred_manifest
    from core.models import KIND_BGM, KIND_LIVE, FOLDER_ALBUM, FOLDER_ARTIST, ExtractionOptions
    from core.scanner import scan_music_assets

    manifest, info = load_preferred_manifest(
        octo_root=args.game_data_dir or None,
        manifest_path=args.manifest or None,
        mode="local_preferred",
        online_fallback=False,
    )
    with tempfile.TemporaryDirectory(prefix="GakumasMusicExtractor-acceptance-") as config_dir:
        store = ConfigStore(Path(config_dir))
        store.ensure_mapping_files()
        catalog_update = store.refresh_music_catalog(enabled=True)
        groups = scan_music_assets(
            manifest,
            store.load_mapping("song_names.json"),
            store.load_song_metadata(),
            store.load_mapping("song_jackets.json"),
        )
    general = next(
        group
        for group in groups
        if group.internal_id == "all-010"
        and group.character_id == "hrnm"
        and group.data_type == "通常楽曲"
        and group.singing == "歌入り"
    )
    live = next(
        group
        for group in groups
        if group.internal_id == "all-010"
        and group.character_id == "hrnm"
        and group.data_type == "ライブ"
        and group.version == "true-001"
    )
    character_live = next(
        group
        for group in groups
        if group.internal_id == "amao-001"
        and group.data_type == KIND_LIVE
        and group.version == "true-001"
    )
    unit_live = next(
        group
        for group in groups
        if group.internal_id == "unit-001"
        and group.data_type == KIND_LIVE
        and group.version == "true-001"
    )
    output = Path(args.output).expanduser().resolve()
    engine = ExtractionEngine(info.octo_root, {"hrnm": "姫崎莉波"})
    written = engine.extract(
        [general],
        groups,
        ExtractionOptions(
            output_dir=output,
            save_wav=True,
            save_flac=True,
            save_awb=True,
            save_mp3=True,
            save_acb=False,
            save_artwork=True,
            include_live=True,
            folder_structure=[FOLDER_ARTIST, FOLDER_ALBUM],
        ),
    )
    general_tag_title = general.title
    live_tag_title = f"{live.title}[ライブ]"
    general_tag_album = "姫崎莉波"
    live_tag_album = "姫崎莉波[ライブ]"
    general_output = output / "姫崎莉波" / general_tag_album
    live_output = output / "姫崎莉波" / live_tag_album
    general_awb = general_output / f"{general.title}＿姫崎莉波.awb"
    general_wav = general_output / f"{general.title}＿姫崎莉波.wav"
    general_flac = general_output / f"{general.title}＿姫崎莉波.flac"
    general_mp3 = general_output / f"{general.title}＿姫崎莉波.mp3"
    live_wav = live_output / f"{live.title}＿姫崎莉波［ライブ］.wav"
    live_flac = live_output / f"{live.title}＿姫崎莉波［ライブ］.flac"
    general_artwork = general_output / f"{general.title}＿姫崎莉波.png"
    live_artwork = live_output / f"{live.title}＿姫崎莉波［ライブ］.png"
    general_wav_data = general_wav.read_bytes() if general_wav.exists() else b""
    general_flac_data = general_flac.read_bytes() if general_flac.exists() else b""
    general_mp3_data = general_mp3.read_bytes() if general_mp3.exists() else b""
    live_wav_data = live_wav.read_bytes() if live_wav.exists() else b""
    live_flac_data = live_flac.read_bytes() if live_flac.exists() else b""
    general_tags = read_wav_info_tags(general_wav_data) if general_wav_data else {}
    live_tags = read_wav_info_tags(live_wav_data) if live_wav_data else {}
    general_flac_tags = read_flac_tags(general_flac_data) if general_flac_data else {}
    live_flac_tags = read_flac_tags(live_flac_data) if live_flac_data else {}
    general_embedded_artwork = (
        read_wav_embedded_artwork(general_wav_data) if general_wav_data else None
    )
    live_embedded_artwork = (
        read_wav_embedded_artwork(live_wav_data) if live_wav_data else None
    )
    general_artwork_data = general_artwork.read_bytes() if general_artwork.exists() else b""
    live_artwork_data = live_artwork.read_bytes() if live_artwork.exists() else b""
    general_mp3_tags = ID3(general_mp3) if general_mp3.exists() else None
    general_flac_file = FLAC(general_flac) if general_flac.exists() else None
    live_flac_file = FLAC(live_flac) if live_flac.exists() else None
    general_wav_id3 = WAVE(general_wav).tags if general_wav.exists() else None
    live_wav_id3 = WAVE(live_wav).tags if live_wav.exists() else None
    live_synced = live_wav_id3.getall("SYLT") if live_wav_id3 is not None else []
    with wave.open(io.BytesIO(general_wav_data)) as stream:
        general_wav_pcm = (stream.getframerate(), stream.getnchannels(), stream.getnframes())
    with wave.open(io.BytesIO(live_wav_data)) as stream:
        live_wav_pcm = (stream.getframerate(), stream.getnchannels(), stream.getnframes())
    general_loudness = measure_wav_loudness(general_wav_data)
    live_loudness = measure_wav_loudness(live_wav_data)
    live_only_dir = output / "live-only"
    live_only_written = engine.extract(
        [live], groups,
        ExtractionOptions(output_dir=live_only_dir, include_live=True, normalize_loudness=False),
    )
    checks = {
        "live_only_default_flac_no_general": (
            live_only_written == [live_only_dir / f"{live.title}＿姫崎莉波［ライブ］.flac"]
            and len(list(live_only_dir.iterdir())) == 1
        ),
        "all_music_titles_valid": all(
            group.title for group in groups if group.data_type != KIND_BGM
        ),
        "character_live_exact_artwork": (
            character_live.artwork is not None
            and character_live.artwork.name
            == "img_general_music_jacket_char-amao-001.png"
        ),
        "unit_live_title_and_artwork": (
            unit_live.title == "雨上がりのアイリス"
            and unit_live.artwork is not None
            and unit_live.artwork.name
            == "img_general_music_jacket_unit-reiris-001.png"
        ),
        "bgm_has_no_guessed_artwork": all(
            group.artwork is None for group in groups if group.data_type == KIND_BGM
        ),
        "metadata_folders": (
            general_output.is_dir()
            and live_output.is_dir()
            and all(path.is_relative_to(output / "姫崎莉波") for path in written)
        ),
        "general_awb": general_awb.exists() and general_awb.read_bytes()[:4] == b"AFS2",
        "general_wav": general_wav.exists() and general_wav.read_bytes()[:4] in {b"RIFF", b"RF64"},
        "general_flac": general_flac_data.startswith(b"fLaC"),
        "general_mp3": general_mp3_data.startswith(b"ID3"),
        "live_true_wav": live_wav.exists() and live_wav.read_bytes()[:4] in {b"RIFF", b"RF64"},
        "live_true_flac": live_flac_data.startswith(b"fLaC"),
        "general_wav_title": general_tags.get("INAM") == general_tag_title,
        "general_wav_artist": general_tags.get("IART") == "姫崎莉波",
        "general_wav_artist_cp932": (
            "姫崎莉波".encode("cp932") in general_wav_data
            and "姫崎莉波".encode("utf-8") not in general_wav_data
        ),
        "live_wav_title": live_tags.get("INAM") == live_tag_title,
        "live_wav_artist": live_tags.get("IART") == "姫崎莉波",
        "general_flac_title": general_flac_tags.get("title") == general_tag_title,
        "general_flac_artist": general_flac_tags.get("artist") == "姫崎莉波",
        "live_flac_title": live_flac_tags.get("title") == live_tag_title,
        "live_flac_artist": live_flac_tags.get("artist") == "姫崎莉波",
        "general_has_no_inferred_synced_lyrics": (
            general_wav_id3 is None
            or (
                not general_wav_id3.getall("SYLT")
                and "syncedlyrics" not in general_flac_tags
            )
        ),
        "live_wav_synced_lyrics": (
            len(live_synced) == 1
            and len(live_synced[0].text) == 12
            and live_synced[0].text[0][1] == 19_300
            and bool(live_wav_id3.getall("USLT"))
        ),
        "live_flac_synced_lyrics": (
            live_flac_tags.get("syncedlyrics", "").startswith("[00:19.300]")
            and len(live_flac_tags.get("lyrics", "").splitlines()) == 12
        ),
        "general_artwork_png": general_artwork_data.startswith(b"\x89PNG\r\n\x1a\n"),
        "live_artwork_png": live_artwork_data.startswith(b"\x89PNG\r\n\x1a\n"),
        "general_wav_embedded_artwork": general_embedded_artwork == general_artwork_data,
        "general_flac_embedded_artwork": (
            read_flac_embedded_artwork(general_flac_data) == general_artwork_data
        ),
        "general_mp3_embedded_artwork": (
            read_mp3_embedded_artwork(general_mp3_data) == general_artwork_data
        ),
        "live_wav_embedded_artwork": live_embedded_artwork == live_artwork_data,
        "live_flac_embedded_artwork": (
            read_flac_embedded_artwork(live_flac_data) == live_artwork_data
        ),
        "general_flac_pcm": (
            general_flac_file is not None
            and (
                general_flac_file.info.sample_rate,
                general_flac_file.info.channels,
                general_flac_file.info.total_samples,
            ) == general_wav_pcm
        ),
        "live_flac_pcm": (
            live_flac_file is not None
            and (
                live_flac_file.info.sample_rate,
                live_flac_file.info.channels,
                live_flac_file.info.total_samples,
            ) == live_wav_pcm
        ),
        "general_wav_loudness": (
            -14.15 <= general_loudness.integrated_lufs <= -13.85
            and general_loudness.true_peak_dbtp <= -0.9
        ),
        "live_wav_loudness": (
            -14.15 <= live_loudness.integrated_lufs <= -13.85
            and live_loudness.true_peak_dbtp <= -0.9
        ),
        "general_wav_artist_album": general_tags.get("IPRD") == general_tag_album,
        "live_wav_artist_album": live_tags.get("IPRD") == live_tag_album,
        "general_wav_official_composer": general_tags.get("IMUS") == general.metadata.composer,
        "general_mp3_artist_album": (
            general_mp3_tags is not None
            and str(general_mp3_tags.get("TALB", "")) == general_tag_album
        ),
        "general_mp3_export_tags": (
            general_mp3_tags is not None
            and str(general_mp3_tags.get("TIT2", "")) == general_tag_title
            and str(general_mp3_tags.get("TPE1", "")) == "姫崎莉波"
            and str(general_mp3_tags.get("TPE2", "")) == "学園アイドルマスター"
            and not any(general_mp3_tags.getall(key) for key in ("TRCK", "TPOS", "TDRC"))
        ),
        "general_flac_artist_album": (
            general_flac_tags.get("album") == general_tag_album
        ),
        "general_flac_official_composer": (
            general_flac_tags.get("composer") == general.metadata.composer
        ),
        "flac_albumartist_no_release_fields": all(
            tags.get("albumartist") == "学園アイドルマスター"
            and not {"tracknumber", "discnumber", "date"}.intersection(tags)
            for tags in (general_flac_tags, live_flac_tags)
        ),
        "wav_albumartist_no_release_fields": all(
            tags is not None
            and str(tags.get("TPE2", "")) == "学園アイドルマスター"
            and not any(tags.getall(key) for key in ("TRCK", "TPOS", "TDRC"))
            for tags in (general_wav_id3, live_wav_id3)
        ) and all(
            not {"ICRD", "ITRK"}.intersection(tags) for tags in (general_tags, live_tags)
        ),
        "live_flac_artist_album": (
            live_flac_tags.get("album") == live_tag_album
        ),
        "dynamic_catalog_agitato_title_and_jacket": any(
            group.internal_id == "all-019"
            and group.character_id == "kllj"
            and group.title == "Agitato"
            and group.artwork is not None
            and group.artwork.name == "img_general_music_jacket_all-kllj-019.png"
            for group in groups
        ),
    }
    payload = {
        "ok": all(checks.values()),
        "source": info.source,
        "revision": info.revision,
        "music_catalog_update": catalog_update,
        "checks": checks,
        "loudness": {
            "general_lufs": general_loudness.integrated_lufs,
            "general_true_peak_dbtp": general_loudness.true_peak_dbtp,
            "live_lufs": live_loudness.integrated_lufs,
            "live_true_peak_dbtp": live_loudness.true_peak_dbtp,
        },
        "written": [str(path) for path in written],
    }
    _emit_report(payload, args.report)
    return 0 if payload["ok"] else 5


def run_gui() -> int:
    from PySide6.QtWidgets import QApplication

    from core.config import ConfigStore
    from gui.main_window import MainWindow

    QApplication.setOrganizationName("Personal")
    QApplication.setApplicationName("GakumasMusicExtractor")
    app = QApplication(sys.argv)
    store = ConfigStore()
    settings = store.load_settings()
    window = MainWindow(settings, store)
    window.show()
    return app.exec()


def main() -> int:
    args = build_parser().parse_args()
    cli_mode = args.self_test or args.acceptance_test or args.scan_only
    if cli_mode:
        try:
            if args.self_test:
                return run_self_test(args.report)
            if args.acceptance_test:
                return run_acceptance_test(args)
            return run_scan(args)
        except Exception as exc:
            _emit_report(
                {
                    "ok": False,
                    "error": f"{type(exc).__name__}: {exc}",
                    "traceback": traceback.format_exc(),
                },
                args.report,
            )
            return 10
    return run_gui()


if __name__ == "__main__":
    raise SystemExit(main())
