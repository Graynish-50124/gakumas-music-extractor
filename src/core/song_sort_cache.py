"""Local sort metadata; first seen means first scanned by this installation."""
from __future__ import annotations

import io
import json
import wave
import zipfile
from datetime import datetime, timezone
from pathlib import Path

from .models import AssetRef, SongGroup


class SongSortCache:
    def __init__(self, root: Path):
        self.path = root / "song_sort_cache.json"
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            self.first_seen = dict(data.get("first_seen", {}))
            self.durations = dict(data.get("durations", {}))
        except (OSError, ValueError, TypeError, AttributeError):
            self.first_seen = {}
            self.durations = {}

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix(".tmp")
        temporary.write_text(json.dumps({"first_seen": self.first_seen, "durations": self.durations},
                                        ensure_ascii=False), encoding="utf-8")
        temporary.replace(self.path)

    def record_seen(self, groups: list[SongGroup]) -> None:
        now = datetime.now(timezone.utc).isoformat()
        changed = False
        for group in groups:
            if group.key not in self.first_seen:
                self.first_seen[group.key] = now
                changed = True
        if changed:
            self.save()

    @staticmethod
    def asset_key(asset: AssetRef) -> str:
        return f"{asset.object_type}:{asset.object_id}:{asset.md5}:{asset.size}"

    @staticmethod
    def audio_asset(group: SongGroup) -> AssetRef | None:
        return next((group.assets[key] for key in ("AWB", "LIVE", "ACB", "MP3") if key in group.assets), None)

    def group_durations(self, groups: list[SongGroup]) -> dict[str, float]:
        return {
            group.key: self.durations[key]
            for group in groups
            if (asset := self.audio_asset(group)) is not None
            and (key := self.asset_key(asset)) in self.durations
            and isinstance(self.durations[key], (float, int))
        }


def wav_duration(data: bytes) -> float:
    if data.startswith(b"PK"):
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return sum(wav_duration(archive.read(name)) for name in archive.namelist()
                       if name.lower().endswith(".wav"))
    with wave.open(io.BytesIO(data), "rb") as audio:
        return audio.getnframes() / audio.getframerate()
