from __future__ import annotations

import re
import unicodedata
from collections import defaultdict
from typing import Any

import yaml


MUSIC_MASTER_URL = (
    "https://raw.githubusercontent.com/vertesan/gakumasu-diff/main/Music.yaml"
)
GENERAL_ASSET_RE = re.compile(
    r"^sud_music_general_(?P<scope>[^-]+)-(?P<number>\d+)-"
    r"(?P<performer>[^_]+)_(?P<version>.+)$",
    re.IGNORECASE,
)
SAFE_JACKET_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,120}$")


def _clean_text(value: Any) -> str:
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFC", value).strip()
    if (
        not text
        or len(text) > 300
        or "\ufffd" in text
        or any(unicodedata.category(character) == "Cc" for character in text)
    ):
        return ""
    return text


def parse_music_master(raw: bytes) -> tuple[dict[str, str], dict[str, str]]:
    """Parse the game Music master into title and exact jacket-ID mappings."""

    document = yaml.safe_load(raw.decode("utf-8-sig"))
    if not isinstance(document, list) or not 1 <= len(document) <= 20_000:
        raise ValueError("Musicマスターの形式が想定と異なります")

    names: dict[str, str] = {}
    jackets: dict[str, str] = {}
    title_candidates: dict[str, set[str]] = defaultdict(set)
    jacket_candidates: dict[str, set[str]] = defaultdict(set)

    for record in document:
        if not isinstance(record, dict):
            continue
        asset_id = _clean_text(record.get("gameVersionAssetId"))
        title = _clean_text(record.get("displayTitle")) or _clean_text(record.get("title"))
        jacket_id = _clean_text(record.get("jacketAssetId"))
        if not asset_id or not title:
            continue

        names[asset_id] = title
        if jacket_id and SAFE_JACKET_ID_RE.fullmatch(jacket_id):
            jackets[asset_id] = jacket_id

        match = GENERAL_ASSET_RE.fullmatch(asset_id)
        if not match:
            continue
        data = match.groupdict()
        internal_id = f"{data['scope'].casefold()}-{data['number']}"
        version_parts = data["version"].casefold().split("-")
        if "inst" not in version_parts:
            performer = data["performer"].casefold()
            names[f"{internal_id}/{performer}"] = title
            title_candidates[internal_id].add(title)
            if jacket_id and SAFE_JACKET_ID_RE.fullmatch(jacket_id):
                jackets[f"{internal_id}/{performer}"] = jacket_id
                jacket_candidates[internal_id].add(jacket_id)

    # The shared live filename uses a generic performer segment. Add an ID-only
    # fallback only when every character recording has the same title or jacket.
    for internal_id, candidates in title_candidates.items():
        if len(candidates) == 1:
            names[internal_id] = next(iter(candidates))
    for internal_id, candidates in jacket_candidates.items():
        if len(candidates) == 1:
            jackets[internal_id] = next(iter(candidates))

    if len(names) < 100 or len(jackets) < 100:
        raise ValueError("Musicマスターから十分な曲名・ジャケット情報を確認できません")
    return names, jackets
