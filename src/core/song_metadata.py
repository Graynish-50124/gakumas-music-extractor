from __future__ import annotations

import re
import unicodedata
from dataclasses import fields, replace
from typing import Any, Mapping

from .models import KIND_GENERAL, KIND_LIVE, SINGING_VOCAL, SongGroup, SongMetadata


_TRAILING_AUDIO_VARIANT_RE = re.compile(
    r"\s*[\[［](?:instrumental|インスト(?:ゥルメンタル)?|off\s*vocal)[\]］]\s*$",
    re.IGNORECASE,
)

EXPORT_ALBUM_ARTIST = "学園アイドルマスター"


def export_artist(group: SongGroup, characters: Mapping[str, str]) -> str:
    """Resolve the same performer label used by tags, file names, and the GUI."""

    character_id = group.character_id
    if not character_id:
        return "共通"
    if direct := characters.get(character_id):
        return direct
    if len(character_id) % 4 == 0:
        members = [character_id[index : index + 4] for index in range(0, len(character_id), 4)]
        names = [characters.get(member) for member in members]
        if all(names):
            return "・".join(str(name) for name in names)
    return character_id


def export_title(group: SongGroup) -> str:
    """Use the game title, with explicit recording-variant tags only."""

    labels = []
    if group.data_type == KIND_LIVE:
        labels.append("ライブ")
    if group.is_short_version:
        labels.append("短縮")
    suffix = f"[{'・'.join(labels)}]" if labels else ""
    return f"{group.title or group.internal_id}{suffix}"


def export_album(group: SongGroup, artist: str) -> str:
    """Group exports by performer, while keeping live recordings separate."""

    suffix = "[ライブ]" if group.data_type == KIND_LIVE else ""
    return f"{artist.strip() or '共通'}{suffix}"


def export_metadata(
    group: SongGroup,
    include_credits: bool = True,
    *,
    artist: str,
) -> SongMetadata:
    """Build output tags without changing the official reference catalog."""

    return replace(
        group.metadata if include_credits else SongMetadata(),
        track_title=export_title(group),
        album=export_album(group, artist),
        album_artist=EXPORT_ALBUM_ARTIST,
        release_date="",
        track_number="",
        disc_number="",
    )


def metadata_key(value: str) -> str:
    value = unicodedata.normalize("NFKC", str(value)).strip()
    value = value.replace("〜", "~").replace("～", "~")
    value = re.sub(r"\s+", " ", value)
    value = re.sub(r"\s*([\[\]()])\s*", r"\1", value)
    if value.startswith("「") and value.endswith("」"):
        value = value[1:-1].strip()
    # The game master uses a reading aid while the official label title is 「初」.
    if value == "初(はじめ)":
        value = "初"
    return value.casefold()


def base_title_key(value: str) -> str:
    return _TRAILING_AUDIO_VARIANT_RE.sub("", metadata_key(value)).strip()


def song_metadata_from_mapping(value: Mapping[str, Any]) -> SongMetadata:
    allowed = {item.name for item in fields(SongMetadata)}
    normalized: dict[str, str] = {}
    for key, item in value.items():
        if key not in allowed or item is None:
            continue
        if isinstance(item, list):
            text = " / ".join(str(part).strip() for part in item if str(part).strip())
        else:
            text = str(item).strip()
        if text:
            normalized[key] = text
    return SongMetadata(**normalized)


def merge_song_metadata(base: SongMetadata, override: SongMetadata) -> SongMetadata:
    updates = {
        item.name: value
        for item in fields(SongMetadata)
        if (value := getattr(override, item.name))
    }
    return replace(base, **updates) if updates else base


def credit_metadata(metadata: SongMetadata) -> SongMetadata:
    """Keep authorship facts while dropping release-specific recording data."""

    return SongMetadata(
        lyricist=metadata.lyricist,
        composer=metadata.composer,
        arranger=metadata.arranger,
        copyright=metadata.copyright,
        credit_source_url=metadata.credit_source_url or metadata.source_url,
        verified_at=metadata.verified_at,
    )


def parse_metadata_document(value: Any) -> dict[str, SongMetadata]:
    if not isinstance(value, dict):
        return {}
    songs = value.get("songs", value)
    if not isinstance(songs, dict):
        return {}
    result: dict[str, SongMetadata] = {}
    for key, item in songs.items():
        if str(key).startswith("_") or not isinstance(item, dict):
            continue
        parsed = song_metadata_from_mapping(item)
        if parsed.has_official_info:
            result[metadata_key(str(key))] = parsed
    return result


def resolve_song_metadata(
    catalog: Mapping[str, SongMetadata],
    group: SongGroup,
) -> SongMetadata:
    base = (
        catalog.get(base_title_key(group.title), SongMetadata())
        if group.title
        else SongMetadata()
    )
    exact_candidates = [
        group.key,
        group.base_name,
    ]
    # Commercial Solo Ver. metadata describes the normal character-specific
    # game recording, not a separately mixed live-stage asset.
    if group.data_type != KIND_LIVE:
        exact_candidates.extend(
            (
                f"{group.internal_id}/{group.character_id}",
                group.internal_id,
            )
        )
    for candidate in exact_candidates:
        if candidate and (metadata := catalog.get(metadata_key(candidate))):
            return merge_song_metadata(credit_metadata(base), metadata)

    is_unreleased_solo = (
        group.data_type == KIND_GENERAL
        and group.singing == SINGING_VOCAL
        and group.character_id not in {"", "all", "cmmn"}
    )
    if is_unreleased_solo or group.data_type == KIND_LIVE:
        return credit_metadata(base)
    return base
