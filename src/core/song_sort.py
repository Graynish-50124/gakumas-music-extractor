"""Stable ordering for the filtered song list (no asset decoding required)."""
from __future__ import annotations

import unicodedata
from collections.abc import Iterable, Mapping

from .models import KIND_LIVE, MUSIC_KINDS, SongGroup

SORT_OPTIONS = (
    ("曲名順", "title"),
    ("キャラクター名順", "character"),
    ("種類順", "kind"),
    ("通常版・ライブ版順", "version"),
    ("曲の長さ：短い順", "duration_asc"),
    ("曲の長さ：長い順", "duration_desc"),
    ("初回検出：新しい順", "seen_desc"),
    ("初回検出：古い順", "seen_asc"),
    ("元ファイル名順", "filename"),
)


def _text(value: str) -> str:
    return unicodedata.normalize("NFKC", value).casefold()


def sort_groups(
    groups: Iterable[SongGroup], order: str, characters: Mapping[str, str],
    durations: Mapping[str, float] | None = None,
    first_seen: Mapping[str, str] | None = None,
    title_key=None,
) -> list[SongGroup]:
    """Use a stable key, keeping unknown names after known names."""
    kinds = {kind: index for index, kind in enumerate(MUSIC_KINDS)}
    durations = durations or {}
    first_seen = first_seen or {}
    text_key = title_key or _text

    def key(group: SongGroup) -> tuple:
        title = text_key(group.title or group.internal_id)
        character = characters.get(group.character_id, "")
        filename = min((asset.name for asset in group.assets.values()), default=group.base_name)
        primary = {
            "title": (not bool(group.title), title),
            "character": (not bool(character), text_key(character or group.character_id)),
            "kind": (kinds.get(group.data_type, len(kinds)),),
            "version": (group.data_type == KIND_LIVE, group.is_short_version),
            "filename": (_text(filename),),
            "duration_asc": (group.key not in durations, durations.get(group.key, 0)),
            "duration_desc": (group.key not in durations, -durations.get(group.key, 0)),
            "seen_asc": (group.key not in first_seen, first_seen.get(group.key, "")),
            "seen_desc": (group.key not in first_seen, _reverse_text(first_seen.get(group.key, ""))),
        }.get(order, (not bool(group.title), title))
        return (*primary, title, _text(group.key))

    return sorted(groups, key=key)


def _reverse_text(value: str) -> tuple[int, ...]:
    return tuple(-ord(character) for character in value)
