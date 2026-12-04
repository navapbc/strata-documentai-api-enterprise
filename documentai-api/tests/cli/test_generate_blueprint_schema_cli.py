import json

from typer.testing import CliRunner

from documentai_api.cli.forms.generate_blueprint_schema import app

runner = CliRunner()

SPEC = """\
meta:
  form_slug: demo
  revision: "1"
  title: "Demo form"
sections:
  sec:
    display_name: "sec"
    page: 1
    fields:
      name: {label: "Name", description: "Description for Name", display_name: "Description for Name"}
      dob:
        label: "Date of birth"
        description: "Description for Date of birth"
        display_name: "Description for Date of birth"
        format: date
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


def _schema(tmp_path):
    spec = tmp_path / "spec.yaml"
    spec.write_text(SPEC)
    result = runner.invoke(app, [str(spec)])
    assert result.exit_code == 0, result.output
    return json.loads(result.output)


def test_schema_is_blueprint_shaped(tmp_path):
    schema = _schema(tmp_path)
    assert schema["class"] == "demo"
    assert schema["description"] == "Demo form (revision 1)"
    assert schema["$schema"] == "http://json-schema.org/draft-07/schema#"
    assert schema["type"] == "object"


def test_fields_groups_and_repeats(tmp_path):
    sec = _schema(tmp_path)["properties"]["sec"]
    assert sec["type"] == "object"
    props = sec["properties"]
    assert props["name"] == {"type": "string", "inferenceType": "explicit", "instruction": "Name"}
    assert props["dob"]["instruction"] == "Date of birth YYYY-MM-DD format."

    bills = props["bills"]
    assert bills["type"] == "object"
    assert bills["instruction"] == "Unpaid bills?"
    assert set(bills["properties"]) == {"yes_checkbox", "no_checkbox"}
    assert bills["properties"]["yes_checkbox"]["instruction"] == "Yes"

    people = props["people"]
    assert people["type"] == "array"
    row = people["items"]["properties"]
    assert row["who"]["instruction"] == "Who"
    assert row["flag"]["instruction"] == "Flag?"
    assert set(row["flag"]["properties"]) == {"yes_checkbox", "no_checkbox"}
