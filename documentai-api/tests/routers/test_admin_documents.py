"""Tests for GET /v1/admin/documents endpoints."""

import json

import pytest

from documentai_api.generated.env_var_names_generated import EnvVarNames
from documentai_api.schemas.audit_event import AuditAction, AuditTargetType
from documentai_api.schemas.document_metadata import DocumentMetadata
from tests.helpers.fixtures.claims import (
    SUPER_ADMIN_CLAIMS,
    TENANT_ADMIN_CLAIMS,
    TENANT_ADMIN_ID,
    override_jwt,
)

DOCUMENTS_URL = "/v1/admin/documents"


@pytest.fixture
def seeded_docs(ddb_doc_metadata_table):
    """Seed documents across tenants."""
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "invoice-test-job-id-1.pdf",
            DocumentMetadata.JOB_ID: "test-job-id-1",
            DocumentMetadata.ORIGINAL_FILE_NAME: "invoice.pdf",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.API_KEY_NAME: "test-api-key-name",
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY: "expenses",
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_NAME: "invoice",
            DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00Z",
            DocumentMetadata.PROCESSED_DATE: "2026-01-01T00:01:00Z",
            DocumentMetadata.RESPONSE_CODE: "000",
        }
    )
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "w2-test-job-id-2.pdf",
            DocumentMetadata.JOB_ID: "test-job-id-2",
            DocumentMetadata.ORIGINAL_FILE_NAME: "w2.pdf",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.API_KEY_NAME: "test-api-key-name",
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY: "income",
            DocumentMetadata.BDA_MATCHED_BLUEPRINT_NAME: "w2-form",
            DocumentMetadata.CREATED_AT: "2026-01-02T00:00:00Z",
            DocumentMetadata.PROCESSED_DATE: "2026-01-02T00:01:00Z",
            DocumentMetadata.V1_API_RESPONSE_JSON: json.dumps(
                {
                    "jobId": "test-job-id-2",
                    "jobStatus": "completed",
                    "fields": {
                        "employeeName": {"confidence": 0.95, "value": "John"},
                        "wages": {"confidence": 0.88, "value": "50000"},
                    },
                }
            ),
            DocumentMetadata.FIELD_CONFIDENCE_SCORES: json.dumps(
                [
                    {"employeeName": 0.95},
                    {"wages": 0.88},
                ]
            ),
        }
    )
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "passport-test-job-id-3.pdf",
            DocumentMetadata.JOB_ID: "test-job-id-3",
            DocumentMetadata.ORIGINAL_FILE_NAME: "passport.pdf",
            DocumentMetadata.TENANT_ID: "test-other-tenant-id",
            DocumentMetadata.API_KEY_NAME: "test-other-api-key",
            DocumentMetadata.PROCESS_STATUS: "failed",
            DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY: "identity",
            DocumentMetadata.ERROR_MESSAGE: "Processing timeout",
            DocumentMetadata.CREATED_AT: "2026-01-03T00:00:00Z",
        }
    )
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "alt-key-test-job-id-4.pdf",
            DocumentMetadata.JOB_ID: "test-job-id-4",
            DocumentMetadata.ORIGINAL_FILE_NAME: "alt-key.pdf",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.API_KEY_NAME: "test-api-key-name",
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CREATED_AT: "2026-01-04T00:00:00Z",
            DocumentMetadata.V1_API_RESPONSE_JSON: json.dumps(
                {
                    "jobId": "test-job-id-4",
                    "jobStatus": "completed",
                    "fields": {
                        "ssn": {"confidence": 0.99, "value": "<redacted>"},
                    },
                }
            ),
        }
    )
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "corrupt-test-job-id-5.pdf",
            DocumentMetadata.JOB_ID: "test-job-id-5",
            DocumentMetadata.ORIGINAL_FILE_NAME: "corrupt.pdf",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.API_KEY_NAME: "test-api-key-name",
            DocumentMetadata.PROCESS_STATUS: "failed",
            DocumentMetadata.CREATED_AT: "2026-01-05T00:00:00Z",
            DocumentMetadata.V1_API_RESPONSE_JSON: "not-valid-json{{",
        }
    )


##############################################################################
# GET /v1/admin/documents (list)
##############################################################################


def test_list_unauthenticated_returns_401(api_client):
    response = api_client.get(DOCUMENTS_URL)
    assert response.status_code == 401


def test_list_pending_user_returns_403(api_client):
    override_jwt({**SUPER_ADMIN_CLAIMS, "cognito:groups": []})
    response = api_client.get(DOCUMENTS_URL)
    assert response.status_code == 403


def test_list_requires_tenant_id(api_client, ddb_doc_metadata_table):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(DOCUMENTS_URL)
    assert response.status_code == 400
    assert "tenant_id is required" in response.json()["detail"]


def test_list_super_admin_by_tenant(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(DOCUMENTS_URL, params={"tenant_id": TENANT_ADMIN_ID})
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 4
    assert all(d["tenantId"] == TENANT_ADMIN_ID for d in data["documents"])


def test_list_returns_descending_order(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(DOCUMENTS_URL, params={"tenant_id": TENANT_ADMIN_ID})
    data = response.json()
    dates = [d["createdAt"] for d in data["documents"]]
    assert dates == sorted(dates, reverse=True)


def test_list_tenant_admin_sees_own_only(api_client, seeded_docs):
    override_jwt(TENANT_ADMIN_CLAIMS)
    response = api_client.get(DOCUMENTS_URL)
    assert response.status_code == 200
    data = response.json()
    assert data["count"] == 4
    assert all(d["tenantId"] == "tenant-admin-id" for d in data["documents"])


def test_list_tenant_admin_cannot_query_other_tenant(api_client, seeded_docs):
    override_jwt(TENANT_ADMIN_CLAIMS)
    response = api_client.get(DOCUMENTS_URL, params={"tenant_id": "other-tenant"})
    assert response.status_code == 403


def test_list_pagination(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    resp1 = api_client.get(DOCUMENTS_URL, params={"tenant_id": TENANT_ADMIN_ID, "limit": 2})
    data1 = resp1.json()
    assert data1["count"] == 2
    assert data1["nextCursor"] is not None

    resp2 = api_client.get(
        DOCUMENTS_URL,
        params={"tenant_id": TENANT_ADMIN_ID, "limit": 2, "cursor": data1["nextCursor"]},
    )
    data2 = resp2.json()
    assert data2["count"] == 2
    assert data2["nextCursor"] is None


def test_list_status_filter(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(
        DOCUMENTS_URL, params={"tenant_id": TENANT_ADMIN_ID, "status_filter": "completed"}
    )
    assert response.status_code == 200
    data = response.json()
    assert all(d["processStatus"] == "completed" for d in data["documents"])
    assert data["count"] == 3


def test_list_status_filter_no_match(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(
        DOCUMENTS_URL, params={"tenant_id": TENANT_ADMIN_ID, "status_filter": "in_progress"}
    )
    assert response.status_code == 200
    assert response.json()["count"] == 0


def test_list_default_includes_records_without_is_test_run(api_client, ddb_doc_metadata_table):
    """Records written before isTestRun existed (attribute absent) must appear in the default list."""
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "legacy-job-legacy-1.pdf",
            DocumentMetadata.JOB_ID: "legacy-job-1",
            DocumentMetadata.ORIGINAL_FILE_NAME: "legacy.pdf",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.API_KEY_NAME: "test-api-key-name",
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CREATED_AT: "2025-01-01T00:00:00Z",
            # intentionally no IS_TEST_RUN attribute
        }
    )
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(DOCUMENTS_URL, params={"tenant_id": TENANT_ADMIN_ID})
    assert response.status_code == 200
    job_ids = [d["jobId"] for d in response.json()["documents"]]
    assert "legacy-job-1" in job_ids


def test_invalid_cursor_returns_400(api_client, ddb_doc_metadata_table):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(
        DOCUMENTS_URL, params={"tenant_id": TENANT_ADMIN_ID, "cursor": "not-valid!"}
    )
    assert response.status_code == 400
    assert "Invalid cursor" in response.json()["detail"]


##############################################################################
# GET /v1/admin/documents/{job_id} (detail)
##############################################################################


def test_detail_unauthenticated_returns_401(api_client):
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-1")
    assert response.status_code == 401


def test_detail_not_found(api_client, ddb_doc_metadata_table):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/nonexistent-job")
    assert response.status_code == 404


def test_detail_super_admin_can_view_any(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-1")
    assert response.status_code == 200
    data = response.json()
    assert data["jobId"] == "test-job-id-1"
    assert data["fileName"] == "invoice.pdf"
    assert data["processStatus"] == "completed"
    assert data["matchedBlueprint"] == "invoice"


def test_detail_tenant_admin_can_view_own(api_client, seeded_docs):
    override_jwt(TENANT_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-1")
    assert response.status_code == 200
    assert response.json()["tenantId"] == "tenant-admin-id"


def test_detail_tenant_admin_cannot_view_other(api_client, seeded_docs):
    override_jwt(TENANT_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-3")
    assert response.status_code == 404


def test_detail_includes_error_message(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-3")
    assert response.status_code == 200
    data = response.json()
    assert data["errorMessage"] == "Processing timeout"
    assert data["processStatus"] == "failed"


def test_detail_extracted_data(api_client, seeded_docs):
    """Document with fields in V1_API_RESPONSE_JSON."""
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-2")
    assert response.status_code == 200
    body = response.json()
    assert body["fields"]["employeeName"] == {"confidence": 0.95, "value": "John"}
    assert body["fields"]["wages"] == {"confidence": 0.88, "value": "50000"}
    assert body["fieldConfidenceScores"] == [{"employeeName": 0.95}, {"wages": 0.88}]


def test_detail_extracted_data_redacted_values(api_client, seeded_docs):
    """Fields with redacted values still parse correctly."""
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-4")
    assert response.status_code == 200
    assert response.json()["fields"] == {"ssn": {"confidence": 0.99, "value": "<redacted>"}}


def test_detail_extracted_data_nests_dotted_fields(api_client, ddb_doc_metadata_table):
    """Admin detail nests verbatim, dot-separated stored field names for the api_client."""
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "lease-job-nested-1.pdf",
            DocumentMetadata.JOB_ID: "job-nested-1",
            DocumentMetadata.ORIGINAL_FILE_NAME: "lease.pdf",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CREATED_AT: "2026-01-06T00:00:00Z",
            DocumentMetadata.V1_API_RESPONSE_JSON: json.dumps(
                {
                    "jobId": "job-nested-1",
                    "jobStatus": "completed",
                    "fields": {
                        "amount": {"confidence": 0.9, "value": "1"},
                        "payment_details.base_rent": {"confidence": 0.91, "value": "1200"},
                    },
                }
            ),
        }
    )
    override_jwt(SUPER_ADMIN_CLAIMS)

    response = api_client.get(f"{DOCUMENTS_URL}/job-nested-1")

    assert response.status_code == 200
    fields = response.json()["fields"]
    assert fields["amount"] == {"confidence": 0.9, "value": "1"}
    assert fields["payment_details"]["base_rent"]["value"] == "1200"


def test_detail_malformed_json_returns_null(api_client, seeded_docs):
    """Corrupt V1_API_RESPONSE_JSON yields fields: null, not 500."""
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-5")
    assert response.status_code == 200
    assert response.json()["fields"] is None


def test_detail_includes_extraction_method(api_client, ddb_doc_metadata_table):
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "bda-job-extract-method.pdf",
            DocumentMetadata.JOB_ID: "job-extract-method",
            DocumentMetadata.ORIGINAL_FILE_NAME: "bda.pdf",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00Z",
            DocumentMetadata.EXTRACT_METHOD: "bda",
        }
    )
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/job-extract-method")
    assert response.status_code == 200
    assert response.json()["extractionMethod"] == "bda"


def test_detail_extraction_method_absent_returns_none(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-1")
    assert response.status_code == 200
    assert response.json()["extractionMethod"] is None


##############################################################################
# GET /v1/admin/documents/{job_id}/preview
##############################################################################

PREVIEW_URL = "/v1/admin/documents/{job_id}/preview"


@pytest.fixture
def seeded_docs_with_content_type(ddb_doc_metadata_table, monkeypatch, mocker):
    """Seed documents with content_type for preview tests."""
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, "s3://test-bucket/input")
    mocker.patch("documentai_api.utils.s3.s3_service.head_object")

    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "invoice-job-preview-pdf.pdf",
            DocumentMetadata.JOB_ID: "job-preview-pdf",
            DocumentMetadata.ORIGINAL_FILE_NAME: "invoice.pdf",
            DocumentMetadata.ORIGINAL_FILE_NAME_LOWER: "invoice.pdf",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.API_KEY_NAME: "test-api-key-name",
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CONTENT_TYPE: "application/pdf",
            DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00Z",
        }
    )
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "photo-job-preview-img.jpg",
            DocumentMetadata.JOB_ID: "job-preview-img",
            DocumentMetadata.ORIGINAL_FILE_NAME: "photo.jpg",
            DocumentMetadata.ORIGINAL_FILE_NAME_LOWER: "photo.jpg",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.API_KEY_NAME: "test-api-key-name",
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CONTENT_TYPE: "image/jpeg",
            DocumentMetadata.CREATED_AT: "2026-01-02T00:00:00Z",
        }
    )
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "data-job-preview-csv.csv",
            DocumentMetadata.JOB_ID: "job-preview-csv",
            DocumentMetadata.ORIGINAL_FILE_NAME: "data.csv",
            DocumentMetadata.ORIGINAL_FILE_NAME_LOWER: "data.csv",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.API_KEY_NAME: "test-api-key-name",
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CONTENT_TYPE: "text/csv",
            DocumentMetadata.CREATED_AT: "2026-01-03T00:00:00Z",
        }
    )
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "secret-job-preview-other.pdf",
            DocumentMetadata.JOB_ID: "job-preview-other",
            DocumentMetadata.ORIGINAL_FILE_NAME: "secret.pdf",
            DocumentMetadata.ORIGINAL_FILE_NAME_LOWER: "secret.pdf",
            DocumentMetadata.TENANT_ID: "other-tenant",
            DocumentMetadata.API_KEY_NAME: "other-key",
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CONTENT_TYPE: "application/pdf",
            DocumentMetadata.CREATED_AT: "2026-01-04T00:00:00Z",
        }
    )


def test_preview_unauthenticated_returns_401(api_client):
    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-pdf"))
    assert response.status_code == 401


def test_preview_not_found(api_client, ddb_doc_metadata_table, monkeypatch):
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, "s3://test-bucket/input")
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(PREVIEW_URL.format(job_id="nonexistent"))
    assert response.status_code == 404


def test_preview_pdf_returns_presigned_url(api_client, seeded_docs_with_content_type):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-pdf"))
    assert response.status_code == 200
    data = response.json()
    assert "url" in data
    assert data["contentType"] == "application/pdf"
    assert data["expiresIn"] == 300
    assert "test-bucket" in data["url"]
    assert "invoice-job-preview-pdf.pdf" in data["url"]


def test_preview_image_returns_presigned_url(api_client, seeded_docs_with_content_type):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-img"))
    assert response.status_code == 200
    data = response.json()
    assert data["contentType"] == "image/jpeg"
    assert "photo-job-preview-img.jpg" in data["url"]


def test_preview_unsupported_type_returns_422(api_client, seeded_docs_with_content_type):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-csv"))
    assert response.status_code == 422
    assert "Preview not available" in response.json()["detail"]


def test_preview_tenant_admin_can_view_own(api_client, seeded_docs_with_content_type):
    override_jwt(TENANT_ADMIN_CLAIMS)
    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-pdf"))
    assert response.status_code == 200
    assert "url" in response.json()


def test_preview_tenant_admin_cannot_view_other(api_client, seeded_docs_with_content_type):
    override_jwt(TENANT_ADMIN_CLAIMS)
    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-other"))
    assert response.status_code == 404


def test_preview_missing_s3_object_returns_404(api_client, seeded_docs_with_content_type, mocker):
    from botocore.exceptions import ClientError

    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.utils.s3.s3_service.head_object",
        side_effect=ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "Not Found"}}, "HeadObject"
        ),
    )
    mocker.patch(
        "documentai_api.utils.s3.s3_service.get_bucket_lifecycle_configuration",
        return_value={"Rules": []},
    )
    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-pdf"))
    assert response.status_code == 404
    assert "no longer exists" in response.json()["detail"]


def test_preview_missing_s3_object_includes_lifecycle_days(
    api_client, seeded_docs_with_content_type, mocker
):
    from botocore.exceptions import ClientError

    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.utils.s3.s3_service.head_object",
        side_effect=ClientError(
            {"Error": {"Code": "NoSuchKey", "Message": "Not Found"}}, "HeadObject"
        ),
    )
    mocker.patch(
        "documentai_api.utils.s3.s3_service.get_bucket_lifecycle_configuration",
        return_value={
            "Rules": [
                {"Status": "Enabled", "Filter": {"Prefix": "input/"}, "Expiration": {"Days": 30}},
            ]
        },
    )
    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-pdf"))
    assert response.status_code == 404
    assert "30 days" in response.json()["detail"]


def test_preview_s3_throttle_returns_500(api_client, seeded_docs_with_content_type, mocker):
    from botocore.exceptions import ClientError

    override_jwt(SUPER_ADMIN_CLAIMS)
    mocker.patch(
        "documentai_api.utils.s3.s3_service.head_object",
        side_effect=ClientError(
            {"Error": {"Code": "SlowDown", "Message": "Slow Down"}}, "HeadObject"
        ),
    )
    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-pdf"))
    assert response.status_code == 500


def test_preview_logs_audit_event(api_client, seeded_docs_with_content_type, mocker):
    mock_log = mocker.patch("documentai_api.routers.admin_documents.log_event")
    override_jwt(SUPER_ADMIN_CLAIMS)

    response = api_client.get(PREVIEW_URL.format(job_id="job-preview-pdf"))
    assert response.status_code == 200

    mock_log.assert_called_once_with(
        SUPER_ADMIN_CLAIMS,
        action=AuditAction.DOCUMENT_PREVIEW,
        target_type=AuditTargetType.DOCUMENT,
        target_id="job-preview-pdf",
        tenant_id=TENANT_ADMIN_ID,
    )


def test_preview_not_found_does_not_log_audit_event(
    api_client, ddb_doc_metadata_table, monkeypatch, mocker
):
    monkeypatch.setenv(EnvVarNames.DOCUMENTAI_INPUT_LOCATION, "s3://test-bucket/input")
    mock_log = mocker.patch("documentai_api.routers.admin_documents.log_event")
    override_jwt(SUPER_ADMIN_CLAIMS)

    response = api_client.get(PREVIEW_URL.format(job_id="nonexistent"))
    assert response.status_code == 404
    mock_log.assert_not_called()


def test_list_logs_audit_event(api_client, seeded_docs, mocker):
    mock_log = mocker.patch("documentai_api.routers.admin_documents.log_event")
    override_jwt(SUPER_ADMIN_CLAIMS)

    response = api_client.get(f"{DOCUMENTS_URL}?tenant_id={TENANT_ADMIN_ID}")
    assert response.status_code == 200

    mock_log.assert_called_once_with(
        SUPER_ADMIN_CLAIMS,
        action=AuditAction.DOCUMENT_LIST,
        target_type=AuditTargetType.DOCUMENT,
        target_id=TENANT_ADMIN_ID,
        tenant_id=TENANT_ADMIN_ID,
        metadata={"count": 4, "status_filter": None},
    )


def test_get_document_logs_search_and_view(api_client, seeded_docs, mocker):
    mock_log = mocker.patch("documentai_api.routers.admin_documents.log_event")
    override_jwt(SUPER_ADMIN_CLAIMS)

    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-1")
    assert response.status_code == 200

    assert mock_log.call_count == 2
    mock_log.assert_any_call(
        SUPER_ADMIN_CLAIMS,
        action=AuditAction.DOCUMENT_SEARCH,
        target_type=AuditTargetType.DOCUMENT,
        target_id="test-job-id-1",
    )
    mock_log.assert_any_call(
        SUPER_ADMIN_CLAIMS,
        action=AuditAction.DOCUMENT_VIEW,
        target_type=AuditTargetType.DOCUMENT,
        target_id="test-job-id-1",
        tenant_id=TENANT_ADMIN_ID,
    )


def test_get_document_not_found_logs_search_only(api_client, ddb_doc_metadata_table, mocker):
    mock_log = mocker.patch("documentai_api.routers.admin_documents.log_event")
    override_jwt(SUPER_ADMIN_CLAIMS)

    response = api_client.get(f"{DOCUMENTS_URL}/nonexistent-job")
    assert response.status_code == 404

    mock_log.assert_called_once_with(
        SUPER_ADMIN_CLAIMS,
        action=AuditAction.DOCUMENT_SEARCH,
        target_type=AuditTargetType.DOCUMENT,
        target_id="nonexistent-job",
    )


##############################################################################
# Hide sensitive data
##############################################################################


def test_list_hide_sensitive_data_masks_tenant_id(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(
        DOCUMENTS_URL,
        params={"tenant_id": TENANT_ADMIN_ID},
        headers={"X-Hide-Sensitive-Data": "true"},
    )
    assert response.status_code == 200
    docs = response.json()["documents"]
    assert all(d["maskedTenantId"] is not None for d in docs)
    assert all(d["maskedTenantId"] != TENANT_ADMIN_ID for d in docs)


def test_list_no_hide_sensitive_data_omits_masked_tenant_id(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(DOCUMENTS_URL, params={"tenant_id": TENANT_ADMIN_ID})
    assert response.status_code == 200
    assert all(d["maskedTenantId"] is None for d in response.json()["documents"])


def test_detail_hide_sensitive_data_masks_tenant_id(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(
        f"{DOCUMENTS_URL}/test-job-id-1",
        headers={"X-Hide-Sensitive-Data": "true"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["maskedTenantId"] is not None
    assert data["maskedTenantId"] != TENANT_ADMIN_ID


def test_detail_no_hide_sensitive_data_omits_masked_tenant_id(api_client, seeded_docs):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-1")
    assert response.status_code == 200
    assert response.json()["maskedTenantId"] is None


def test_get_document_bounding_box_implies_extracted_data(
    api_client, ddb_doc_metadata_table, mocker
):
    """GET with include_bounding_box=true (without include_extracted_data) calls extract_field_values with both flags."""
    override_jwt(SUPER_ADMIN_CLAIMS)

    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "bbox-test.pdf",
            DocumentMetadata.JOB_ID: "bbox-job-id",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.PROCESS_STATUS: "success",
            DocumentMetadata.CREATED_AT: "2025-01-01T00:00:00+00:00",
            DocumentMetadata.FIELD_CONFIDENCE_SCORES: "[]",
        }
    )

    mock_extract = mocker.patch(
        "documentai_api.routers.admin_documents.extract_field_values",
        return_value={},
    )

    response = api_client.get(f"{DOCUMENTS_URL}/bbox-job-id?include_bounding_box=true")
    assert response.status_code == 200

    # include_bounding_box=true should have promoted include_extracted_data to True
    mock_extract.assert_called_once()
    args = mock_extract.call_args
    # extract_field_values(record, include_extracted_data=True, include_bounding_box=True)
    assert args[0][1] is True  # include_extracted_data
    assert args[0][2] is True  # include_bounding_box


##############################################################################
# response_code field
##############################################################################


def test_list_includes_response_code(api_client, seeded_docs):
    """test-job-id-1 has RESPONSE_CODE: 000; it should appear in the list response."""
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(DOCUMENTS_URL, params={"tenant_id": TENANT_ADMIN_ID})
    assert response.status_code == 200
    docs = {d["jobId"]: d for d in response.json()["documents"]}
    assert docs["test-job-id-1"]["responseCode"] == "000"
    assert docs["test-job-id-2"]["responseCode"] is None


@pytest.mark.parametrize(
    ("job_id", "expected"),
    [
        ("test-job-id-1", "000"),
        ("test-job-id-2", None),
    ],
)
def test_detail_response_code(api_client, seeded_docs, job_id, expected):
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/{job_id}")
    assert response.status_code == 200
    assert response.json()["responseCode"] == expected


##############################################################################
# v1ApiResponseJson fallback when S3 output is absent
##############################################################################


@pytest.mark.parametrize(
    ("extract_return", "present_field", "absent_field"),
    [
        ({}, "employeeName", None),
        ({"fresh": {"value": "new", "confidence": 0.99}}, "fresh", "employeeName"),
    ],
)
def test_detail_v1_json_fallback(
    api_client, seeded_docs, mocker, extract_return, present_field, absent_field
):
    """Falls back to v1ApiResponseJson when extract returns {}; prefers extracted data otherwise."""
    mocker.patch(
        "documentai_api.routers.admin_documents.extract_field_values",
        return_value=extract_return,
    )
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(
        f"{DOCUMENTS_URL}/test-job-id-2",
        params={"include_extracted_data": True},
    )
    assert response.status_code == 200
    fields = response.json()["fields"]
    assert present_field in fields
    if absent_field:
        assert absent_field not in fields


##############################################################################
# cost_estimate field
##############################################################################


def test_detail_cost_estimate_parsed(api_client, ddb_doc_metadata_table):
    """EstimatedCost DDB map is parsed into a structured costEstimate list."""
    from decimal import Decimal

    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "cost-job-cost-1.pdf",
            DocumentMetadata.JOB_ID: "job-cost-1",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00Z",
            DocumentMetadata.ESTIMATED_COST: {
                "bda#extraction#customOutput#pages": Decimal("0.04"),
                "us.amazon.nova-lite-v1:0#extraction#crop#in": Decimal("0.00014616"),
                "us.amazon.nova-lite-v1:0#extraction#crop#out": Decimal("0.00000720"),
            },
            DocumentMetadata.PAGES_BY_SERVICE: {
                "bda#extraction#customOutput#pages": Decimal(1),
            },
            DocumentMetadata.TOKENS_BY_MODEL: {
                "us.amazon.nova-lite-v1:0#extraction#crop#in": Decimal(1220),
                "us.amazon.nova-lite-v1:0#extraction#crop#out": Decimal(60),
            },
        }
    )
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/job-cost-1")
    assert response.status_code == 200
    data = response.json()
    entries = {f"{e['pipelineStep']}#{e['operation']}#{e['unit']}": e for e in data["costEstimate"]}
    assert entries["extraction#customOutput#pages"]["name"] == "bda"
    assert entries["extraction#customOutput#pages"]["type"] == "service"
    assert entries["extraction#customOutput#pages"]["costUsd"] == pytest.approx(0.04)
    assert entries["extraction#customOutput#pages"]["quantity"] == 1
    assert entries["extraction#crop#in"]["type"] == "model"
    assert entries["extraction#crop#in"]["quantity"] == 1220
    assert entries["extraction#crop#out"]["quantity"] == 60
    assert entries["extraction#crop#out"]["costUsd"] == pytest.approx(0.00000720)
    # totalCostUsd matches sum_estimated_cost
    assert data["totalCostUsd"] == pytest.approx(0.04 + 0.00014616 + 0.00000720)


def test_detail_cost_estimate_absent_returns_none(api_client, seeded_docs):
    """CostEstimate is None when estimatedCost is not present in the DDB record."""
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/test-job-id-1")
    assert response.status_code == 200
    assert response.json()["costEstimate"] is None
    assert response.json()["totalCostUsd"] is None


def test_detail_cost_estimate_empty_map_is_zero_not_absent(api_client, ddb_doc_metadata_table):
    """An empty estimatedCost map means tracked with nothing billed: $0, not "no data"."""
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "cost-job-empty.pdf",
            DocumentMetadata.JOB_ID: "job-cost-empty",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00Z",
            DocumentMetadata.ESTIMATED_COST: {},
        }
    )
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/job-cost-empty")
    assert response.status_code == 200
    data = response.json()
    assert data["costEstimate"] == []
    assert data["totalCostUsd"] == 0.0


def test_detail_cost_estimate_skips_malformed_keys(api_client, ddb_doc_metadata_table):
    """Keys that don't match LlmTokenKey or ServiceCostKey format are silently skipped.

    The total is still correct via totalCostUsd (sum_estimated_cost counts every value).
    """
    from decimal import Decimal

    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "cost-job-cost-2.pdf",
            DocumentMetadata.JOB_ID: "job-cost-2",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00Z",
            DocumentMetadata.ESTIMATED_COST: {
                "bda#extraction#customOutput#pages": Decimal("0.04"),
                "bad-key": Decimal("0.01"),
                "also#bad": Decimal("0.01"),
            },
        }
    )
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/job-cost-2")
    assert response.status_code == 200
    data = response.json()
    # only the well-formed key appears as a line item
    assert len(data["costEstimate"]) == 1
    assert data["costEstimate"][0]["name"] == "bda"
    # totalCostUsd still counts every value
    assert data["totalCostUsd"] == pytest.approx(0.06)


def test_detail_cost_estimate_non_numeric_value_does_not_500(api_client, ddb_doc_metadata_table):
    """A non-numeric value in estimatedCost is treated as 0 rather than raising."""
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "cost-job-cost-3.pdf",
            DocumentMetadata.JOB_ID: "job-cost-3",
            DocumentMetadata.TENANT_ID: TENANT_ADMIN_ID,
            DocumentMetadata.PROCESS_STATUS: "completed",
            DocumentMetadata.CREATED_AT: "2026-01-01T00:00:00Z",
            DocumentMetadata.ESTIMATED_COST: {
                "bda#extraction#customOutput#pages": "not-a-number",
            },
        }
    )
    override_jwt(SUPER_ADMIN_CLAIMS)
    response = api_client.get(f"{DOCUMENTS_URL}/job-cost-3")
    assert response.status_code == 200
    data = response.json()
    assert data["totalCostUsd"] == 0.0
