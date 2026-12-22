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
      phone:
        label: "Telephone"
        description: "Description for Telephone"
        display_name: "Description for Telephone"
        format: phone
      tense:
        label: "The patient was:"
        description: "Description for tense"
        display_name: "Description for tense"
        type: radio
        options: [{ value: "has_been", label: "has been" }, { value: "will_be", label: "will be" }]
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
    assert props["dob"]["instruction"] == "Date of birth. YYYY-MM-DD format."

    bills = props["bills"]
    assert bills["type"] == "object"
    assert bills["instruction"] == "Unpaid bills?"
    assert set(bills["properties"]) == {"yes_checkbox", "no_checkbox"}
    assert bills["properties"]["yes_checkbox"]["instruction"] == (
        'Yes. "true" if the box is checked, "false" if not.'
    )

    people = props["people"]
    assert people["type"] == "array"
    row = people["items"]["properties"]
    assert row["who"]["instruction"] == "Who"
    assert row["flag"]["instruction"] == "Flag?"
    assert set(row["flag"]["properties"]) == {"yes_checkbox", "no_checkbox"}


def test_instructions_name_the_tokens_the_extractors_emit(tmp_path):
    props = _schema(tmp_path)["properties"]["sec"]["properties"]
    assert props["phone"]["instruction"] == "Telephone. Digits only, no spaces or punctuation."
    assert props["tense"]["instruction"] == (
        'The patient was: The marked option, one of: "has_been" (has been), "will_be" (will be).'
        " Empty if none is marked."
    )
