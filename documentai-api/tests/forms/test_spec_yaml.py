from typing import Any

import pytest

from documentai_api.forms.spec.loader import load_revision
from documentai_api.forms.spec.registry import _load_registry
from documentai_api.forms.spec.types import RevisionDefinition

HEAD = 'meta:\n  form_slug: demo\n  revision: "1"\n'


def _load(tmp_path: Any, body: str) -> RevisionDefinition:
    spec = tmp_path / "spec.yaml"
    spec.write_text(HEAD + body)
    return load_revision(spec)[1]


def test_fields_groups_repeats_and_yes_no(tmp_path):
    rev = _load(
        tmp_path,
        """\
sections:
  applicant:
    display_name: "applicant"
    page: 1
    fields:
      home_telephone: {label: "Home Telephone", description: "Description for Home Telephone", display_name: "Description for Home Telephone"}
      language:
        type: checkbox_group
        fields: {english: {label: "English", description: "Description for English", display_name: "Description for English"}, spanish: {label: "Spanish", description: "Description for Spanish", display_name: "Description for Spanish"}}
      pregnant:
        type: checkbox_yes_no
        label: "Pregnant?"
        description: "Description for Pregnant?"
        display_name: "Description for Pregnant?"
        _if_yes: {who: {label: "If yes, who?", description: "Description for If yes, who?", display_name: "Description for If yes, who?"}, due_date: {label: "Due Date", description: "Description for Due Date", display_name: "Description for Due Date"}}
      people:
        repeat: 2
        pages: [1, 2]
        fields:
          name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}
          flag: {type: checkbox_yes_no, label: "Flag?", yes: {label: "YES", description: "Description for YES", display_name: "Description for YES"}, no: {label: "NO", description: "Description for NO", display_name: "Description for NO"}}
""",
    )
    by_path = {m.path: m for m in rev.fields}
    paths = list(by_path)
    assert paths[:7] == [
        "applicant.home_telephone",
        "applicant.language.english",
        "applicant.language.spanish",
        "applicant.pregnant.yes_checkbox",
        "applicant.pregnant.no_checkbox",
        "applicant.pregnant.who",
        "applicant.pregnant.due_date",
    ]
    assert set(paths[7:]) == {
        f"applicant.people.{i}.{field}"
        for i in range(2)
        for field in ("name", "flag.yes_checkbox", "flag.no_checkbox")
    }
    assert by_path["applicant.language.english"].type == "checkbox"
    assert by_path["applicant.people.1.name"].page == 2
    assert by_path["applicant.people.0.flag.yes_checkbox"].label == "YES"
    assert by_path["applicant.pregnant.yes_checkbox"].group_label == "Pregnant?"
    assert rev.repeating_tables == {"applicant.people"}


def test_nested_repeat_each_and_groups_in_rows(tmp_path):
    rev = _load(
        tmp_path,
        """\
sections:
  care:
    display_name: "care"
    page: 4
    fields:
      providers:
        repeat: 2
        fields:
          name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}
          court:
            fields:
              paying: {type: checkbox_yes_no, label: "Paying?", description: "Description for Paying?", display_name: "Description for Paying?"}
          recipients:
            repeat: 2
            fields: {who: {label: "Who", description: "Description for Who", display_name: "Description for Who", acroform: "who_{n}_{m}"}}
  costs:
    display_name: "costs"
    fields:
      expense:
        each: [rent, water]
        fields: {amount: {label: "Amount", description: "Description for Amount", display_name: "Description for Amount"}}
""",
    )
    paths = {m.path for m in rev.fields}
    assert "care.providers.1.court.paying.yes_checkbox" in paths
    assert "care.providers.1.recipients.0.who" in paths
    assert rev.acroform_fields["who_2_1"] == "care.providers.1.recipients.0.who"
    assert {"costs.rent.amount", "costs.water.amount"} <= paths
    assert rev.repeating_tables == {"care.providers", "care.providers.recipients"}


def test_yes_and_no_stay_strings_not_booleans(tmp_path):
    rev = _load(
        tmp_path,
        """\
sections:
  s:
    display_name: "s"
    fields:
      q: {type: checkbox_yes_no, yes: {label: "YES", description: "Description for YES", display_name: "Description for YES"}, no: {label: "NO", description: "Description for NO", display_name: "Description for NO"}}
""",
    )
    assert [m.label for m in rev.fields] == ["YES", "NO"]


@pytest.mark.parametrize(
    ("field", "message"),
    [
        ("a: {label: Apt.}", "double-quoted"),
        ("a: {label: YES}", "double-quoted"),
        ("a: {label: 'single'}", "double-quoted"),
        ('a: {label: " padded "}', "leading/trailing"),
        ("a: {label: }", "non-empty"),
        ("a: {label: 5}", "non-empty"),
        ('a: "Name"', "inline mapping"),
        ("a: 5", "inline mapping"),
        ("a: {type: text}", "no label"),
    ],
)
def test_label_standard_is_enforced_with_a_line_number(tmp_path, field, message):
    with pytest.raises(ValueError, match=message) as err:
        _load(tmp_path, f"sections:\n  s:\n    display_name: s\n    fields:\n      {field}\n")
    assert "spec.yaml:7" in str(err.value) or "spec.yaml:8" in str(err.value)


def test_duplicate_keys_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="duplicate key 'a'"):
        _load(
            tmp_path,
            'sections:\n  s:\n    display_name: "s"\n    fields:\n      a: {label: "A", description: "Description for A", display_name: "Description for A"}\n      a: {label: "B", description: "Description for B", display_name: "Description for B"}\n',
        )


@pytest.mark.parametrize(
    ("body", "match"),
    [
        (
            'sections:\n  s:\n    display_name: "s"\n    bogus: 1\n    fields: {a: {label: "A", description: "Description for A", display_name: "Description for A"}}\n',
            "unknown key 'bogus'",
        ),
        (
            'sections:\n  s:\n    display_name: "s"\n    pages: [1]\n    fields: {a: {label: "A", description: "Description for A", display_name: "Description for A"}}\n',
            "pages needs repeat",
        ),
        (
            'sections:\n  s:\n    display_name: "s"\n    fields:\n      g:\n        fields:\n          t:\n            repeat: 2\n            fields: {a: {label: "A", description: "Description for A", display_name: "Description for A"}}\n',
            "repeat needs",
        ),
        (
            'sections:\n  s:\n    display_name: "s"\n    fields: {a: {label: "A", description: "Description for A", display_name: "Description for A"}}\nextra: 1\n',
            "unknown top-level key",
        ),
        (
            'sections:\n  s:\n    display_name: "s"\n    type: radio\n    fields: {a: {label: "A", description: "Description for A", display_name: "Description for A"}}\n',
            "type must be one of",
        ),
    ],
)
def test_structure_errors(tmp_path, body, match):
    with pytest.raises(ValueError, match=match):
        _load(tmp_path, body)


def test_registry_loads_yaml(tmp_path):
    folder = tmp_path / "demo" / "1"
    folder.mkdir(parents=True)
    (folder / "spec.yaml").write_text(
        HEAD
        + 'sections:\n  s:\n    display_name: "s"\n    fields: {from_yaml: {label: "Y", description: "Description for Y", display_name: "Description for Y"}}\n'
    )
    registry = _load_registry(tmp_path)
    assert [m.path for m in registry["demo"].revisions[0].fields] == ["s.from_yaml"]


def test_each_as_name_to_label_mapping_records_row_labels(tmp_path):
    rev = _load(
        tmp_path,
        """\
sections:
  costs:
    display_name: "costs"
    page: 5
    fields:
      expenses:
        each:
          rent: "Rent"
          water: "Water"
        fields:
          amount: { label: "Amount", description: "Description for Amount", display_name: "Description for Amount", format: money }
""",
    )
    assert {m.path: m.row_label for m in rev.fields} == {
        "costs.rent.amount": "Rent",
        "costs.water.amount": "Water",
    }
    assert rev.named_rows[0].rows == {"rent": "Rent", "water": "Water"}


def test_each_mapping_labels_must_be_double_quoted(tmp_path):
    body = 'sections:\n  costs:\n    display_name: "costs"\n    page: 5\n    fields:\n      e:\n        each:\n          rent: Rent\n        fields:\n          amount: {label: "Amount", description: "Description for Amount", display_name: "Description for Amount"}\n'
    with pytest.raises(ValueError, match="double-quoted"):
        _load(tmp_path, body)


def test_section_display_names_are_loaded(tmp_path):
    rev = _load(
        tmp_path,
        'sections:\n  s:\n    display_name: "Section S"\n    fields: {a: {label: "A", description: "D", display_name: "A name"}}\n',
    )
    assert rev.section_display_names == {"s": "Section S"}


@pytest.mark.parametrize(
    ("body", "message"),
    [
        (
            'sections:\n  s:\n    fields: {a: {label: "A", description: "D", display_name: "A"}}\n',
            "needs a display_name",
        ),
        (
            'sections:\n  s:\n    display_name: "S"\n    fields:\n      g:\n        display_name: "G"\n        fields: {a: {label: "A", description: "D", display_name: "A"}}\n',
            "belongs on a section",
        ),
    ],
)
def test_section_display_name_rules(tmp_path, body, message):
    with pytest.raises(ValueError, match=message):
        _load(tmp_path, body)


def test_form_fields_get_spec_display_names():
    from documentai_api.utils.field_labels import get_field_label, get_section_label

    path = "section_i_employer.employee_first_name"
    assert get_field_label("wh-380-f-6-2020", path) == "Employee first name"
    assert get_section_label("wh-380-f-6-2020", path) == "Section I: Employer"
    assert get_section_label("some-blueprint", "anything") is None
    # a job records the form id as its document class
    assert get_field_label("wh-380-f", path) == "Employee first name"
    assert get_section_label("wh-380-f", path) == "Section I: Employer"


def test_get_field_type_maps_input_and_format():
    from documentai_api.forms.spec.registry import get_field_type, get_registry

    rev = get_registry()["wh-380-f"].revisions[0]
    by_path = {f.path: f for f in rev.fields}
    checkbox = next(p for p, f in by_path.items() if f.type in ("checkbox", "radio"))
    date = next(p for p, f in by_path.items() if f.format == "date")
    text = next(p for p, f in by_path.items() if f.type == "text" and not f.format)
    assert get_field_type("wh-380-f", checkbox) == "boolean"
    assert get_field_type("wh-380-f", date) == "date"
    assert get_field_type("wh-380-f", text) == "string"
    assert get_field_type("wh-380-f", "nope") is None
    assert get_field_type("some-blueprint", date) is None
