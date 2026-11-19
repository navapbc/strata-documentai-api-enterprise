from typing import Any

import pytest

from documentai_api.mappings.forms.registry import _load_registry
from documentai_api.mappings.forms.spec_loader import load_revision
from documentai_api.mappings.forms.types import RevisionDefinition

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
    page: 1
    fields:
      home_telephone: {label: "Home Telephone", description: "Description for Home Telephone"}
      language:
        type: checkbox_group
        fields: {english: {label: "English", description: "Description for English"}, spanish: {label: "Spanish", description: "Description for Spanish"}}
      pregnant:
        type: checkbox_yes_no
        label: "Pregnant?"
        description: "Description for Pregnant?"
        _if_yes: {who: {label: "If yes, who?", description: "Description for If yes, who?"}, due_date: {label: "Due Date", description: "Description for Due Date"}}
      people:
        repeat: 2
        pages: [1, 2]
        fields:
          name: {label: "Name", description: "Description for Name"}
          flag: {type: checkbox_yes_no, label: "Flag?", yes: {label: "YES", description: "Description for YES"}, no: {label: "NO", description: "Description for NO"}}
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
    page: 4
    fields:
      providers:
        repeat: 2
        fields:
          name: {label: "Name", description: "Description for Name"}
          court:
            fields:
              paying: {type: checkbox_yes_no, label: "Paying?", description: "Description for Paying?"}
          recipients:
            repeat: 2
            fields: {who: {label: "Who", description: "Description for Who", acroform: "who_{n}_{m}"}}
  costs:
    fields:
      expense:
        each: [rent, water]
        fields: {amount: {label: "Amount", description: "Description for Amount"}}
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
    fields:
      q: {type: checkbox_yes_no, yes: {label: "YES", description: "Description for YES"}, no: {label: "NO", description: "Description for NO"}}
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
        ('a: "Name"', "inline table"),
        ("a: 5", "inline table"),
        ("a: {type: text}", "no label"),
    ],
)
def test_label_standard_is_enforced_with_a_line_number(tmp_path, field, message):
    with pytest.raises(ValueError, match=message) as err:
        _load(tmp_path, f"sections:\n  s:\n    fields:\n      {field}\n")
    assert "spec.yaml:6" in str(err.value) or "spec.yaml:7" in str(err.value)


def test_duplicate_keys_are_rejected(tmp_path):
    with pytest.raises(ValueError, match="duplicate key 'a'"):
        _load(
            tmp_path,
            'sections:\n  s:\n    fields:\n      a: {label: "A", description: "Description for A"}\n      a: {label: "B", description: "Description for B"}\n',
        )


@pytest.mark.parametrize(
    ("body", "match"),
    [
        (
            'sections:\n  s:\n    bogus: 1\n    fields: {a: {label: "A", description: "Description for A"}}\n',
            "unknown key 'bogus'",
        ),
        (
            'sections:\n  s:\n    pages: [1]\n    fields: {a: {label: "A", description: "Description for A"}}\n',
            "pages needs repeat",
        ),
        (
            'sections:\n  s:\n    fields:\n      g:\n        fields:\n          t:\n            repeat: 2\n            fields: {a: {label: "A", description: "Description for A"}}\n',
            "repeat needs",
        ),
        (
            'sections:\n  s:\n    fields: {a: {label: "A", description: "Description for A"}}\nextra: 1\n',
            "unknown top-level key",
        ),
        (
            'sections:\n  s:\n    type: radio\n    fields: {a: {label: "A", description: "Description for A"}}\n',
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
        + 'sections:\n  s:\n    fields: {from_yaml: {label: "Y", description: "Description for Y"}}\n'
    )
    registry = _load_registry(tmp_path)
    assert [m.path for m in registry["demo"].revisions[0].fields] == ["s.from_yaml"]


def test_each_as_name_to_label_mapping_records_row_labels(tmp_path):
    rev = _load(
        tmp_path,
        """\
sections:
  costs:
    page: 5
    fields:
      expenses:
        each:
          rent: "Rent"
          water: "Water"
        fields:
          amount: { label: "Amount", description: "Description for Amount", format: money }
""",
    )
    assert {m.path: m.row_label for m in rev.fields} == {
        "costs.rent.amount": "Rent",
        "costs.water.amount": "Water",
    }
    assert rev.named_rows[0].rows == {"rent": "Rent", "water": "Water"}


def test_each_mapping_labels_must_be_double_quoted(tmp_path):
    body = 'sections:\n  costs:\n    page: 5\n    fields:\n      e:\n        each:\n          rent: Rent\n        fields:\n          amount: {label: "Amount", description: "Description for Amount"}\n'
    with pytest.raises(ValueError, match="double-quoted"):
        _load(tmp_path, body)
