from typing import Any

import pytest

from documentai_api.utils.form_output import (
    collapse_raw,
    confidence_scores,
    parse_path,
    prune_rows,
    raw_store,
)


@pytest.mark.parametrize(
    ("path", "section", "levels", "field"),
    [
        ("sec.name", "sec", (), "name"),
        ("sec.grp.yes", "sec", (("grp", 0),), "yes"),
        ("sec.members.2.name", "sec", (("members", 2),), "name"),
        ("sec.providers.0.care.1.who", "sec", (("providers", 0), ("care", 1)), "who"),
        ("sec.t.1.addr.city", "sec", (("t", 1), ("addr", 0)), "city"),
        ("sec.t.1.a.b.city", "sec", (("t", 1), ("a", 0), ("b", 0)), "city"),
        (
            "sec.p.0.c.1.flag.yes",
            "sec",
            (("p", 0), ("c", 1), ("flag", 0)),
            "yes",
        ),
    ],
)
def test_parse_path_reads_levels_from_the_right(path, section, levels, field):
    p = parse_path(path)
    assert p is not None
    assert (p.section, p.levels, p.field) == (section, levels, field)


@pytest.mark.parametrize("path", ["name", "sec.a.b.c", "sec..x", "sec.t[0].x", "sec.0.x"])
def test_parse_path_rejects_malformed(path):
    assert parse_path(path) is None


def _collapse(
    paths: dict[str, str], repeating: set[str], invalid: set[str] | frozenset[str] = frozenset()
) -> tuple[Any, Any, Any]:
    raw: dict[Any, Any] = {}
    bad: set[Any] = set()
    for path, value in paths.items():
        p = parse_path(path)
        assert p is not None
        raw_store(raw, bad, p, value, path not in invalid)
    max_idx: dict[Any, Any] = {}
    for path in paths:
        p = parse_path(path)
        assert p is not None
        for depth, idx in enumerate(p.idx):
            key = (p.section, ".".join(p.chain[: depth + 1]))
            max_idx[key] = max(max_idx.get(key, 0), idx)
    sections, flat = collapse_raw(raw, max_idx, repeating)
    return sections, flat, bad


def test_repeating_table_is_a_list_inside_its_section():
    sections, flat, _ = _collapse(
        {"sec.members.0.name": "a", "sec.members.1.name": "b", "sec.agree": "yes"},
        {"sec.members"},
    )
    assert sections == {"sec": {"members": [{"name": "a"}, {"name": "b"}], "agree": "yes"}}
    assert flat == {
        "sec.members[0].name": "a",
        "sec.members[1].name": "b",
        "sec.agree": "yes",
    }


def test_nested_repeats_nest_inside_the_parent_row():
    sections, flat, _ = _collapse(
        {
            "sec.providers.0.name": "Sunny",
            "sec.providers.0.care.0.who": "Leo",
            "sec.providers.0.care.1.who": "Mia",
            "sec.providers.1.name": "Bright",
            "sec.providers.1.care.1.who": "Zed",
        },
        {"sec.providers", "sec.providers.care"},
    )
    assert sections == {
        "sec": {
            "providers": [
                {"name": "Sunny", "care": [{"who": "Leo"}, {"who": "Mia"}]},
                {"name": "Bright", "care": [{}, {"who": "Zed"}]},
            ]
        }
    }
    assert flat["sec.providers[1].care[1].who"] == "Zed"
    assert flat["sec.providers[0].name"] == "Sunny"


def test_invalid_nested_value_lowers_its_flat_key_confidence():
    path = "sec.providers.0.care.1.who"
    _, flat, invalid = _collapse({path: "x"}, {"sec.providers", "sec.providers.care"}, {path})
    scores = {k: v for d in confidence_scores(flat, invalid) for k, v in d.items()}
    assert scores == {"sec.providers[0].care[1].who": 0.5}


def test_group_inside_a_repeat_row_nests_in_the_row():
    sections, flat, _ = _collapse(
        {
            "sec.pol.0.name": "A",
            "sec.pol.0.addr.city": "Baltimore",
            "sec.pol.1.addr.city": "Towson",
        },
        {"sec.pol"},
    )
    assert sections == {
        "sec": {
            "pol": [
                {"name": "A", "addr": {"city": "Baltimore"}},
                {"addr": {"city": "Towson"}},
            ]
        }
    }
    assert flat["sec.pol[1].addr.city"] == "Towson"


def _raw(*rows: tuple[str, tuple[tuple[str, int], ...], dict[str, str]]) -> dict[str, Any]:
    raw: dict[str, Any] = {}
    for section, levels, fields in rows:
        raw.setdefault(section, {}).setdefault(levels, {}).update(fields)
    return raw


def test_prune_rows_drops_rows_without_key_and_renumbers():
    raw = _raw(
        ("sec", (("t", 0),), {"name": "A", "age": "1"}),
        ("sec", (("t", 1),), {"age": "2"}),  # no name: removed
        ("sec", (("t", 2),), {"name": "C"}),
    )
    max_idx = {("sec", "t"): 3}
    pruned, _, _ = prune_rows(raw, set(), set(), max_idx, {"sec.t": "name"})
    sections, flat = collapse_raw(pruned, max_idx, {"sec.t"})
    assert sections == {"sec": {"t": [{"name": "A", "age": "1"}, {"name": "C"}]}}
    assert "sec.t[1].name" in flat
    assert "sec.t[2].name" not in flat


def test_prune_rows_removes_nested_rows_of_a_removed_parent():
    raw = _raw(
        ("sec", (("p", 0),), {"name": "Prov"}),
        ("sec", (("p", 0), ("r", 0)), {"name": "R0"}),
        ("sec", (("p", 0), ("r", 1)), {"cost": "5"}),  # no name: removed
        ("sec", (("p", 1), ("r", 0)), {"name": "Orphan"}),  # provider 1 has no name: removed
    )
    keys = {"sec.p": "name", "sec.p.r": "name"}
    pruned, _, _ = prune_rows(raw, set(), set(), {}, keys)
    sections, _ = collapse_raw(pruned, {}, {"sec.p", "sec.p.r"})
    assert sections == {"sec": {"p": [{"name": "Prov", "r": [{"name": "R0"}]}]}}


def test_prune_rows_remaps_invalid_and_nearby_to_new_numbers():
    raw = _raw(
        ("sec", (("t", 0),), {"name": "A"}),
        ("sec", (("t", 1),), {"age": "x"}),
        ("sec", (("t", 2),), {"name": "C", "age": "y"}),
    )
    invalid: set[tuple[str, tuple[tuple[str, int], ...], str]] = {
        ("sec", (("t", 2),), "age"),
        ("sec", (("t", 1),), "age"),
    }
    pruned, new_invalid, _ = prune_rows(raw, invalid, set(), {}, {"sec.t": "name"})
    assert new_invalid == {("sec", (("t", 1),), "age")}
    assert pruned["sec"][(("t", 1),)] == {"name": "C", "age": "y"}


def test_prune_rows_without_keys_changes_nothing():
    raw = _raw(("sec", (("t", 0),), {"age": "1"}))
    assert prune_rows(raw, set(), set(), {}, {})[0] is raw
