from __future__ import annotations

import math
import struct
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

import UnityPy

from GkmasObjectManager.const import UNITY_SIGNATURE
from GkmasObjectManager.object.deobfuscate import GkmasAssetBundleDeobfuscator

from .models import AssetRef


class LyricsExtractionError(RuntimeError):
    pass


@dataclass(frozen=True)
class SyncedLyricLine:
    text: str
    start_ms: int
    end_ms: int


@dataclass(frozen=True)
class SyncedLyrics:
    lines: tuple[SyncedLyricLine, ...]
    source: str = ""

    @property
    def plain_text(self) -> str:
        return "\n".join(line.text for line in self.lines)

    @property
    def lrc_text(self) -> str:
        return "\n".join(
            f"{_lrc_timestamp(line.start_ms)}{line.text.replace(chr(10), ' / ')}"
            for line in self.lines
        )


def _lrc_timestamp(milliseconds: int) -> str:
    minutes, remainder = divmod(milliseconds, 60_000)
    seconds, millis = divmod(remainder, 1_000)
    return f"[{minutes:02d}:{seconds:02d}.{millis:03d}]"


def parse_subtitle_records(
    records: Iterable[Mapping[str, Any]], *, source: str = ""
) -> SyncedLyrics:
    """Strictly convert game SRTSubtitle records to millisecond timestamps."""

    lines: list[SyncedLyricLine] = []
    previous_start = -1
    for record in records:
        text = str(record.get("text", "")).replace("\r\n", "\n").replace("\r", "\n").strip()
        try:
            start = float(record["from"])
            end = float(record["to"])
        except (KeyError, TypeError, ValueError) as exc:
            raise LyricsExtractionError("同期歌詞の時刻フィールドを確認できません") from exc
        if not text:
            raise LyricsExtractionError("同期歌詞に空の行があります")
        if not math.isfinite(start) or not math.isfinite(end) or start < 0 or end < start:
            raise LyricsExtractionError("同期歌詞の時刻が不正です")
        start_ms = round(start * 1_000)
        end_ms = round(end * 1_000)
        if start_ms < previous_start:
            raise LyricsExtractionError("同期歌詞の時刻順が不正です")
        previous_start = start_ms
        lines.append(SyncedLyricLine(text=text, start_ms=start_ms, end_ms=end_ms))
    if not lines:
        raise LyricsExtractionError("同期歌詞が空です")
    return SyncedLyrics(lines=tuple(lines), source=source)


def _script_classes(environment: Any) -> dict[int, str]:
    result: dict[int, str] = {}
    for reader in environment.objects:
        if getattr(getattr(reader, "type", None), "name", "") != "MonoScript":
            continue
        try:
            script = reader.read()
            result[int(reader.path_id)] = str(getattr(script, "m_ClassName", ""))
        except Exception:
            continue
    return result


def _mono_script_path_id(reader: Any) -> int | None:
    """Read the m_Script PPtr path ID from Unity's MonoBehaviour header."""

    try:
        raw = bytes(reader.get_raw_data())
    except Exception:
        return None
    if len(raw) < 28:
        return None
    return int.from_bytes(raw[20:28], "little", signed=True)


def _subtitle_records(environment: Any) -> list[Mapping[str, Any]]:
    scripts = _script_classes(environment)
    candidates: list[list[Mapping[str, Any]]] = []
    for reader in environment.objects:
        if getattr(getattr(reader, "type", None), "name", "") != "MonoBehaviour":
            continue
        script_name = scripts.get(_mono_script_path_id(reader) or 0, "")
        if script_name and script_name != "SRTSubtitle":
            continue
        try:
            candidates.append(_read_srt_subtitle_raw(bytes(reader.get_raw_data())))
        except (LyricsExtractionError, UnicodeDecodeError, struct.error):
            continue
    if len(candidates) != 1:
        raise LyricsExtractionError(
            "SRTSubtitleを一意に特定できません"
            if candidates
            else "SRTSubtitleが見つかりません"
        )
    return candidates[0]


def _read_srt_subtitle_raw(raw: bytes) -> list[Mapping[str, Any]]:
    """Read the known SRTSubtitle layout without UnityPy's legacy text decoder.

    The PC assets store these strings as UTF-8.  UnityPy 1.10's generic
    typetree reader treats them as the current Windows code page, which loses
    Japanese characters, so the small explicit layout is parsed strictly here.
    Any layout change causes a safe opt-out instead of incorrect lyrics.
    """

    cursor = 28  # MonoBehaviour header through the m_Script PPtr.

    def read_string() -> str:
        nonlocal cursor
        if cursor + 4 > len(raw):
            raise LyricsExtractionError("同期歌詞文字列の長さを読み取れません")
        length = struct.unpack_from("<I", raw, cursor)[0]
        cursor += 4
        end = cursor + length
        if length > len(raw) or end > len(raw):
            raise LyricsExtractionError("同期歌詞文字列の境界が不正です")
        value = raw[cursor:end].decode("utf-8", errors="strict")
        cursor = (end + 3) & ~3
        return value

    name = read_string()
    # kllj-001 is shipped with the literal typo "srt_lvie_" in the game data.
    if not name.startswith(("srt_live_", "srt_lvie_")) or cursor + 4 > len(raw):
        raise LyricsExtractionError("ライブ字幕オブジェクト名を確認できません")
    count = struct.unpack_from("<I", raw, cursor)[0]
    cursor += 4
    if count < 1 or count > 10_000:
        raise LyricsExtractionError("同期歌詞の行数が不正です")
    records: list[Mapping[str, Any]] = []
    for _ in range(count):
        if cursor + 16 > len(raw):
            raise LyricsExtractionError("同期歌詞レコードの境界が不正です")
        index, length, start, end = struct.unpack_from("<Ifff", raw, cursor)
        cursor += 16
        text = read_string()
        records.append(
            {"index": index, "length": length, "from": start, "to": end, "text": text}
        )
    if cursor != len(raw):
        raise LyricsExtractionError("同期歌詞オブジェクトに未知のデータがあります")
    return records


def extract_synced_lyrics(asset: AssetRef, raw: bytes) -> SyncedLyrics:
    """Extract only the explicit SRTSubtitle timeline bundled by the game."""

    prepared = raw
    try:
        if not prepared.startswith(UNITY_SIGNATURE):
            prepared = GkmasAssetBundleDeobfuscator(
                asset.source_object._deobf_key
            ).process(prepared)
        if not prepared.startswith(UNITY_SIGNATURE):
            raise LyricsExtractionError("歌詞タイムラインAssetBundleの復号に失敗しました")
        environment = UnityPy.load(prepared)
        return parse_subtitle_records(_subtitle_records(environment), source=asset.name)
    except LyricsExtractionError:
        raise
    except Exception as exc:
        raise LyricsExtractionError(f"歌詞タイムラインの解析に失敗しました: {exc}") from exc
