import json
from unittest.mock import patch

from documentai_api.readers.extraction import read_output
from documentai_api.readers.forms import read_form_output
from documentai_api.schemas.document_metadata import DocumentMetadata

FORM_OUTPUT = {
    "source": "textract_standard_form",
    "form": "wh-380-f",
    "sections": {
        "employee": {"name": "Jane", "ssn": ""},
        "rows": {"items": [{"a": "1"}, {"a": "2"}]},
    },
    "geometry": {
        "employee.name": {"Left": 0.1, "Top": 0.2, "Width": 0.3, "Height": 0.04, "Page": 1},
    },
}


def test_read_form_output_geometry_omitted_by_default():
    result = read_form_output(FORM_OUTPUT)

    assert result.field_geometry == {}


def test_read_form_output_geometry_populated_when_requested():
    result = read_form_output(FORM_OUTPUT, include_geometry=True)

    assert result.field_geometry == {
        "employee.name": {
            "geometry": [
                {
                    "boundingBox": {"left": 0.1, "top": 0.2, "width": 0.3, "height": 0.04},
                    "page": 1,
                }
            ]
        }
    }


def test_read_form_output_flattens_sections():
    result = read_form_output(FORM_OUTPUT)

    assert result.field_values == {
        "employee.name": "Jane",
        "employee.ssn": "",
        "rows.items[0].a": "1",
        "rows.items[1].a": "2",
    }
    assert result.empty_fields == ["employee.ssn"]
    assert {"employee.name": 1.0} in result.field_confidence_map_list


def test_read_form_output_uses_supplied_confidence():
    result = read_form_output(FORM_OUTPUT, confidence_map_list=[{"employee.name": 0.4}])

    assert result.field_confidence_map_list == [{"employee.name": 0.4}]


def test_read_output_dispatches_form_output_with_ddb_scores():
    ddb = {
        DocumentMetadata.FIELD_CONFIDENCE_SCORES: json.dumps([{"employee.name": 0.5}]),
        DocumentMetadata.EXTRACT_METHOD: "textract",
    }
    with patch("documentai_api.readers.extraction.get_bda_result_json", return_value=FORM_OUTPUT):
        result = read_output(ddb, True, output_uri="s3://b/k", extract_method="textract")

    assert result.field_values["employee.name"] == "Jane"
    assert result.field_confidence_map_list == [{"employee.name": 0.5}]


def test_read_output_non_form_textract_unchanged():
    raw = {"source": "textract", "fields": {"A": {"confidence": 0.9, "value": "x"}}}
    with patch("documentai_api.readers.extraction.get_bda_result_json", return_value=raw):
        result = read_output({}, True, output_uri="s3://b/k", extract_method="textract")

    assert result.field_values == {"A": "x"}


def test_read_form_output_rejects_malformed_structure():
    for bad in (
        {"source": "acroform", "form": "wh-380-e"},
        {"source": "acroform", "sections": {}},
        {"source": "acroform", "form": "wh-380-e", "sections": []},
        {"source": "other", "form": "x", "sections": {}},
    ):
        result = read_form_output(bad)
        assert result.field_values == {}
        assert result.field_confidence_map_list == []
