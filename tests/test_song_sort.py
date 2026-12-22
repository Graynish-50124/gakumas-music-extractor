from core.models import KIND_GENERAL, KIND_LIVE, SongGroup
from core.song_sort import SORT_OPTIONS, sort_groups


def group(key, title, character, kind=KIND_GENERAL, version=""):
    return SongGroup(key, key, character, kind, "", version, key, title=title)


def test_sort_orders_are_stable_and_do_not_mutate_input():
    groups = [group("z", "Ｚ", "b"), group("a", "A", "a"), group("l", "B", "a", KIND_LIVE, "normal-1")]
    assert [g.key for g in sort_groups(groups, "title", {})] == ["a", "l", "z"]
    assert [g.key for g in sort_groups(groups, "character", {"a": "あ", "b": "わ"})] == ["a", "l", "z"]
    assert [g.key for g in sort_groups(groups, "version", {})] == ["a", "z", "l"]
    assert [g.key for g in groups] == ["z", "a", "l"]
    for _, order in SORT_OPTIONS:
        assert {g.key for g in sort_groups(groups, order, {})} == {"z", "a", "l"}


def test_duration_and_seen_keep_unknown_last():
    groups = [group("a", "A", ""), group("b", "B", ""), group("c", "C", "")]
    durations = {"a": 120.0, "b": 60.0}
    seen = {"a": "2025-01-01", "b": "2026-01-01"}
    keys = lambda order: [g.key for g in sort_groups(groups, order, {}, durations, seen)]
    assert keys("duration_asc") == ["b", "a", "c"]
    assert keys("duration_desc") == ["a", "b", "c"]
    assert keys("seen_asc") == ["a", "b", "c"]
    assert keys("seen_desc") == ["b", "a", "c"]
