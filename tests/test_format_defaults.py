from __future__ import annotations

import json

import pytest

from core.config import AppSettings, ConfigStore
from core.models import ExtractionOptions


def test_new_install_defaults_to_flac_only(tmp_path) -> None:
    settings = ConfigStore(tmp_path).load_settings()
    assert settings.default_flac and not settings.default_wav and not settings.default_awb
    options = ExtractionOptions(output_dir=tmp_path)
    assert options.save_flac and not options.save_wav and not options.save_awb


@pytest.mark.parametrize("awb", [False, True])
def test_legacy_wav_defaults_migrate_once(tmp_path, awb) -> None:
    store = ConfigStore(tmp_path)
    store.settings_path.write_text(json.dumps({
        "default_wav": True, "default_flac": False, "default_awb": awb,
        "folder_structure": ["artist"], "filter_types": ["ライブ"],
    }), encoding="utf-8")
    migrated = store.load_settings()
    assert migrated.default_flac and not migrated.default_wav and not migrated.default_awb
    assert migrated.folder_structure == ["artist"]
    assert migrated.filter_types == ["ライブ"]
    migrated.default_wav = True
    migrated.default_flac = False
    store.save_settings(migrated)
    reloaded = store.load_settings()
    assert reloaded.default_wav and not reloaded.default_flac


def test_custom_existing_formats_are_preserved(tmp_path) -> None:
    store = ConfigStore(tmp_path)
    store.settings_path.write_text(json.dumps({
        "default_wav": False, "default_flac": False, "default_mp3": True,
    }), encoding="utf-8")
    settings = store.load_settings()
    assert settings.default_mp3 and not settings.default_flac and not settings.default_wav


def test_current_explicit_wav_setting_is_not_overridden(tmp_path) -> None:
    store = ConfigStore(tmp_path)
    store.save_settings(AppSettings(default_wav=True, default_flac=False))
    assert store.load_settings().default_wav
    assert not store.load_settings().default_flac
