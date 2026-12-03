"""Tests for spec YAML expansion and revision loading (forms/spec/spec_loader.py)."""

from __future__ import annotations

import pathlib
import tempfile

import pytest

from documentai_api.forms.spec.types import RevisionDefinition


def _load_spec(yaml_body: str) -> RevisionDefinition:
    """Load a RevisionDefinition from a YAML sections: body (meta is prepended)."""
    from documentai_api.forms.spec.loader import load_revision
    from documentai_api.forms.spec.parser import load_spec_parser

    text = 'meta:\n  form_slug: "x"\n  revision: "1"\n' + yaml_body
    load_spec_parser(text, "test/spec.yaml")
    with tempfile.TemporaryDirectory() as d:
        spec = pathlib.Path(d) / "spec.yaml"
        spec.write_text(text)
        return load_revision(spec)[1]


def test_match_revision_invalid_footer_position_raises(tmp_path):
    from documentai_api.forms.spec.loader import load_revision

    spec = tmp_path / "spec.yaml"
    spec.write_text(
        'meta:\n  form_slug: x\n  revision: "1"\n  footer: "X 1"\n  footer_position: middle\nsections: {}\n'
    )
    with pytest.raises(ValueError, match="footer_position"):
        load_revision(spec)


def test_match_revision_missing_footer_position_raises(tmp_path):
    from documentai_api.forms.spec.loader import load_revision

    spec = tmp_path / "spec.yaml"
    spec.write_text('meta:\n  form_slug: x\n  revision: "1"\n  footer: "X 1"\nsections: {}\n')
    with pytest.raises(ValueError, match="footer_position"):
        load_revision(spec)


def test_repeat_header_expands_rows():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        "      people:\n        repeat: 3\n        pages: [1, 2, 2]\n        fields:\n"
        '          name: {label: "Name", description: "Description for Name", display_name: "Description for Name", acroform: "name_{n}"}\n'
        '          age: {label: "Age", description: "Description for Age", display_name: "Description for Age"}\n',
    )
    assert {m.path for m in rev.fields} == {
        f"sec.people.{i}.{f}" for f in ("name", "age") for i in range(3)
    }
    assert rev.acroform_fields == {f"name_{i + 1}": f"sec.people.{i}.name" for i in range(3)}
    assert rev.repeating_tables == {"sec.people"}


def test_nested_repeat_expands_parent_and_child_rows():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        "      prov:\n        repeat: 2\n        fields:\n"
        '          name: {label: "N", description: "Description for N", display_name: "Description for N", acroform: "name_{n}"}\n'
        "          care:\n            repeat: 2\n            pages: [1, 2]\n            fields:\n"
        '              who: {label: "W", description: "Description for W", display_name: "Description for W", acroform: "who_{n}_{m}"}\n',
    )
    assert {m.path for m in rev.fields} == {
        "sec.prov.0.name",
        "sec.prov.1.name",
        "sec.prov.0.care.0.who",
        "sec.prov.0.care.1.who",
        "sec.prov.1.care.0.who",
        "sec.prov.1.care.1.who",
    }
    assert rev.acroform_fields["who_2_1"] == "sec.prov.1.care.0.who"
    assert rev.acroform_fields["who_1_2"] == "sec.prov.0.care.1.who"
    assert rev.repeating_tables == {"sec.prov", "sec.prov.care"}


@pytest.mark.parametrize(
    ("yaml_body", "match"),
    [
        (
            "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
            "      prov:\n        fields:\n"
            "          care:\n            repeat: 2\n            fields:\n"
            '              w: {label: "W", description: "Description for W", display_name: "Description for W"}\n',
            "needs",
        ),
        (
            "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
            "      p:\n        repeat: 2\n        fields:\n"
            '          a: {label: "A", description: "Description for A", display_name: "Description for A", acroform: "a_{n}"}\n'
            "          c:\n            repeat: 2\n            fields:\n"
            '              w: {label: "W", description: "Description for W", display_name: "Description for W", acroform: "w_{n}"}\n',
            r"\{m\}",
        ),
    ],
)
def test_nested_repeat_validation(yaml_body, match):
    with pytest.raises(ValueError, match=match):
        _load_spec(yaml_body)


def test_each_header_expands_named_groups():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        '      exp:\n        each: ["rent", "water"]\n        fields:\n'
        '          amount: {label: "Amount", description: "Description for Amount", display_name: "Description for Amount", acroform: "{name}_amt"}\n'
        '          paid: {label: "Paid", description: "Description for Paid", display_name: "Description for Paid", type: checkbox}\n'
        '      other: {label: "Other", description: "Description for Other", display_name: "Description for Other"}\n',
    )
    assert {m.path for m in rev.fields} == {
        "sec.rent.amount",
        "sec.water.amount",
        "sec.rent.paid",
        "sec.water.paid",
        "sec.other",
    }
    assert rev.acroform_fields == {
        "rent_amt": "sec.rent.amount",
        "water_amt": "sec.water.amount",
    }
    assert rev.repeating_tables == set()


@pytest.mark.parametrize(
    ("yaml_body", "match"),
    [
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      e:\n        each:\n        fields:\n          a: {label: "A", description: "Description for A", display_name: "Description for A"}\n',
            "names",
        ),
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      e:\n        each: ["a", "a"]\n        fields:\n          x: {label: "X", description: "Description for X", display_name: "Description for X"}\n',
            "unique",
        ),
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      e:\n        each: ["1a"]\n        fields:\n          x: {label: "X", description: "Description for X", display_name: "Description for X"}\n',
            "identifiers",
        ),
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      e:\n        each: ["a"]\n        fields:\n',
            "needs a fields",
        ),
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    each: ["a"]\n    fields:\n      x: {label: "X", description: "Description for X", display_name: "Description for X"}\n',
            "each sits directly in a section",
        ),
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      e:\n        each: ["a", "b"]\n        fields:\n          x: {label: "X", description: "Description for X", display_name: "Description for X", acroform: "x"}\n',
            r"\{name\}",
        ),
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      e:\n        each: ["a"]\n        fields:\n          x: {label: "X", description: "Description for X", display_name: "Description for X"}\n      a:\n        fields:\n          x: {label: "Y", description: "Description for Y", display_name: "Description for Y"}\n',
            "already exists",
        ),
    ],
)
def test_each_header_validation(yaml_body, match):
    with pytest.raises(ValueError, match=match):
        _load_spec(yaml_body)


def test_groups_nested_in_groups_inside_a_repeat_row():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        "      t:\n        repeat: 2\n        fields:\n"
        "          info:\n            fields:\n"
        '              who: {label: "Who", description: "Description for Who", display_name: "Description for Who"}\n'
        "              pay:\n                fields:\n"
        '                  how: {label: "How?", description: "Description for How?", display_name: "Description for How?", type: checkbox_yes_no}\n',
    )
    assert {m.path for m in rev.fields} == {
        "sec.t.0.info.who",
        "sec.t.1.info.who",
        "sec.t.0.info.pay.how.yes_checkbox",
        "sec.t.0.info.pay.how.no_checkbox",
        "sec.t.1.info.pay.how.yes_checkbox",
        "sec.t.1.info.pay.how.no_checkbox",
    }


def test_unparseable_path_is_warned_about_at_load(caplog):
    import logging

    with caplog.at_level(logging.WARNING):
        rev = _load_spec(
            "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
            '      a:\n        fields:\n          b:\n            fields:\n              c: {label: "Y", description: "Description for Y", display_name: "Description for Y"}\n',
        )
    assert "sec.a.b.c" in {m.path for m in rev.fields}
    assert any("sec.a.b.c" in r.getMessage() for r in caplog.records)


def test_group_inside_repeat_row_is_copied_to_every_row():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        "      pol:\n        repeat: 2\n        fields:\n"
        '          name: {label: "N", description: "Description for N", display_name: "Description for N"}\n'
        "          addr:\n            fields:\n"
        '              city: {label: "City", description: "Description for City", display_name: "Description for City", acroform: "city_{n}"}\n'
        "          mem:\n            repeat: 2\n            fields:\n"
        '              who: {label: "W", description: "Description for W", display_name: "Description for W", acroform: "who_{n}_{m}"}\n'
        "              flag:\n                fields:\n"
        '                  yes: {label: "Y", description: "Description for Y", display_name: "Description for Y", acroform: "y_{n}_{m}"}\n',
    )
    assert {m.path for m in rev.fields} == {
        "sec.pol.0.name",
        "sec.pol.1.name",
        "sec.pol.0.addr.city",
        "sec.pol.1.addr.city",
        "sec.pol.0.mem.0.who",
        "sec.pol.0.mem.1.who",
        "sec.pol.1.mem.0.who",
        "sec.pol.1.mem.1.who",
        "sec.pol.0.mem.0.flag.yes",
        "sec.pol.0.mem.1.flag.yes",
        "sec.pol.1.mem.0.flag.yes",
        "sec.pol.1.mem.1.flag.yes",
    }
    assert rev.acroform_fields["city_2"] == "sec.pol.1.addr.city"
    assert rev.acroform_fields["y_2_1"] == "sec.pol.1.mem.0.flag.yes"
    assert rev.repeating_tables == {"sec.pol", "sec.pol.mem"}


def test_fields_shorthand_expands_to_entries():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        "      addr:\n        page: 3\n        fields:\n"
        '          city: {label: "City", description: "Description for City", display_name: "Description for City"}\n'
        '          zip: {label: "Zip", description: "Description for Zip", display_name: "Description for Zip", validated: true, acroform: "zip"}\n',
    )
    by_path = {m.path: m for m in rev.fields}
    assert set(by_path) == {"sec.addr.city", "sec.addr.zip"}
    assert by_path["sec.addr.city"].label == "City"
    assert rev.acroform_fields == {"zip": "sec.addr.zip"}


def test_fields_shorthand_at_section_level():
    rev = _load_spec(
        'sections:\n  sec:\n    display_name: "sec"\n    page: 2\n    fields:\n      name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}\n'
    )
    assert [m.path for m in rev.fields] == ["sec.name"]


def test_fields_shorthand_allows_tagged_tables_per_prefix():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        '      a: {label: "A", description: "Description for A", display_name: "Description for A"}\n'
        '      other: {label: "O", description: "Description for O", display_name: "Description for O"}\n'
        '      b: {label: "B", description: "Description for B", display_name: "Description for B"}\n',
    )
    assert [m.path for m in rev.fields] == ["sec.a", "sec.other", "sec.b"]


def test_fields_checkbox_yes_no_type_expands_to_the_pair():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        '      name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}\n'
        '      bills: {label: "Unpaid bills?", description: "Description for Unpaid bills?", display_name: "Description for Unpaid bills?", type: checkbox_yes_no, validated: true, yes: {acroform: "bills_yes"}}\n'
        '      after: {label: "After", description: "Description for After", display_name: "Description for After"}\n',
    )
    assert [m.path for m in rev.fields] == [
        "sec.name",
        "sec.bills.yes_checkbox",
        "sec.bills.no_checkbox",
        "sec.after",
    ]
    assert {m.type for m in rev.fields if "bills" in m.path} == {"checkbox"}
    assert rev.acroform_fields == {"bills_yes": "sec.bills.yes_checkbox"}


def test_fields_default_type_checkbox_yes_no_applies_to_every_field():
    rev = _load_spec(
        'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    type: checkbox_yes_no\n    fields:\n      a: {label: "A?", description: "Description for A?", display_name: "Description for A?"}\n      b: {label: "B?", description: "Description for B?", display_name: "Description for B?"}\n',
    )
    assert [m.path for m in rev.fields] == [
        "sec.a.yes_checkbox",
        "sec.a.no_checkbox",
        "sec.b.yes_checkbox",
        "sec.b.no_checkbox",
    ]


def test_fields_checkbox_yes_no_inside_a_repeat_row():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        "      t:\n        repeat: 2\n        fields:\n"
        '          name: {label: "N", description: "Description for N", display_name: "Description for N"}\n'
        '          flag: {label: "Flag?", description: "Description for Flag?", display_name: "Description for Flag?", type: checkbox_yes_no}\n',
    )
    assert {m.path for m in rev.fields} == {
        "sec.t.0.name",
        "sec.t.1.name",
        "sec.t.0.flag.yes_checkbox",
        "sec.t.0.flag.no_checkbox",
        "sec.t.1.flag.yes_checkbox",
        "sec.t.1.flag.no_checkbox",
    }


def test_fields_checkbox_group_type_makes_every_field_a_checkbox():
    for spelling in ("checkbox_group", "checkbox"):
        rev = _load_spec(
            f"sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
            f"      benefits:\n        type: {spelling}\n        fields:\n"
            '          ssi: {label: "SSI", description: "Description for SSI", display_name: "Description for SSI"}\n'
            '          snap: {label: "SNAP", description: "Description for SNAP", display_name: "Description for SNAP"}\n',
        )
        assert [(m.path, m.type) for m in rev.fields] == [
            ("sec.benefits.ssi", "checkbox"),
            ("sec.benefits.snap", "checkbox"),
        ]


def test_fields_checkbox_group_on_a_single_field_rejected():
    with pytest.raises(ValueError, match="single field"):
        _load_spec(
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      x: {label: "X", description: "Description for X", display_name: "Description for X", type: checkbox_group}\n'
        )


def test_yes_no_follow_ups_become_fields_of_the_pair_group():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 2\n    fields:\n"
        '      pregnant: {label: "Pregnant?", description: "Description for Pregnant?", display_name: "Description for Pregnant?", type: checkbox_yes_no,\n'
        '        _if_yes: {who: {label: "If yes, who?", description: "Description for If yes, who?", display_name: "Description for If yes, who?"}, due: {label: "Due Date", description: "Description for Due Date", display_name: "Description for Due Date", format: date}}}\n',
    )
    by_path = {m.path: m for m in rev.fields}
    assert list(by_path) == [
        "sec.pregnant.yes_checkbox",
        "sec.pregnant.no_checkbox",
        "sec.pregnant.who",
        "sec.pregnant.due",
    ]
    assert by_path["sec.pregnant.due"].format == "date"
    assert by_path["sec.pregnant.who"].page == 2
    assert by_path["sec.pregnant.who"].type == "text"


def test_if_no_follow_up_shares_the_pair_group():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        '      q: {label: "Q?", description: "Description for Q?", display_name: "Description for Q?", type: checkbox_yes_no,\n'
        '        _if_yes: {who: {label: "Who?", description: "Description for Who?", display_name: "Description for Who?"}}, _if_no: {why: {label: "Why not?", description: "Description for Why not?", display_name: "Description for Why not?"}}}\n',
    )
    assert [m.path for m in rev.fields][2:] == ["sec.q.who", "sec.q.why"]


def test_follow_up_on_a_non_yes_no_field_rejected():
    with pytest.raises(ValueError, match="_if_yes only goes on"):
        _load_spec(
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      x: {label: "X", description: "Description for X", display_name: "Description for X", _if_yes: {a: {label: "A", description: "Description for A", display_name: "Description for A"}}}\n'
        )


def test_fields_checkbox_yes_no_bad_override_rejected():
    with pytest.raises(ValueError, match="inline mappings"):
        _load_spec(
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      x: {label: "X", description: "Description for X", display_name: "Description for X", type: checkbox_yes_no, yes: "no"}\n',
        )


def test_fields_shorthand_feeds_each_and_repeat():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        '      t:\n        repeat: 2\n        fields:\n          a: {label: "A", description: "Description for A", display_name: "Description for A"}\n'
        '      e:\n        each: ["x", "y"]\n        fields:\n          b: {label: "B", description: "Description for B", display_name: "Description for B"}\n',
    )
    assert {m.path for m in rev.fields} == {"sec.t.0.a", "sec.t.1.a", "sec.x.b", "sec.y.b"}


@pytest.mark.parametrize(
    ("yaml_body", "match"),
    [
        (
            "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n      g:\n        fields:\n",
            "needs a fields",
        ),
        (
            "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n      g:\n        fields:\n          a: 3\n",
            "inline mapping",
        ),
        (
            "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n      g:\n        fields:\n"
            '          a: {label: "A", description: "Description for A", display_name: "Description for A"}\n          a: {label: "B", description: "Description for B", display_name: "Description for B"}\n',
            "duplicate",
        ),
    ],
)
def test_fields_shorthand_validation(yaml_body, match):
    with pytest.raises(ValueError, match=match):
        _load_spec(yaml_body)


def test_repeat_header_sets_page_per_row():
    from documentai_api.forms.spec.expander import _expand_repeats

    data = {
        "sec.t._repeat": {"instances": 2, "pages": [1, 2]},
        "sec.t.name": {"label": "Name", "page": 9},
    }
    result = _expand_repeats("x", data)
    assert [result.fields[f"sec.t.{i}.name"]["page"] for i in range(2)] == [1, 2]


def test_repeat_header_one_row_is_still_a_table():
    rev = _load_spec(
        'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      t:\n        repeat: 1\n        fields:\n          name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}\n'
    )
    assert [m.path for m in rev.fields] == ["sec.t.0.name"]
    assert "sec.t" in rev.repeating_tables


def test_repeat_header_leaves_other_fields_alone():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        '      agree: {label: "Agree", description: "Description for Agree", display_name: "Description for Agree"}\n'
        '      grp:\n        fields:\n          yes: {label: "Y", description: "Description for Y", display_name: "Description for Y"}\n'
        '      pay:\n        repeat: 2\n        fields:\n          who: {label: "Who", description: "Description for Who", display_name: "Description for Who"}\n'
        '      other:\n        repeat: 3\n        fields:\n          what: {label: "What", description: "Description for What", display_name: "Description for What"}\n',
    )
    assert {m.path for m in rev.fields} == {
        "sec.agree",
        "sec.grp.yes",
        "sec.pay.0.who",
        "sec.pay.1.who",
        "sec.other.0.what",
        "sec.other.1.what",
        "sec.other.2.what",
    }
    assert rev.repeating_tables == {"sec.pay", "sec.other"}


@pytest.mark.parametrize(
    ("yaml_body", "match"),
    [
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      t:\n        repeat: 0\n        fields:\n          a: {label: "A", description: "Description for A", display_name: "Description for A"}\n',
            "positive integer",
        ),
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      t:\n        repeat: 2\n        pages: [1]\n        fields:\n          a: {label: "A", description: "Description for A", display_name: "Description for A"}\n',
            "pages",
        ),
        (
            "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n      t:\n        repeat: 2\n        fields:\n",
            "needs a fields",
        ),
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    repeat: 2\n    fields:\n      a: {label: "A", description: "Description for A", display_name: "Description for A"}\n',
            "sits directly in a section",
        ),
        (
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      t:\n        repeat: 2\n        fields:\n          a: {label: "A", description: "Description for A", display_name: "Description for A", acroform: "a"}\n',
            r"\{n\}",
        ),
    ],
)
def test_repeat_header_validation(yaml_body, match):
    with pytest.raises(ValueError, match=match):
        _load_spec(yaml_body)


def test_remove_if_missing_key_must_name_a_field_of_the_repeat():
    with pytest.raises(ValueError, match="_remove_if_missing_key 'nope'"):
        _load_spec(
            "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
            "      t:\n        repeat: 2\n        _remove_if_missing_key: nope\n"
            '        fields:\n          name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}\n',
        )


def test_remove_if_missing_key_is_recorded_on_the_revision():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        "      t:\n        repeat: 2\n        _remove_if_missing_key: name\n"
        '        fields:\n          name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}\n',
    )
    assert rev.row_keys == {"sec.t": "name"}


def test_each_labels_register_named_rows():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        "      costs:\n"
        '        each: {rent: "Rent", tel: "Telephone"}\n'
        "        fields:\n"
        '          paid: {label: "Paid", description: "Description for Paid", display_name: "Description for Paid", type: checkbox, page: 1}\n'
        '          amount: {label: "Amount", description: "Description for Amount", display_name: "Description for Amount", page: 1, format: money}\n'
        '          who: {label: "Who Pays?", description: "Description for Who Pays?", display_name: "Description for Who Pays?", page: 1}\n',
    )
    (group,) = rev.named_rows
    assert group.rows == {"rent": "Rent", "tel": "Telephone"}
    assert group.fields["amount"] == ("Amount", "text")
    assert rev.textract_fields == {}


def test_textract_features_union_across_revisions():
    """FormDefinition.textract_features is the union of all its revisions' features."""
    import tempfile

    from documentai_api.forms.spec.registry import _load_registry

    with tempfile.TemporaryDirectory() as d:
        root = pathlib.Path(d)
        rev1 = root / "form-x" / "1" / "spec.yaml"
        rev2 = root / "form-x" / "2" / "spec.yaml"
        rev1.parent.mkdir(parents=True)
        rev2.parent.mkdir(parents=True)
        rev1.write_text(
            'meta:\n  form_slug: "form-x"\n  revision: "1"\n'
            '  textract_features: ["FORMS"]\nsections: {}\n'
        )
        rev2.write_text(
            'meta:\n  form_slug: "form-x"\n  revision: "2"\n'
            '  textract_features: ["FORMS", "TABLES"]\nsections: {}\n'
        )
        registry = _load_registry(root)

    assert sorted(registry["form-x"].form_textract_features) == ["FORMS", "TABLES"]


def test_textract_features_defaults_to_forms_and_tables_when_absent():
    """A spec with no textract_features gets the default [FORMS, TABLES]."""
    rev = _load_spec("sections: {}\n")
    assert sorted(rev.textract_features) == ["FORMS", "TABLES"]


def test_field_without_description_is_rejected():
    with pytest.raises(ValueError, match=r"sec\.name: missing required 'description'"):
        _load_spec(
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      name: {label: "Name"}\n'
        )


def test_bare_label_string_is_rejected():
    with pytest.raises(ValueError, match="a field is an inline mapping"):
        _load_spec(
            'sections:\n  sec:\n    display_name: "sec"\n    page: 1\n    fields:\n      name: "Name"\n'
        )


def test_description_is_kept_separately_from_label():
    rev = _load_spec(
        "sections:\n  sec:\n    display_name: sec\n    page: 1\n    fields:\n"
        '      name: {label: "Name:", description: "Applicant full name", display_name: "Applicant full name"}\n'
    )
    (field,) = rev.fields
    assert (field.label, field.description) == ("Name:", "Applicant full name")
