from datetime import UTC, datetime
from typing import Any

import pytest

from documentai_api.classifiers import api_response as api_response_util
from documentai_api.constants.processing import (
    BdaResponseFields,
    ProcessStatus,
)
from documentai_api.dtos.classification import ClassificationData
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.response_codes import ResponseCodes


@pytest.fixture(autouse=True)
def _pin_output_location(mocker):
    mocker.patch(
        "documentai_api.config.env.get_env_config"
    ).return_value.documentai_output_location = "s3://test-bucket/output"


def _minimal_success_record(s3_bucket: Any, file_name: str) -> dict[str, Any]:
    import json

    bda_results = {
        BdaResponseFields.EXPLAINABILITY_INFO: [{"wages": {"confidence": 0.9, "value": "50000"}}]
    }
    bda_obj = s3_bucket.put_object(Key=f"{file_name}.json", Body=json.dumps(bda_results))
    return {
        DocumentMetadata.FILE_NAME: file_name,
        DocumentMetadata.JOB_ID: f"{file_name}-job",
        DocumentMetadata.BDA_OUTPUT_S3_URI: f"s3://{bda_obj.bucket_name}/{bda_obj.key}",
        DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: "paystub",
        DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00+00:00",
        DocumentMetadata.FIELD_CONFIDENCE_SCORES: '[{"wages": 0.9}]',
    }


@pytest.mark.parametrize(
    (
        "job_status",
        "error_message",
        "additional_info",
        "include_extracted_data",
        "expected_status",
        "expected_message",
        "expected_error",
        "expected_response_code",
    ),
    [
        (
            ProcessStatus.SUCCESS.value,
            None,
            None,
            False,
            "completed",
            "Document processed successfully",
            None,
            ResponseCodes.SUCCESS,
        ),
        (
            ProcessStatus.SUCCESS.value,
            None,
            None,
            True,
            "completed",
            "Document processed successfully",
            None,
            ResponseCodes.SUCCESS,
        ),
        (
            ProcessStatus.NO_CUSTOM_BLUEPRINT_MATCHED.value,
            None,
            None,
            False,
            "completed",
            "No matching blueprint found",
            None,
            ResponseCodes.NO_BLUEPRINT_MATCHED,
        ),
        (
            ProcessStatus.FAILED.value,
            "Test error",
            "Additional context",
            False,
            "failed",
            "Processing failed",
            "Test error",
            ResponseCodes.INTERNAL_PROCESSING_ERROR,
        ),
        (
            ProcessStatus.NO_DOCUMENT_DETECTED.value,
            None,
            "No content",
            False,
            "completed",
            "Unable to extract meaningful document content",
            None,
            ResponseCodes.NO_DOCUMENT_DETECTED,
        ),
        (
            ProcessStatus.BLURRY_DOCUMENT_DETECTED.value,
            None,
            None,
            False,
            "completed",
            "Document is blurry",
            None,
            ResponseCodes.BLURRY_DOCUMENT_DETECTED,
        ),
        (
            ProcessStatus.MULTIPLE_DOCUMENTS_ON_SINGLE_PAGE.value,
            None,
            "Unsupported type",
            False,
            "completed",
            "Document type not supported",
            None,
            ResponseCodes.MULTIPLE_DOCUMENTS_ON_SINGLE_PAGE,
        ),
        (
            ProcessStatus.MULTIPLE_DOCUMENTS_IN_MULTIPAGE.value,
            None,
            None,
            False,
            "completed",
            "Document type not supported",
            None,
            ResponseCodes.MULTIPLE_DOCUMENTS_IN_MULTIPAGE,
        ),
        (
            ProcessStatus.MALWARE_DETECTED.value,
            None,
            None,
            False,
            "completed",
            "Malware detected",
            None,
            ResponseCodes.MALWARE_DETECTED,
        ),
        (
            ProcessStatus.PASSWORD_PROTECTED.value,
            None,
            "Unsupported type",
            False,
            "completed",
            "Document type not supported",
            None,
            ResponseCodes.PASSWORD_PROTECTED,
        ),
        (
            ProcessStatus.STARTED.value,
            None,
            None,
            False,
            "processing",
            "Document processing in progress",
            None,
            None,
        ),
        (
            ProcessStatus.PROCESSING_EXCLUDED.value,
            None,
            None,
            False,
            "completed",
            "Document not chosen for extraction",
            None,
            ResponseCodes.PROCESSING_EXCLUDED,
        ),
    ],
)
def test_build_v1_api_response(
    job_status,
    error_message,
    additional_info,
    include_extracted_data,
    expected_status,
    expected_message,
    expected_error,
    expected_response_code,
    s3_bucket,
    ddb_doc_metadata_table,
    mocker,
):
    import json

    year = datetime.now().year
    created_at = datetime(year, 1, 1, 12, 0, 0, tzinfo=UTC)
    bda_completed_at = datetime(year, 1, 1, 12, 0, 10, tzinfo=UTC)
    matched_document_class = "paystub"
    data = ClassificationData(
        matched_document_class=matched_document_class, additional_info=additional_info
    )

    bda_results = {
        BdaResponseFields.EXPLAINABILITY_INFO: [
            {
                "field_name_1": {"confidence": 0.95, "value": "value1"},
                "field_name_2": {"confidence": 0.85, "value": "value2"},
            }
        ]
    }
    bda_results_object = s3_bucket.put_object(Key="key.json", Body=json.dumps(bda_results))

    ddb_record = {
        DocumentMetadata.FILE_NAME: "test-key",
        DocumentMetadata.JOB_ID: "test-job-id",
        DocumentMetadata.BDA_OUTPUT_S3_URI: f"s3://{bda_results_object.bucket_name}/{bda_results_object.key}",
        DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: "paystub",
        DocumentMetadata.TOTAL_PROCESSING_TIME_SECONDS: 10,
        DocumentMetadata.BDA_COMPLETED_AT: bda_completed_at.isoformat(),
        DocumentMetadata.CREATED_AT: created_at.isoformat(),
        DocumentMetadata.FIELD_CONFIDENCE_SCORES: '[{"field_name_1": 0.95}, {"field_name_2": 0.85}]',
    }
    ddb_doc_metadata_table.put_item(Item=ddb_record)

    expected_fields_value = {
        "field_name_1": {
            "confidence": 0.95,
            "value": "value1" if include_extracted_data else "<redacted>",
            "displayName": "Field Name 1",
        },
        "field_name_2": {
            "confidence": 0.85,
            "value": "value2" if include_extracted_data else "<redacted>",
            "displayName": "Field Name 2",
        },
    }

    response = api_response_util.build_v1_api_response(
        "test-key", job_status, data, error_message, include_extracted_data
    )

    expected_response: dict[str, Any] = {
        "jobId": "test-job-id",
        "jobStatus": expected_status,
        "createdAt": created_at.isoformat(),
        "completedAt": bda_completed_at.isoformat(),
        "totalProcessingTimeSeconds": 10.0,
        "matchedDocumentClass": matched_document_class,
    }
    if expected_message:
        expected_response["message"] = expected_message
    if expected_error:
        expected_response["error"] = expected_error
    if additional_info:
        expected_response["additionalInfo"] = additional_info
    if job_status == ProcessStatus.SUCCESS.value:
        expected_response["fields"] = expected_fields_value
    elif ProcessStatus.is_successful(job_status):
        expected_response["fields"] = {}
    if expected_response_code:
        expected_response["responseCode"] = expected_response_code
        expected_response["responseMessage"] = ResponseCodes.get_message(expected_response_code)

    assert response == expected_response


def test_build_v1_api_response_no_custom_blueprint_matched_but_miscategorized(
    ddb_doc_metadata_table,
):
    year = datetime.now().year
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "test-key",
            DocumentMetadata.JOB_ID: "test-job-id",
            DocumentMetadata.CREATED_AT: datetime(year, 1, 1, 12, 0, 0, tzinfo=UTC).isoformat(),
            DocumentMetadata.PRECLASSIFICATION_CATEGORY_MATCH: False,
        }
    )

    response = api_response_util.build_v1_api_response(
        "test-key",
        ProcessStatus.NO_CUSTOM_BLUEPRINT_MATCHED.value,
        data=None,
        error_message=None,
        include_extracted_data=False,
    )

    assert response["responseCode"] == ResponseCodes.MISCATEGORIZED
    assert response["message"] == "No matching blueprint found"
    assert response["jobStatus"] == "completed"


def test_build_v1_api_response_no_record(ddb_doc_metadata_table):
    with pytest.raises(ValueError, match="DDB record not found for file: test-does-not-exist"):
        api_response_util.build_v1_api_response(
            "test-does-not-exist",
            ProcessStatus.SUCCESS,
            data=None,
            error_message=None,
            include_extracted_data=False,
        )


def test_build_v1_api_response_empty_record(ddb_doc_metadata_table):
    ddb_doc_metadata_table.put_item(Item={DocumentMetadata.FILE_NAME: "test-key"})

    response = api_response_util.build_v1_api_response(
        "test-key",
        ProcessStatus.SUCCESS,
        data=None,
        error_message=None,
        include_extracted_data=False,
    )

    assert response == {
        "fields": {},
        "message": "Document processed successfully",
        "jobStatus": "completed",
        "responseCode": ResponseCodes.SUCCESS,
        "responseMessage": ResponseCodes.get_message(ResponseCodes.SUCCESS),
    }


def test_build_v1_api_response_with_bounding_box(
    s3_bucket, ddb_doc_metadata_table, bda_result_with_geometry
):
    import json

    bda_obj = s3_bucket.put_object(Key="bbox-test.json", Body=json.dumps(bda_result_with_geometry))
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "bbox-test-key",
            DocumentMetadata.JOB_ID: "bbox-job-id",
            DocumentMetadata.BDA_OUTPUT_S3_URI: f"s3://{bda_obj.bucket_name}/{bda_obj.key}",
            DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: "Lease",
            DocumentMetadata.CREATED_AT: "2025-01-01T00:00:00+00:00",
            DocumentMetadata.FIELD_CONFIDENCE_SCORES: '[{"tenant_name": 0.93}, {"amount": 0.88}]',
        }
    )

    response = api_response_util.build_v1_api_response(
        "bbox-test-key",
        ProcessStatus.SUCCESS.value,
        include_extracted_data=True,
        include_bounding_box=True,
    )

    assert "geometry" in response["fields"]["tenant_name"]
    assert response["fields"]["tenant_name"]["fieldType"] == "string"
    assert response["fields"]["tenant_name"]["geometry"][0]["boundingBox"]["top"] == 0.31
    assert "geometry" not in response["fields"]["amount"]


def test_build_v1_api_response_without_bounding_box_no_leakage(
    s3_bucket, ddb_doc_metadata_table, bda_result_with_geometry
):
    import json

    bda_obj = s3_bucket.put_object(Key="no-bbox.json", Body=json.dumps(bda_result_with_geometry))
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "no-bbox-key",
            DocumentMetadata.JOB_ID: "no-bbox-job-id",
            DocumentMetadata.BDA_OUTPUT_S3_URI: f"s3://{bda_obj.bucket_name}/{bda_obj.key}",
            DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: "Lease",
            DocumentMetadata.CREATED_AT: "2025-01-01T00:00:00+00:00",
            DocumentMetadata.FIELD_CONFIDENCE_SCORES: '[{"tenant_name": 0.93}]',
        }
    )

    response = api_response_util.build_v1_api_response(
        "no-bbox-key",
        ProcessStatus.SUCCESS.value,
        include_extracted_data=True,
        include_bounding_box=False,
    )

    assert "geometry" not in response["fields"]["tenant_name"]
    assert "fieldType" not in response["fields"]["tenant_name"]


def test_build_v1_api_response_applies_extraction_rules(
    s3_bucket, ddb_doc_metadata_table, extraction_rules_table, mocker
):
    import json

    year = datetime.now().year
    created_at = datetime(year, 1, 1, 12, 0, 0, tzinfo=UTC)
    bda_completed_at = datetime(year, 1, 1, 12, 0, 10, tzinfo=UTC)

    bda_results = {
        BdaResponseFields.EXPLAINABILITY_INFO: [
            {
                "ssn": {"confidence": 0.95, "value": "123-45-6789"},
                "wages": {"confidence": 0.9, "value": "50000"},
                "extra_field": {"confidence": 0.8, "value": "ignored"},
            }
        ]
    }
    bda_obj = s3_bucket.put_object(Key="key.json", Body=json.dumps(bda_results))

    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "test-key",
            DocumentMetadata.JOB_ID: "test-job-id",
            DocumentMetadata.BDA_OUTPUT_S3_URI: f"s3://{bda_obj.bucket_name}/{bda_obj.key}",
            DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: "W2",
            DocumentMetadata.TOTAL_PROCESSING_TIME_SECONDS: 10,
            DocumentMetadata.BDA_COMPLETED_AT: bda_completed_at.isoformat(),
            DocumentMetadata.CREATED_AT: created_at.isoformat(),
            DocumentMetadata.FIELD_CONFIDENCE_SCORES: '[{"ssn": 0.95}, {"wages": 0.9}, {"extra_field": 0.8}]',
            "tenantId": "t1",
        }
    )
    extraction_rules_table.put_item(
        Item={
            "tenantId": "t1",
            "documentType": "W2",
            "requiredFields": ["ssn", "wages", "federal_tax"],
            "optionalFields": [],
            "createdAt": "2026-01-01",
            "updatedAt": "2026-01-01",
        }
    )

    response = api_response_util.build_v1_api_response("test-key", ProcessStatus.SUCCESS.value)

    assert "extraField" not in response["fields"]
    assert response["missingRequiredFieldList"] == ["federal_tax"]
    assert response["responseCode"] == ResponseCodes.MISSING_FIELDS


def test_build_v1_api_response_missing_geometry_and_empty_fields_trigger_101(
    s3_bucket, ddb_doc_metadata_table, extraction_rules_table, monkeypatch
):
    import json

    bda_results = {
        BdaResponseFields.EXPLAINABILITY_INFO: [
            {
                "GrossPay": {"confidence": 0.95, "value": "5000"},
                "PayPeriodStartDate": {"confidence": 0.12, "value": "2025-01-01"},
                "YTDGrossPay": {"confidence": 0.94, "value": ""},
            }
        ]
    }
    bda_obj = s3_bucket.put_object(Key="missing-geo.json", Body=json.dumps(bda_results))

    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "missing-geo-key",
            DocumentMetadata.JOB_ID: "missing-geo-job",
            DocumentMetadata.BDA_OUTPUT_S3_URI: f"s3://{bda_obj.bucket_name}/{bda_obj.key}",
            DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: "Payslip",
            DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00+00:00",
            DocumentMetadata.FIELD_CONFIDENCE_SCORES: '[{"GrossPay": 0.95}, {"PayPeriodStartDate": 0.12}, {"YTDGrossPay": 0.94}]',
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_MISSING_GEOMETRY_LIST: json.dumps(
                ["PayPeriodStartDate"]
            ),
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_FIELD_EMPTY_LIST: json.dumps(["YTDGrossPay"]),
            "tenantId": "t1",
        }
    )
    extraction_rules_table.put_item(
        Item={
            "tenantId": "t1",
            "documentType": "Payslip",
            "requiredFields": ["GrossPay", "PayPeriodStartDate", "YTDGrossPay"],
            "optionalFields": [],
            "createdAt": "2026-01-01",
            "updatedAt": "2026-01-01",
        }
    )
    monkeypatch.setattr(
        "documentai_api.utils.ssm.is_missing_geo_included_with_missing_fields", lambda: True
    )

    response = api_response_util.build_v1_api_response(
        "missing-geo-key", ProcessStatus.SUCCESS.value, include_extracted_data=True
    )

    assert response["responseCode"] == ResponseCodes.MISSING_FIELDS
    assert sorted(response["missingRequiredFieldList"]) == ["PayPeriodStartDate", "YTDGrossPay"]
    assert "GrossPay" in response["fields"]


@pytest.mark.parametrize(
    ("below_floor", "category_match", "expected_code"),
    [
        (False, True, ResponseCodes.SUCCESS),
        (False, None, ResponseCodes.SUCCESS),
        (True, True, ResponseCodes.LOW_EXTRACTION_CONFIDENCE),
        (False, False, ResponseCodes.MISCATEGORIZED),
        (True, False, ResponseCodes.MISCATEGORIZED),
    ],
)
def test_build_v1_api_response_success_response_code_precedence(
    s3_bucket, ddb_doc_metadata_table, below_floor, category_match, expected_code
):
    import json

    bda_results = {
        BdaResponseFields.EXPLAINABILITY_INFO: [{"wages": {"confidence": 0.9, "value": "50000"}}]
    }
    bda_obj = s3_bucket.put_object(Key="prec-test.json", Body=json.dumps(bda_results))

    record = {
        DocumentMetadata.FILE_NAME: "test-file-name",
        DocumentMetadata.JOB_ID: "test-job-id",
        DocumentMetadata.BDA_OUTPUT_S3_URI: f"s3://{bda_obj.bucket_name}/{bda_obj.key}",
        DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: "paystub",
        DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00+00:00",
        DocumentMetadata.FIELD_CONFIDENCE_SCORES: '[{"wages": 0.9}]',
        DocumentMetadata.BELOW_EXTRACTION_CONFIDENCE_FLOOR: below_floor,
    }
    if category_match is not None:
        record[DocumentMetadata.PRECLASSIFICATION_CATEGORY_MATCH] = category_match
    ddb_doc_metadata_table.put_item(Item=record)

    response = api_response_util.build_v1_api_response(
        "test-file-name", ProcessStatus.SUCCESS.value
    )

    assert response["responseCode"] == expected_code
    assert (
        response["belowExtractionConfidenceFloor"] is True
        if below_floor
        else "belowExtractionConfidenceFloor" not in response
    )


def test_build_v1_api_response_101_beats_102_and_105(
    s3_bucket, ddb_doc_metadata_table, extraction_rules_table
):
    import json

    bda_results = {
        BdaResponseFields.EXPLAINABILITY_INFO: [{"wages": {"confidence": 0.9, "value": "50000"}}]
    }
    bda_obj = s3_bucket.put_object(Key="prec-101.json", Body=json.dumps(bda_results))

    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "test-file-name",
            DocumentMetadata.JOB_ID: "test-job-id",
            DocumentMetadata.BDA_OUTPUT_S3_URI: f"s3://{bda_obj.bucket_name}/{bda_obj.key}",
            DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: "paystub",
            DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00+00:00",
            DocumentMetadata.FIELD_CONFIDENCE_SCORES: '[{"wages": 0.9}]',
            DocumentMetadata.BELOW_EXTRACTION_CONFIDENCE_FLOOR: True,
            DocumentMetadata.PRECLASSIFICATION_CATEGORY_MATCH: False,
            "tenantId": "t1",
        }
    )
    extraction_rules_table.put_item(
        Item={
            "tenantId": "t1",
            "documentType": "paystub",
            "requiredFields": ["missing_field"],
            "optionalFields": [],
            "createdAt": "2026-01-01",
            "updatedAt": "2026-01-01",
        }
    )

    response = api_response_util.build_v1_api_response(
        "test-file-name", ProcessStatus.SUCCESS.value
    )

    assert response["responseCode"] == ResponseCodes.MISSING_FIELDS
    assert response["belowExtractionConfidenceFloor"] is True
    assert "missing_field" in response["missingRequiredFieldList"]


def test_user_category_echoed_when_present(s3_bucket, ddb_doc_metadata_table):
    record = _minimal_success_record(s3_bucket, "user-cat")
    record[DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY] = "income"
    ddb_doc_metadata_table.put_item(Item=record)

    response = api_response_util.build_v1_api_response("user-cat", ProcessStatus.SUCCESS.value)
    assert response["userProvidedDocumentCategory"] == "income"


def test_user_category_absent_when_not_set(s3_bucket, ddb_doc_metadata_table):
    ddb_doc_metadata_table.put_item(Item=_minimal_success_record(s3_bucket, "no-user-cat"))

    response = api_response_util.build_v1_api_response("no-user-cat", ProcessStatus.SUCCESS.value)
    assert "userProvidedDocumentCategory" not in response


def test_102_includes_inferred_document_type(s3_bucket, ddb_doc_metadata_table):
    record = _minimal_success_record(s3_bucket, "102-suggested")
    record[DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY] = "income"
    record[DocumentMetadata.PRECLASSIFICATION_CATEGORY_MATCH] = False
    record[DocumentMetadata.PRECLASSIFICATION_CATEGORY] = "pay stub"
    ddb_doc_metadata_table.put_item(Item=record)

    response = api_response_util.build_v1_api_response("102-suggested", ProcessStatus.SUCCESS.value)

    assert response["responseCode"] == ResponseCodes.MISCATEGORIZED
    assert response["userProvidedDocumentCategory"] == "income"
    assert response["inferredDocumentType"] == "pay stub"


def test_inferred_document_type_present_on_non_102(s3_bucket, ddb_doc_metadata_table):
    record = _minimal_success_record(s3_bucket, "100-detected")
    record[DocumentMetadata.PRECLASSIFICATION_CATEGORY] = "pay stub"
    ddb_doc_metadata_table.put_item(Item=record)

    response = api_response_util.build_v1_api_response("100-detected", ProcessStatus.SUCCESS.value)

    assert response["responseCode"] == ResponseCodes.SUCCESS
    assert response["inferredDocumentType"] == "pay stub"


def test_inferred_document_type_absent_when_not_preclassified(s3_bucket, ddb_doc_metadata_table):
    ddb_doc_metadata_table.put_item(Item=_minimal_success_record(s3_bucket, "100-no-detect"))

    response = api_response_util.build_v1_api_response("100-no-detect", ProcessStatus.SUCCESS.value)

    assert response["responseCode"] == ResponseCodes.SUCCESS
    assert "inferredDocumentType" not in response


# =============================================================================
# _build_field_map - pure unit tests
# =============================================================================


def test_build_field_map_redacts_when_not_include_extracted():
    result = api_response_util._build_field_map(
        field_confidence_map_list=[{"amount": 0.95}],
        field_values={"amount": "1200"},
        field_geometry={},
        include_extracted_data=False,
    )
    assert result["amount"]["value"] == "<redacted>"
    assert result["amount"]["confidence"] == 0.95


def test_build_field_map_includes_value_when_include_extracted():
    result = api_response_util._build_field_map(
        field_confidence_map_list=[{"amount": 0.95}],
        field_values={"amount": "1200"},
        field_geometry={},
        include_extracted_data=True,
    )
    assert result["amount"]["value"] == "1200"


def test_build_field_map_missing_value_returns_none():
    result = api_response_util._build_field_map(
        field_confidence_map_list=[{"amount": 0.95}],
        field_values={},
        field_geometry={},
        include_extracted_data=True,
    )
    assert result["amount"]["value"] is None


def test_build_field_map_includes_geometry_when_requested():
    geo = {"geometry": [{"boundingBox": {"top": 0.1}}], "type": "string"}
    result = api_response_util._build_field_map(
        field_confidence_map_list=[{"name": 0.9}],
        field_values={"name": "Ada"},
        field_geometry={"name": geo},
        include_extracted_data=True,
        include_bounding_box=True,
    )
    assert result["name"]["geometry"] == geo["geometry"]
    assert result["name"]["fieldType"] == "string"


def test_build_field_map_derives_field_type_from_form_spec():
    geo = {"geometry": [{"boundingBox": {"top": 0.1}}]}
    names = [
        "section_i_employer.employee_first_name",
        "section_i_employer.date_certification_requested",
    ]
    result = api_response_util._build_field_map(
        field_confidence_map_list=[{n: 0.9} for n in names],
        field_values={n: "x" for n in names},
        field_geometry={n: geo for n in names},
        include_extracted_data=True,
        include_bounding_box=True,
        document_type="wh-380-f",
    )
    assert result[names[0]]["fieldType"] == "string"
    assert result[names[1]]["fieldType"] == "date"


def test_build_field_map_geometry_type_wins_over_form_spec():
    name = "section_i_employer.date_certification_requested"
    geo = {"geometry": [{"boundingBox": {"top": 0.1}}], "type": "number"}
    result = api_response_util._build_field_map(
        field_confidence_map_list=[{name: 0.9}],
        field_values={name: "x"},
        field_geometry={name: geo},
        include_extracted_data=True,
        include_bounding_box=True,
        document_type="wh-380-f",
    )
    assert result[name]["fieldType"] == "number"


def test_build_field_map_omits_geometry_when_not_requested():
    geo = {"geometry": [{"boundingBox": {"top": 0.1}}], "type": "string"}
    result = api_response_util._build_field_map(
        field_confidence_map_list=[{"name": 0.9}],
        field_values={"name": "Ada"},
        field_geometry={"name": geo},
        include_extracted_data=True,
        include_bounding_box=False,
    )
    assert "geometry" not in result["name"]
    assert "fieldType" not in result["name"]


def test_build_field_map_rounds_confidence():
    result = api_response_util._build_field_map(
        field_confidence_map_list=[{"f": 0.9567}],
        field_values={},
        field_geometry={},
        include_extracted_data=False,
    )
    assert result["f"]["confidence"] == 0.96


def test_build_field_map_empty_map_list_returns_empty():
    result = api_response_util._build_field_map(
        field_confidence_map_list=[],
        field_values={},
        field_geometry={},
        include_extracted_data=True,
    )
    assert result == {}


def test_build_v1_api_response_extraction_rules_match_nested_fields(
    s3_bucket,
    ddb_doc_metadata_table,
    extraction_rules_table,
):
    """present_v1_response nests verbatim dotted names for client presentation."""
    import json
    from datetime import UTC, datetime

    from documentai_api.constants.processing import (
        BdaResponseFields,
        ProcessStatus,
    )
    from documentai_api.utils.response_builder import present_v1_response

    year = datetime.now().year
    created_at = datetime(year, 1, 1, 12, 0, 0, tzinfo=UTC)
    bda_completed_at = datetime(year, 1, 1, 12, 0, 10, tzinfo=UTC)

    bda_results = {
        BdaResponseFields.EXPLAINABILITY_INFO: [
            {
                "applicant": {
                    "first_name": {"confidence": 0.95, "value": "Ada"},
                    "last_name": {"confidence": 0.9, "value": "Lovelace"},
                },
                "extra_field": {"confidence": 0.8, "value": "ignored"},
            }
        ]
    }
    bda_obj = s3_bucket.put_object(Key="key.json", Body=json.dumps(bda_results))

    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "test-key",
            DocumentMetadata.JOB_ID: "test-job-id",
            DocumentMetadata.BDA_OUTPUT_S3_URI: f"s3://{bda_obj.bucket_name}/{bda_obj.key}",
            DocumentMetadata.BDA_MATCHED_DOCUMENT_CLASS: "W2",
            DocumentMetadata.TOTAL_PROCESSING_TIME_SECONDS: 10,
            DocumentMetadata.BDA_COMPLETED_AT: bda_completed_at.isoformat(),
            DocumentMetadata.CREATED_AT: created_at.isoformat(),
            DocumentMetadata.FIELD_CONFIDENCE_SCORES: '[{"applicant.first_name": 0.95}, {"applicant.last_name": 0.9}, {"extra_field": 0.8}]',
            "tenantId": "t1",
        }
    )
    extraction_rules_table.put_item(
        Item={
            "tenantId": "t1",
            "documentType": "W2",
            "requiredFields": ["applicant.first_name", "applicant.middle_name"],
            "optionalFields": ["applicant.last_name"],
            "createdAt": "2026-01-01",
            "updatedAt": "2026-01-01",
        }
    )

    response = api_response_util.build_v1_api_response(
        "test-key", ProcessStatus.SUCCESS.value, include_extracted_data=True
    )

    assert "extra_field" not in response["fields"]
    assert response["fields"]["applicant.first_name"]["value"] == "Ada"
    assert response["fields"]["applicant.last_name"]["value"] == "Lovelace"
    assert response["missingRequiredFieldList"] == ["applicant.middle_name"]

    presented = present_v1_response(response)
    assert presented["fields"]["applicant"]["first_name"]["value"] == "Ada"
    assert presented["fields"]["applicant"]["last_name"]["value"] == "Lovelace"
    assert presented["missingRequiredFieldList"] == ["applicant.middle_name"]


def test_build_v1_api_response_reports_missing_pages_as_json_serializable_ints(
    s3_bucket, ddb_doc_metadata_table
):
    """DynamoDB hands page numbers back as Decimal; the response must still serialize."""
    import json

    record = _minimal_success_record(s3_bucket, "partial-form")
    record[DocumentMetadata.PRECLASSIFICATION_MISSING_PAGES] = [2, 4]
    ddb_doc_metadata_table.put_item(Item=record)

    response = api_response_util.build_v1_api_response("partial-form", ProcessStatus.SUCCESS.value)

    assert response["missingPages"] == [2, 4]
    assert all(type(page) is int for page in response["missingPages"])
    assert response["responseCode"] == ResponseCodes.FEWER_PAGES_THAN_EXPECTED
    json.dumps(response)  # what finalize_v1_response does with it


def test_build_v1_api_response_omits_missing_pages_when_none(s3_bucket, ddb_doc_metadata_table):
    ddb_doc_metadata_table.put_item(Item=_minimal_success_record(s3_bucket, "complete-form"))

    response = api_response_util.build_v1_api_response("complete-form", ProcessStatus.SUCCESS.value)

    assert "missingPages" not in response
    assert response["responseCode"] == ResponseCodes.SUCCESS
