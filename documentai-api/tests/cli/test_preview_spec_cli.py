import json

from typer.testing import CliRunner

from documentai_api.cli.forms.preview_spec import app

runner = CliRunner()

SPEC = """\
meta:
  form_slug: demo
  revision: "1"
sections:
  sec:
    display_name: "sec"
    page: 1
    fields:
      name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}
      bills:
        type: checkbox_yes_no
        label: "Unpaid bills?"
        description: "Description for Unpaid bills?"
        display_name: "Description for Unpaid bills?"
      people:
        repeat: 2
        fields:
          who: {label: "Who", description: "Description for Who", display_name: "Description for Who"}
          flag:
            type: checkbox_yes_no
            label: "Flag?"
            description: "Description for Flag?"
            display_name: "Description for Flag?"
"""


def _write(tmp_path):
    spec = tmp_path / "spec.yaml"
    spec.write_text(SPEC)
    return str(spec)


def test_prints_sections_with_repeats_and_yes_no_pairs(tmp_path):
    result = runner.invoke(app, [_write(tmp_path), "--sections", "--values", "label"])
    assert result.exit_code == 0, result.output
    body = json.loads(result.output)
    assert body["form"] == "demo"
    section = body["sections"]["sec"]
    assert section["name"] == "Name"
    assert section["bills"] == {"yes_checkbox": "checked", "no_checkbox": "checked"}
    assert len(section["people"]) == 2
    assert section["people"][1]["flag"]["yes_checkbox"] == "checked"


def test_values_are_empty_by_default(tmp_path):
    result = runner.invoke(app, [_write(tmp_path), "--sections"])
    assert result.exit_code == 0, result.output
    section = json.loads(result.output)["sections"]["sec"]
    assert section["name"] == ""
    assert section["bills"] == {"yes_checkbox": "", "no_checkbox": ""}
    assert section["people"][0] == {"who": "", "flag": {"yes_checkbox": "", "no_checkbox": ""}}


def test_flat_and_path_values(tmp_path):
    result = runner.invoke(app, [_write(tmp_path), "--sections", "--flat", "--values", "path"])
    assert result.exit_code == 0, result.output
    flat = json.loads(result.output)
    assert flat["sec.name"] == "sec.name"
    assert flat["sec.people[1].who"] == "sec.people.1.who"
    assert flat["sec.people[0].flag.no_checkbox"] == "sec.people.0.flag.no_checkbox"


def test_sections_flag_gives_one_sections_object(tmp_path):
    body = json.loads(runner.invoke(app, [_write(tmp_path), "--sections"]).output)
    assert "pages" not in body
    assert "sec" in body["sections"]


def test_unknown_form_fails():
    result = runner.invoke(app, ["no-such-form"])
    assert result.exit_code == 1


PAGED = """\
meta:
  form_slug: demo
  revision: "1"
sections:
  sec:
    display_name: "sec"
    page: 1
    fields:
      name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}
      people:
        repeat: 3
        pages: [1, 2, 2]
        fields:
          who: {label: "Who", description: "Description for Who", display_name: "Description for Who"}
          flag:
            type: checkbox_yes_no
            label: "Flag?"
            description: "Description for Flag?"
            display_name: "Description for Flag?"
  other:
    display_name: "other"
    page: 2
    fields:
      note: {label: "Note", description: "Description for Note", display_name: "Description for Note"}
"""


def _paged(tmp_path, *extra):
    spec = tmp_path / "paged.yaml"
    spec.write_text(PAGED)
    result = runner.invoke(app, [str(spec), *extra])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_pages_nest_sections_under_each_page(tmp_path):
    body = _paged(tmp_path)
    assert "sections" not in body
    pages = body["pages"]
    assert list(pages) == ["01", "02"]
    assert pages["01"]["sec"]["name"] == ""
    assert pages["01"]["sec"]["people"] == [
        {"who": "", "flag": {"yes_checkbox": "", "no_checkbox": ""}}
    ]
    assert pages["02"]["other"] == {"note": ""}


def test_a_table_over_two_pages_shows_only_that_pages_rows(tmp_path):
    pages = _paged(tmp_path)["pages"]
    assert len(pages["01"]["sec"]["people"]) == 1
    assert len(pages["02"]["sec"]["people"]) == 2
    assert "name" not in pages["02"]["sec"]


def test_keys_are_sorted_and_pages_sort_in_page_order(tmp_path):
    spec = tmp_path / "paged.yaml"
    spec.write_text(
        PAGED
        + '  zebra:\n    display_name: "zebra"\n    page: 10\n    fields:\n      z: {label: "Z", description: "Description for Z", display_name: "Description for Z"}\n'
        + '  alpha:\n    display_name: "alpha"\n    page: 10\n    fields:\n      a: {label: "A", description: "Description for A", display_name: "Description for A"}\n'
    )
    body = json.loads(runner.invoke(app, [str(spec)]).output)
    assert list(body["pages"]) == ["01", "02", "10"]
    assert list(body["pages"]["10"]) == ["alpha", "zebra"]


def test_pages_with_flat_keys(tmp_path):
    flat = _paged(tmp_path, "--flat")
    assert flat["01"]["sec.name"] == ""
    assert "sec.people[2].who" in flat["02"]
