from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from freezegun import freeze_time

from documentai_api.constants.processing import (
    ExtractMethod,
    PipelineOperation,
    PipelineStep,
    ProcessStatus,
)
from documentai_api.dtos.classification import ClassificationData
from documentai_api.dtos.ddb import InitialDdbRecord, PreClassificationDdbFields, UpdateDdbRecord
from documentai_api.dtos.llm_usage import LlmTokenUsage
from documentai_api.dtos.processing import InternalApiResponse
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils import ddb as ddb_util
from documentai_api.utils.response_codes import ResponseCodes


@pytest.mark.parametrize("has_extraction_started_at", [True, False])
@freeze_time("2026-01-01 12:00:15+00:00")
def test_build_completion_timing(has_extraction_started_at, ddb_doc_metadata_table, mocker):
    """Test completion timing updates."""
    ddb_record = {
        DocumentMetadata.FILE_NAME: "test-file",
        DocumentMetadata.CREATED_AT: datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC).isoformat(),
    }

    if has_extraction_started_at:
        ddb_record[DocumentMetadata.EXTRACTION_STARTED_AT] = datetime(
            2026, 1, 1, 12, 0, 5, tzinfo=UTC
        ).isoformat()

    ddb_doc_metadata_table.put_item(Item=ddb_record)

    mock_get_modified = mocker.patch("documentai_api.utils.ddb.s3_service.get_last_modified_at")
    mock_get_modified.return_value = datetime(2026, 1, 1, 12, 0, 15, tzinfo=UTC)

    bda_output_s3_uri = "s3://bucket/key/job_metadata.json" if has_extraction_started_at else None
    updates, values = ddb_util._build_completion_timing("test-file", bda_output_s3_uri)

    if has_extraction_started_at:
        assert any(DocumentMetadata.EXTRACTION_COMPLETED_AT in u for u in updates)
        assert any(DocumentMetadata.PROCESSED_DATE in u for u in updates)
        assert ":extractionCompletedAt" in values
        assert ":processedDate" in values
        assert values[":totalProcessingTime"] == Decimal("15.0")
        assert values[":extractionProcessingTime"] == Decimal("10.0")
        mock_get_modified.assert_called_once_with("bucket", "key/job_metadata.json")
        # bda* timing fields must NOT be written
        assert not any(DocumentMetadata.BDA_COMPLETED_AT in u for u in updates)
        assert not any(DocumentMetadata.BDA_PROCESSING_TIME_SECONDS in u for u in updates)
        assert ":bdaCompletedAt" not in values
        assert ":bdaProcessingTime" not in values
    else:
        assert updates == []
        assert values == {}
        mock_get_modified.assert_not_called()


@pytest.mark.parametrize(
    "status",
    [
        ProcessStatus.STARTED,
        ProcessStatus.SUCCESS,
        ProcessStatus.FAILED,
        ProcessStatus.PENDING_IMAGE_OPTIMIZATION,
    ],
)
@freeze_time("2026-01-01 12:00:10+00:00")
def test_build_timing_updates(status, ddb_doc_metadata_table, mocker):
    """Test timing updates for different statuses."""
    ddb_record = {
        DocumentMetadata.FILE_NAME: "test-file",
        DocumentMetadata.CREATED_AT: datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC).isoformat(),
    }

    if status in [ProcessStatus.SUCCESS, ProcessStatus.FAILED]:
        ddb_record[DocumentMetadata.EXTRACTION_STARTED_AT] = datetime(
            2026, 1, 1, 12, 0, 5, tzinfo=UTC
        ).isoformat()

    ddb_doc_metadata_table.put_item(Item=ddb_record)

    mock_get_modified = mocker.patch("documentai_api.utils.ddb.s3_service.get_last_modified_at")

    bda_output_s3_uri = (
        "s3://bucket/key/result.json"
        if status in [ProcessStatus.SUCCESS, ProcessStatus.FAILED]
        else None
    )

    if bda_output_s3_uri:
        mock_get_modified.return_value = datetime(2026, 1, 1, 12, 0, 10, tzinfo=UTC)

    updates, values = ddb_util._build_timing_updates("test-file", status, bda_output_s3_uri)

    if status == ProcessStatus.STARTED:
        assert DocumentMetadata.EXTRACTION_STARTED_AT in updates
        assert DocumentMetadata.EXTRACTION_WAIT_TIME_SECONDS in updates
        assert DocumentMetadata.EXTRACTION_COMPLETED_AT not in updates
        assert DocumentMetadata.PROCESSED_DATE not in updates
        assert values[":extractionWaitTimeSeconds"] == Decimal("10.0")
        # bda* timing fields must NOT be written
        assert DocumentMetadata.BDA_STARTED_AT not in updates
        assert ":bdaStartedAt" not in values
    elif status in [ProcessStatus.SUCCESS, ProcessStatus.FAILED]:
        assert DocumentMetadata.EXTRACTION_COMPLETED_AT in updates
        assert DocumentMetadata.PROCESSED_DATE in updates
        assert DocumentMetadata.EXTRACTION_STARTED_AT not in updates
        assert DocumentMetadata.EXTRACTION_WAIT_TIME_SECONDS not in updates
        assert values[":totalProcessingTime"] == Decimal("10.0")
        assert values[":extractionProcessingTime"] == Decimal("5.0")
        # bda* timing fields must NOT be written
        assert DocumentMetadata.BDA_COMPLETED_AT not in updates
        assert DocumentMetadata.BDA_PROCESSING_TIME_SECONDS not in updates
        assert ":bdaCompletedAt" not in values
        assert ":bdaProcessingTime" not in values
    else:
        assert updates == ""
        assert values == {}


@pytest.mark.parametrize(
    ("internal_api_response", "v1_api_response", "bda_invocation_arn", "error_message"),
    [
        # all parameters populated. tests all 'if' paths
        (
            InternalApiResponse(
                validation_passed=True,
                document_category="income",
                matched_document_class="paystub",
                response_code=ResponseCodes.SUCCESS,
                response_message="Success",
            ),
            {"result": 200},
            "arn:aws:bedrock-data-automation:us-east-1:123:job/abc",
            "Test error message",
        ),
        # all parameters None/empty tests 'if' paths not executed
        (None, None, None, None),
    ],
)
def test_build_update_expression(
    internal_api_response, v1_api_response, bda_invocation_arn, error_message
):
    """Test update expression building."""
    data = ClassificationData(
        bda_output_s3_uri="s3://bucket/key",
        matched_blueprint_name="test-blueprint",
        matched_blueprint_confidence=0.95,
    )

    expr, values = ddb_util._build_update_expression(
        status=ProcessStatus.SUCCESS.value,
        data=data,
        internal_api_response=internal_api_response,
        v1_api_response=v1_api_response,
        extraction_method=ExtractMethod.BDA,
        bda_invocation_arn=bda_invocation_arn,
        error_message=error_message,
    )

    # confirm base fields are always present
    assert "SET" in expr
    assert DocumentMetadata.PROCESS_STATUS in expr
    assert ":processStatus" in values
    assert values[":processStatus"] == ProcessStatus.SUCCESS.value

    # verify attributes exist in update if populated, else attribute should not be present
    if internal_api_response:
        assert DocumentMetadata.RESPONSE_CODE in expr
        assert ":responseCode" in values
    else:
        assert DocumentMetadata.RESPONSE_CODE not in expr
        assert ":responseCode" not in values

    if v1_api_response:
        assert DocumentMetadata.V1_API_RESPONSE_JSON in expr
        assert ":v1ResponseJson" in values
    else:
        assert DocumentMetadata.V1_API_RESPONSE_JSON not in expr
        assert ":v1ResponseJson" not in values

    if bda_invocation_arn:
        assert DocumentMetadata.BDA_INVOCATION_ARN in expr
        assert ":bdaInvocationArn" in values
        assert DocumentMetadata.BDA_REGION_USED in expr
        assert ":bdaRegion" in values
    else:
        assert DocumentMetadata.BDA_INVOCATION_ARN not in expr
        assert ":bdaInvocationArn" not in values
        assert DocumentMetadata.BDA_REGION_USED not in expr
        assert ":bdaRegion" not in values

    if error_message:
        assert DocumentMetadata.ERROR_MESSAGE in expr
        assert ":errorMessage" in values
    else:
        assert DocumentMetadata.ERROR_MESSAGE not in expr
        assert ":errorMessage" not in values


def test_execute_ddb_update(ddb_doc_metadata_table):
    object_key = "table-key"
    item = {DocumentMetadata.FILE_NAME: object_key, "foo": "bar"}
    ddb_doc_metadata_table.put_item(Item=item)

    update_expression = "SET foo = :status"
    expression_values = {":status": "test"}

    ddb_util._execute_ddb_update(object_key, update_expression, expression_values)

    ddb_record = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert ddb_record["foo"] == "test"


@pytest.mark.parametrize("user_provided_document_category", ["income", None])
def test_get_user_provided_document_category(
    ddb_doc_metadata_table: Any, user_provided_document_category: str | None
) -> None:
    item = {
        DocumentMetadata.FILE_NAME: "test-file",
        DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY: user_provided_document_category,
    }
    ddb_doc_metadata_table.put_item(Item=item)

    category = ddb_util.get_user_provided_document_category("test-file")
    assert category == user_provided_document_category


def test_get_user_provided_document_category_returns_none_when_absent(ddb_doc_metadata_table):
    """A record without the category attribute yields None (no sentinel written)."""
    item = {DocumentMetadata.FILE_NAME: "test-file"}
    ddb_doc_metadata_table.put_item(Item=item)

    assert ddb_util.get_user_provided_document_category("test-file") is None


def test_get_user_provided_document_category_returns_free_form_value(ddb_doc_metadata_table):
    """Tenant-defined free-form categories are returned as-is (no allowlist)."""
    item = {
        DocumentMetadata.FILE_NAME: "test-file",
        DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY: "free-form-category",
    }
    ddb_doc_metadata_table.put_item(Item=item)

    assert ddb_util.get_user_provided_document_category("test-file") == "free-form-category"


def test_get_ddb_record(ddb_doc_metadata_table):
    item = {
        DocumentMetadata.FILE_NAME: "test-file",
        DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY: "income",
        DocumentMetadata.PROCESS_STATUS: "completed",
    }
    ddb_doc_metadata_table.put_item(Item=item)

    ddb_record = ddb_util.get_ddb_record("test-file")

    assert ddb_record is not None
    for k, v in item.items():
        assert ddb_record[k] == v


def test_get_ddb_by_job_id(ddb_doc_metadata_table):
    """Test getting DDB record by job ID."""
    job_id = "job-123"
    file_name = "test-file"
    ddb_record = {DocumentMetadata.JOB_ID: job_id, DocumentMetadata.FILE_NAME: file_name}
    ddb_doc_metadata_table.put_item(Item=ddb_record)

    result = ddb_util.get_ddb_by_job_id(job_id)

    assert result is not None
    for k, v in ddb_record.items():
        assert result[k] == v


@pytest.mark.parametrize(
    ("status", "has_timing"),
    [
        (ProcessStatus.SUCCESS.value, True),
        (ProcessStatus.STARTED.value, True),
        (ProcessStatus.NOT_STARTED.value, False),
    ],
)
def test_update_ddb(status, has_timing, ddb_doc_metadata_table, mocker):
    """Test DDB update."""
    internal_response = InternalApiResponse(
        validation_passed=True,
        document_category="income",
        matched_document_class="paystub",
        response_code=ResponseCodes.SUCCESS,
        response_message="Success",
    )
    data = ClassificationData(matched_document_class="paystub")

    mock_timing = mocker.patch("documentai_api.utils.ddb._build_timing_updates")
    mock_timing.return_value = ("timing = :t", {":t": "val"}) if has_timing else ("", {})

    object_key = "test-file"

    ddb_util.update_ddb(
        UpdateDdbRecord(
            object_key=object_key, status=status, internal_api_response=internal_response, data=data
        )
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == status

    if has_timing:
        assert item["timing"] == "val"


def test_update_ddb_writes_pages_sent_and_result_processor_started_at(
    ddb_doc_metadata_table, mocker
):
    """update_ddb with pages_sent_to_bda and result_processor_started_at writes both."""
    mocker.patch("documentai_api.utils.ddb._build_timing_updates", return_value=("", {}))

    object_key = "update-ddb-new-fields"

    ddb_util.update_ddb(
        UpdateDdbRecord(
            object_key=object_key,
            status=ProcessStatus.STARTED,
            pages_sent_to_bda=3,
            result_processor_started_at="2026-01-01T12:00:05+00:00",
        )
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.PAGES_SENT_TO_BDA] == 3
    assert item[DocumentMetadata.RESULT_PROCESSOR_STARTED_AT] == "2026-01-01T12:00:05+00:00"


def test_upsert_ddb(ddb_doc_metadata_table, mocker):
    """Test DDB insert with all fields."""
    mock_raw_metrics = mocker.MagicMock()
    mock_raw_metrics.to_json_dict.return_value = {"raw": "data"}
    mock_normalized_metrics = mocker.MagicMock()
    mock_normalized_metrics.to_json_dict.return_value = {"normalized": "data"}

    internal_response = InternalApiResponse(
        validation_passed=True,
        document_category="income",
        matched_document_class="paystub",
        response_code=ResponseCodes.SUCCESS,
        response_message="Success",
    )

    object_key = "test-file"

    ddb_util.upsert_ddb(
        InitialDdbRecord(
            object_key=object_key,
            original_file_name="original-test.pdf",
            user_provided_document_category="income",
            process_status=ProcessStatus.NOT_STARTED.value,
            internal_api_response=internal_response,
            file_size_bytes=1024,
            content_type="application/pdf",
            pages_detected=5,
            job_id="job-123",
            trace_id="trace-456",
            is_password_protected=True,
            is_document_blurry=False,
            pre_classification=PreClassificationDdbFields(
                document_type="W2",
                confidence=0.98,
            ),
            external_document_id="ext-doc-789",
            external_system_id="ext-sys-abc",
            ai_consent_flag=True,
        )
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]

    # base fields
    assert item[DocumentMetadata.FILE_NAME] == "test-file"
    assert item[DocumentMetadata.USER_PROVIDED_DOCUMENT_CATEGORY] == "income"
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.NOT_STARTED.value
    assert item[DocumentMetadata.FILE_SIZE_BYTES] == 1024
    assert item[DocumentMetadata.CONTENT_TYPE] == "application/pdf"
    assert DocumentMetadata.CREATED_AT in item
    assert DocumentMetadata.UPDATED_AT in item

    # optional fields
    assert item[DocumentMetadata.PAGES_DETECTED] == 5
    assert item[DocumentMetadata.JOB_ID] == "job-123"
    assert item[DocumentMetadata.TRACE_ID] == "trace-456"
    assert item[DocumentMetadata.IS_PASSWORD_PROTECTED] is True
    assert item[DocumentMetadata.IS_DOCUMENT_BLURRY] is False
    assert item[DocumentMetadata.PRECLASSIFICATION_CATEGORY] == "W2"
    assert item[DocumentMetadata.PRECLASSIFICATION_CONFIDENCE] == Decimal("0.98")

    # external fields
    assert item[DocumentMetadata.EXTERNAL_DOCUMENT_ID] == "ext-doc-789"
    assert item[DocumentMetadata.EXTERNAL_SYSTEM_ID] == "ext-sys-abc"
    assert item[DocumentMetadata.AI_CONSENT_FLAG] is True

    # ttl stamped ~180 days out as an integer epoch
    ttl = item[DocumentMetadata.TIME_TO_LIVE]
    assert isinstance(ttl, Decimal)  # DynamoDB returns numbers as Decimal
    assert ttl % 1 == 0
    expected = int(datetime.now(UTC).timestamp()) + 180 * 24 * 60 * 60
    assert abs(int(ttl) - expected) < 600  # within 10 minutes


@freeze_time("2026-01-01 12:00:00+00:00")
def test_upsert_ddb_ttl_fixed_from_creation(ddb_doc_metadata_table):
    """TTL is stamped once at create and preserved on later upserts (not extended)."""
    object_key = "ttl-fixed-file"

    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="f.pdf"))
    created_ttl = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"][
        DocumentMetadata.TIME_TO_LIVE
    ]

    # a later upsert (simulated 5 days on) must not move the ttl
    with freeze_time("2026-01-06 12:00:00+00:00"):
        ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="f.pdf"))

    later_ttl = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"][
        DocumentMetadata.TIME_TO_LIVE
    ]
    assert later_ttl == created_ttl


def test_upsert_ddb_consent_set_once_not_overwritten(ddb_doc_metadata_table):
    """AiConsentFlag is stamped on create and preserved on later upserts.

    A caller that opts out (False) at initial insert must not be silently
    flipped back to the True default by a later upsert that omits consent.
    """
    object_key = "consent-fixed-file"

    # initial insert opts out
    ddb_util.upsert_ddb(
        InitialDdbRecord(object_key=object_key, original_file_name="f.pdf", ai_consent_flag=False)
    )
    assert (
        ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"][
            DocumentMetadata.AI_CONSENT_FLAG
        ]
        is False
    )

    # a later upsert that omits consent (defaults True) must not overwrite it
    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="f.pdf"))
    assert (
        ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"][
            DocumentMetadata.AI_CONSENT_FLAG
        ]
        is False
    )


def test_upsert_ddb_filename_not_overwritten(ddb_doc_metadata_table):
    """OriginalFileName set on first insert is preserved on subsequent upserts.

    The processor upserts after reading S3 metadata. If the API already wrote
    the real name, the processor's decoded-metadata value must not overwrite it.
    """
    object_key = "filename-fixed-file"

    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="real name.pdf"))
    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="overwrite.pdf"))

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.ORIGINAL_FILE_NAME] == "real name.pdf"
    assert item[DocumentMetadata.ORIGINAL_FILE_NAME_LOWER] == "real name.pdf"


def test_upsert_ddb_filename_written_on_first_insert(ddb_doc_metadata_table):
    """OriginalFileName is written when the record doesn't exist yet."""
    object_key = "filename-new-file"

    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="new name.pdf"))

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.ORIGINAL_FILE_NAME] == "new name.pdf"
    assert item[DocumentMetadata.ORIGINAL_FILE_NAME_LOWER] == "new name.pdf"


def test_upsert_ddb_consent_defaults_true(ddb_doc_metadata_table):
    """AiConsentFlag defaults to True when the caller omits it."""
    object_key = "consent-default-file"

    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="f.pdf"))

    assert (
        ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"][
            DocumentMetadata.AI_CONSENT_FLAG
        ]
        is True
    )


def test_upsert_ddb_required_bools_always_written(ddb_doc_metadata_table):
    """isPasswordProtected/isDocumentBlurry always exist, defaulting to False.

    Callers that omit them must still get the attributes written (False), not
    a sparse item missing them.
    """
    object_key = "required-bools-file"

    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="f.pdf"))

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.IS_PASSWORD_PROTECTED] is False
    assert item[DocumentMetadata.IS_DOCUMENT_BLURRY] is False


def test_upsert_ddb_cold_start_false_persists(ddb_doc_metadata_table):
    """is_document_processor_cold_start=False is written (not dropped as falsy).

    _apply_ddb_fields skips None but must NOT skip False - the attribute should
    appear in DDB with value False.
    """
    object_key = "cold-start-false"

    ddb_util.upsert_ddb(
        InitialDdbRecord(
            object_key=object_key,
            original_file_name="f.pdf",
            is_document_processor_cold_start=False,
            document_processor_started_at="2026-01-01T12:00:00+00:00",
        )
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.IS_DOCUMENT_PROCESSOR_COLD_START] is False
    assert item[DocumentMetadata.DOCUMENT_PROCESSOR_STARTED_AT] == "2026-01-01T12:00:00+00:00"


def test_upsert_ddb_cold_start_true_persists(ddb_doc_metadata_table):
    """is_document_processor_cold_start=True is also written."""
    object_key = "cold-start-true"

    ddb_util.upsert_ddb(
        InitialDdbRecord(
            object_key=object_key,
            original_file_name="f.pdf",
            is_document_processor_cold_start=True,
        )
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.IS_DOCUMENT_PROCESSOR_COLD_START] is True


# =============================================================================
# mark_document_deleted
# =============================================================================


@pytest.mark.parametrize("deletion_type", ["soft", "hard"])
def test_mark_document_deleted(deletion_type, ddb_doc_metadata_table):
    """mark_document_deleted sets status=DELETED, deletionType, and updatedAt."""
    from documentai_api.constants.processing import DeletionType

    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "delete-test",
            DocumentMetadata.PROCESS_STATUS: ProcessStatus.SUCCESS.value,
        }
    )

    ddb_util.mark_document_deleted("delete-test", DeletionType(deletion_type))

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "delete-test"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.DELETED.value
    assert item[DocumentMetadata.DELETION_TYPE] == deletion_type
    assert DocumentMetadata.UPDATED_AT in item


# =============================================================================
# Metrics enqueue policy
# =============================================================================


@pytest.mark.parametrize(
    ("status", "should_enqueue"),
    [(s, ProcessStatus.is_classified(s)) for s in ProcessStatus],
)
def test_update_ddb_metrics_enqueue_policy(
    status, should_enqueue, ddb_doc_metadata_table, mocker, monkeypatch
):
    """Metrics enqueue for classified (terminal) statuses, never for in-progress."""
    monkeypatch.setenv("DDB_METRICS_INPUT_QUEUE_URL", "https://sqs.us-east-1.amazonaws.com/queue")
    mocker.patch("documentai_api.utils.ddb._build_timing_updates", return_value=("", {}))
    mock_sqs = mocker.patch("documentai_api.services.sqs.send_message")

    ddb_util.update_ddb(UpdateDdbRecord(object_key="metrics-policy-test", status=status))

    if should_enqueue:
        mock_sqs.assert_called_once()
    else:
        mock_sqs.assert_not_called()


@pytest.mark.parametrize(
    ("status", "should_enqueue"),
    [(s, ProcessStatus.is_classified(s)) for s in ProcessStatus],
)
def test_upsert_ddb_metrics_enqueue_policy(
    status, should_enqueue, ddb_doc_metadata_table, mocker, monkeypatch
):
    """Metrics enqueue for classified (terminal) statuses, never for in-progress."""
    monkeypatch.setenv("DDB_METRICS_INPUT_QUEUE_URL", "https://sqs.us-east-1.amazonaws.com/queue")
    mock_sqs = mocker.patch("documentai_api.services.sqs.send_message")

    ddb_util.upsert_ddb(
        InitialDdbRecord(
            object_key="metrics-upsert-test",
            original_file_name="test.pdf",
            process_status=status.value,
        )
    )

    if should_enqueue:
        mock_sqs.assert_called_once()
    else:
        mock_sqs.assert_not_called()


@pytest.mark.parametrize(
    ("status", "should_enqueue"),
    [
        (ProcessStatus.SUCCESS, True),
        (ProcessStatus.FAILED, True),
        (ProcessStatus.MALWARE_DETECTED, True),
        (ProcessStatus.PASSWORD_PROTECTED, True),
        (ProcessStatus.NO_DOCUMENT_DETECTED, True),
        (ProcessStatus.STARTED, False),
        (ProcessStatus.NOT_STARTED, False),
        (ProcessStatus.PENDING_IMAGE_OPTIMIZATION, False),
    ],
)
def test_metrics_enqueue_contract(
    status, should_enqueue, ddb_doc_metadata_table, mocker, monkeypatch
):
    """Hardcoded contract: these specific statuses must always enqueue (or not).

    Independent of is_classified - fails loudly if the predicate changes.
    """
    monkeypatch.setenv("DDB_METRICS_INPUT_QUEUE_URL", "https://sqs.us-east-1.amazonaws.com/queue")
    mocker.patch("documentai_api.utils.ddb._build_timing_updates", return_value=("", {}))
    mock_sqs = mocker.patch("documentai_api.services.sqs.send_message")

    ddb_util.update_ddb(UpdateDdbRecord(object_key="metrics-contract-test", status=status))

    if should_enqueue:
        mock_sqs.assert_called_once()
    else:
        mock_sqs.assert_not_called()


@pytest.mark.parametrize(
    ("upload_source", "expected"),
    [
        ("mobile", "mobile"),
        ("desktop", "desktop"),
        (None, None),
    ],
)
def test_upsert_ddb_upload_source_persists(ddb_doc_metadata_table, upload_source, expected):
    """upload_source is written to DDB when set; absent when None."""
    object_key = f"upload-source-{upload_source}"
    ddb_util.upsert_ddb(
        InitialDdbRecord(
            object_key=object_key, original_file_name="f.pdf", upload_source=upload_source
        )
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    if expected is None:
        assert DocumentMetadata.UPLOAD_SOURCE not in item
    else:
        assert item[DocumentMetadata.UPLOAD_SOURCE] == expected


# =============================================================================
# is_standard_form
# =============================================================================


def test_upsert_ddb_is_standard_form_true(ddb_doc_metadata_table):
    """is_standard_form=True is written to DDB."""
    object_key = "standard-form-true"
    ddb_util.upsert_ddb(
        InitialDdbRecord(object_key=object_key, original_file_name="f.pdf", is_standard_form=True)
    )
    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.IS_STANDARD_FORM] is True


def test_upsert_ddb_is_standard_form_false(ddb_doc_metadata_table):
    """is_standard_form=False is always written (not absent) when omitted."""
    object_key = "standard-form-false"
    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="f.pdf"))
    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.IS_STANDARD_FORM] is False


# =============================================================================
# write_tokens_by_model
# =============================================================================


def test_write_tokens_by_model_creates_entry(ddb_doc_metadata_table):
    """First write creates flat #in/#out keys in tokensByModel."""
    object_key = "tokens-create"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {},
            DocumentMetadata.ESTIMATED_COST: {},
        }
    )

    ddb_util.write_tokens_by_model(
        object_key,
        "us.amazon.nova-pro-v1:0",
        PipelineStep.PRECLASSIFICATION,
        PipelineOperation.CLASSIFICATION,
        100,
        50,
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    tokens = item[DocumentMetadata.TOKENS_BY_MODEL]
    stem = f"us.amazon.nova-pro-v1:0#{PipelineStep.PRECLASSIFICATION}#{PipelineOperation.CLASSIFICATION}"
    assert tokens[f"{stem}#in"] == Decimal(100)
    assert tokens[f"{stem}#out"] == Decimal(50)


def test_write_tokens_by_model_rounds_cost(ddb_doc_metadata_table):
    """Float noise is dropped: 24 Nova Pro output tokens is $0.0000768, not ...0000001."""
    object_key = "tokens-cost-rounding"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {},
            DocumentMetadata.ESTIMATED_COST: {},
        }
    )

    ddb_util.write_tokens_by_model(
        object_key,
        "us.amazon.nova-pro-v1:0",
        PipelineStep.PRECLASSIFICATION,
        PipelineOperation.BLUEPRINT_MATCH,
        0,
        24,
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    stem = f"us.amazon.nova-pro-v1:0#{PipelineStep.PRECLASSIFICATION}#{PipelineOperation.BLUEPRINT_MATCH}"
    assert item[DocumentMetadata.ESTIMATED_COST][f"{stem}#out"] == Decimal("0.0000768")


def test_write_tokens_by_model_accumulates_same_key(ddb_doc_metadata_table):
    """Two writes to the same token key stem add up rather than overwrite."""
    object_key = "tokens-add"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {},
            DocumentMetadata.ESTIMATED_COST: {},
        }
    )

    ddb_util.write_tokens_by_model(
        object_key,
        "us.amazon.nova-pro-v1:0",
        PipelineStep.PRECLASSIFICATION,
        PipelineOperation.CLASSIFICATION,
        100,
        50,
    )
    ddb_util.write_tokens_by_model(
        object_key,
        "us.amazon.nova-pro-v1:0",
        PipelineStep.PRECLASSIFICATION,
        PipelineOperation.CLASSIFICATION,
        200,
        75,
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    tokens = item[DocumentMetadata.TOKENS_BY_MODEL]
    stem = f"us.amazon.nova-pro-v1:0#{PipelineStep.PRECLASSIFICATION}#{PipelineOperation.CLASSIFICATION}"
    assert tokens[f"{stem}#in"] == Decimal(300)
    assert tokens[f"{stem}#out"] == Decimal(125)

    assert ddb_util.get_token_usage_by_reason(object_key) == [
        LlmTokenUsage(
            "us.amazon.nova-pro-v1:0",
            PipelineStep.PRECLASSIFICATION,
            PipelineOperation.CLASSIFICATION,
            input_tokens=300,
            output_tokens=125,
        )
    ]


def test_write_tokens_by_model_accumulates_same_model(ddb_doc_metadata_table):
    """Different reasons under the same model get separate token key stems."""
    object_key = "tokens-accumulate"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {},
            DocumentMetadata.ESTIMATED_COST: {},
        }
    )

    ddb_util.write_tokens_by_model(
        object_key,
        "us.amazon.nova-pro-v1:0",
        PipelineStep.PRECLASSIFICATION,
        PipelineOperation.CLASSIFICATION,
        100,
        50,
    )
    ddb_util.write_tokens_by_model(
        object_key,
        "us.amazon.nova-pro-v1:0",
        PipelineStep.PRECLASSIFICATION,
        PipelineOperation.BLUEPRINT_MATCH,
        200,
        75,
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    tokens = item[DocumentMetadata.TOKENS_BY_MODEL]
    c1 = f"us.amazon.nova-pro-v1:0#{PipelineStep.PRECLASSIFICATION}#{PipelineOperation.CLASSIFICATION}"
    c2 = f"us.amazon.nova-pro-v1:0#{PipelineStep.PRECLASSIFICATION}#{PipelineOperation.BLUEPRINT_MATCH}"
    assert tokens[f"{c1}#in"] == Decimal(100)
    assert tokens[f"{c2}#in"] == Decimal(200)


def test_write_tokens_by_model_separate_keys_per_model(ddb_doc_metadata_table):
    """Different model IDs produce separate token key stems."""
    object_key = "tokens-separate"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {},
            DocumentMetadata.ESTIMATED_COST: {},
        }
    )

    ddb_util.write_tokens_by_model(
        object_key,
        "us.amazon.nova-pro-v1:0",
        PipelineStep.EXTRACTION,
        PipelineOperation.OCR_MAPPING,
        100,
        50,
    )
    ddb_util.write_tokens_by_model(
        object_key,
        "us.amazon.nova-lite-v1:0",
        PipelineStep.PRECLASSIFICATION,
        PipelineOperation.CLASSIFICATION,
        200,
        75,
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    tokens = item[DocumentMetadata.TOKENS_BY_MODEL]
    c1 = f"us.amazon.nova-pro-v1:0#{PipelineStep.EXTRACTION}#{PipelineOperation.OCR_MAPPING}"
    c2 = f"us.amazon.nova-lite-v1:0#{PipelineStep.PRECLASSIFICATION}#{PipelineOperation.CLASSIFICATION}"
    assert tokens[f"{c1}#in"] == Decimal(100)
    assert tokens[f"{c2}#in"] == Decimal(200)


# =============================================================================
# sum_token_usage_by_model
# =============================================================================


def test_sum_token_usage_by_model_collapses_reasons(ddb_doc_metadata_table):
    """Multiple reasons under the same model are summed into one entry."""
    object_key = "sum-tokens-same-model"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {
                f"us.amazon.nova-pro-v1:0#{PipelineStep.PRECLASSIFICATION}#{PipelineOperation.CLASSIFICATION}": {
                    "inputTokens": Decimal(100),
                    "outputTokens": Decimal(50),
                },
                f"us.amazon.nova-pro-v1:0#{PipelineStep.PRECLASSIFICATION}#{PipelineOperation.BLUEPRINT_MATCH}": {
                    "inputTokens": Decimal(200),
                    "outputTokens": Decimal(75),
                },
            },
        }
    )

    result = ddb_util.sum_token_usage_by_model(object_key)

    assert result == {"us.amazon.nova-pro-v1:0": {"inputTokens": 300, "outputTokens": 125}}


def test_sum_token_usage_by_model_separate_models(ddb_doc_metadata_table):
    """Different models produce separate entries."""
    object_key = "sum-tokens-separate-models"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {
                f"us.amazon.nova-pro-v1:0#{PipelineStep.EXTRACTION}#{PipelineOperation.OCR_MAPPING}": {
                    "inputTokens": Decimal(100),
                    "outputTokens": Decimal(50),
                },
                f"us.amazon.nova-lite-v1:0#{PipelineStep.EXTRACTION}#{PipelineOperation.CROP}": {
                    "inputTokens": Decimal(200),
                    "outputTokens": Decimal(75),
                },
            },
        }
    )

    result = ddb_util.sum_token_usage_by_model(object_key)

    assert result["us.amazon.nova-pro-v1:0"] == {"inputTokens": 100, "outputTokens": 50}
    assert result["us.amazon.nova-lite-v1:0"] == {"inputTokens": 200, "outputTokens": 75}


def test_sum_token_usage_by_model_missing_record(ddb_doc_metadata_table):
    """Returns empty dict when the record does not exist."""
    assert ddb_util.sum_token_usage_by_model("nonexistent-key") == {}


def test_sum_token_usage_by_model_empty_map(ddb_doc_metadata_table):
    """Returns empty dict when tokensByModel is an empty map."""
    object_key = "sum-tokens-empty"
    ddb_doc_metadata_table.put_item(
        Item={DocumentMetadata.FILE_NAME: object_key, DocumentMetadata.TOKENS_BY_MODEL: {}}
    )

    assert ddb_util.sum_token_usage_by_model(object_key) == {}


# =============================================================================
# get_token_usage_by_reason
# =============================================================================


def test_get_token_usage_by_reason_reads_legacy_two_part_keys(ddb_doc_metadata_table):
    """Legacy {model}#{sub_reason} nested maps come back with an empty reason."""
    object_key = "usage-legacy-two-part"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {
                f"us.amazon.nova-pro-v1:0#{PipelineOperation.OCR_MAPPING}": {
                    "inputTokens": Decimal(100),
                    "outputTokens": Decimal(50),
                },
            },
        }
    )

    assert ddb_util.get_token_usage_by_reason(object_key) == [
        LlmTokenUsage(
            "us.amazon.nova-pro-v1:0",
            "",
            PipelineOperation.OCR_MAPPING,
            input_tokens=100,
            output_tokens=50,
        )
    ]


def test_get_token_usage_by_reason_mixes_flat_and_legacy_keys(ddb_doc_metadata_table):
    """Flat #in/#out pairs fold together; legacy entries are read alongside them."""
    object_key = "usage-mixed"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.TOKENS_BY_MODEL: {
                f"us.amazon.nova-pro-v1:0#{PipelineStep.EXTRACTION}#{PipelineOperation.CROP}#in": Decimal(
                    10
                ),
                f"us.amazon.nova-pro-v1:0#{PipelineStep.EXTRACTION}#{PipelineOperation.CROP}#out": Decimal(
                    5
                ),
                "us.amazon.nova-lite-v1:0#preclassification": {
                    "inputTokens": Decimal(200),
                    "outputTokens": Decimal(75),
                },
            },
        }
    )

    usage = sorted(ddb_util.get_token_usage_by_reason(object_key), key=lambda u: u.model_id)

    assert usage == [
        LlmTokenUsage("us.amazon.nova-lite-v1:0", "", "preclassification", 200, 75),
        LlmTokenUsage(
            "us.amazon.nova-pro-v1:0",
            PipelineStep.EXTRACTION,
            PipelineOperation.CROP,
            input_tokens=10,
            output_tokens=5,
        ),
    ]


def test_get_token_usage_by_reason_missing_record(ddb_doc_metadata_table):
    assert ddb_util.get_token_usage_by_reason("nonexistent-key") == []


@pytest.mark.parametrize("is_compare", [True, False])
def test_upsert_ddb_always_creates_per_method_maps(ddb_doc_metadata_table, is_compare):
    """Per-method maps exist on every record, compare or not.

    Every terminal write nests into apiResponsesByMethod/durationsByMethod, and
    DynamoDB rejects a nested SET when the parent map is absent.
    """
    object_key = f"per-method-maps-{is_compare}"

    ddb_util.upsert_ddb(
        InitialDdbRecord(object_key=object_key, original_file_name="f.pdf", is_compare=is_compare)
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.API_RESPONSES_BY_METHOD] == {}
    assert item[DocumentMetadata.DURATIONS_BY_METHOD] == {}


def test_upsert_ddb_preserves_existing_per_method_entries(ddb_doc_metadata_table):
    """A re-upsert must not wipe per-method entries written in between."""
    object_key = "per-method-preserved"

    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="f.pdf"))
    ddb_doc_metadata_table.update_item(
        Key={"fileName": object_key},
        UpdateExpression="SET apiResponsesByMethod.#m = :v",
        ExpressionAttributeNames={"#m": "textract"},
        ExpressionAttributeValues={":v": "{}"},
    )
    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="f.pdf"))

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.API_RESPONSES_BY_METHOD] == {"textract": "{}"}


def test_write_extract_method_response_succeeds_on_non_compare_record(ddb_doc_metadata_table):
    """Regression: the per-method write used to raise ValidationException on non-compare records.

    That exception propagated out of the Textract identity pipeline and sent the
    document on to BDA after Textract had already written a terminal result.
    """
    from documentai_api.classifiers.api_response import write_extract_method_response

    object_key = "non-compare-method-write"
    ddb_util.upsert_ddb(
        InitialDdbRecord(object_key=object_key, original_file_name="f.jpg", is_compare=False)
    )

    write_extract_method_response(
        object_key, ProcessStatus.NO_CUSTOM_BLUEPRINT_MATCHED, ExtractMethod.TEXTRACT
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert ExtractMethod.TEXTRACT.value in item[DocumentMetadata.API_RESPONSES_BY_METHOD]


# === assert_uploaded_file_exists ===


def test_assert_uploaded_file_exists_short_circuits_on_s3_input_purged_at(mocker):
    """s3InputPurgedAt on the record raises 404 immediately without an S3 call."""
    from fastapi import HTTPException

    mock_head = mocker.patch("documentai_api.utils.s3.s3_service.head_object")
    record = {
        "fileName": "file.pdf",
        "tenantId": "tenant-a",
        DocumentMetadata.S3_INPUT_PURGED_AT: "2024-11-12T00:00:00Z",
    }
    with pytest.raises(HTTPException) as exc_info:
        ddb_util.assert_uploaded_file_exists(record, "s3://input-bucket/input")

    assert exc_info.value.status_code == 404
    assert "2024-11-12T00:00:00Z" in exc_info.value.detail
    mock_head.assert_not_called()


def test_assert_uploaded_file_exists_passes_when_object_present(mocker, monkeypatch):
    monkeypatch.setenv("DOCUMENTAI_INPUT_LOCATION", "s3://input-bucket/input")
    mocker.patch("documentai_api.utils.s3.s3_service.head_object")
    record = {
        "fileName": "file.pdf",
        "tenantId": "tenant-a",
        "createdAt": "2020-01-01T00:00:00+00:00",
    }
    ddb_util.assert_uploaded_file_exists(record, "s3://input-bucket/input")  # should not raise


def test_assert_uploaded_file_exists_raises_404_when_missing(mocker):
    from botocore.exceptions import ClientError
    from fastapi import HTTPException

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
    record = {
        "fileName": "file.pdf",
        "tenantId": "tenant-a",
        "createdAt": "2020-01-01T00:00:00+00:00",
    }
    with pytest.raises(HTTPException) as exc_info:
        ddb_util.assert_uploaded_file_exists(record, "s3://input-bucket/input")
    assert exc_info.value.status_code == 404
    assert exc_info.value.detail == "Preview file no longer exists"


def test_assert_uploaded_file_exists_includes_lifecycle_days_when_old_enough(mocker):
    from botocore.exceptions import ClientError
    from fastapi import HTTPException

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
    record = {
        "fileName": "file.pdf",
        "tenantId": "tenant-a",
        "createdAt": "2020-01-01T00:00:00+00:00",
    }
    with pytest.raises(HTTPException) as exc_info:
        ddb_util.assert_uploaded_file_exists(record, "s3://input-bucket/input")
    assert "30 days" in exc_info.value.detail


def test_assert_uploaded_file_exists_omits_lifecycle_days_when_too_recent(mocker):
    from botocore.exceptions import ClientError
    from fastapi import HTTPException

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
    record = {
        "fileName": "file.pdf",
        "tenantId": "tenant-a",
        "createdAt": "2099-01-01T00:00:00+00:00",
    }
    with pytest.raises(HTTPException) as exc_info:
        ddb_util.assert_uploaded_file_exists(record, "s3://input-bucket/input")
    assert exc_info.value.detail == "Preview file no longer exists"


def test_write_service_cost_accumulates_under_pages_key(ddb_doc_metadata_table):
    """Service costs ADD into estimatedCost and page counts ADD into pagesByService."""
    from documentai_api.constants.processing import ServiceCostService, ServiceCostSubReason
    from documentai_api.dtos.service_cost import ServiceCostKey

    object_key = "service-cost"
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: object_key,
            DocumentMetadata.ESTIMATED_COST: {},
            DocumentMetadata.PAGES_BY_SERVICE: {},
        }
    )
    key = ServiceCostKey(
        ServiceCostService.BDA, PipelineStep.EXTRACTION, ServiceCostSubReason.BDA_CUSTOM_OUTPUT
    )

    ddb_util.write_service_cost(object_key, key, 3)
    ddb_util.write_service_cost(object_key, key, 1)

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.ESTIMATED_COST]["bda#extraction#customOutput#pages"] == Decimal(
        "0.16"
    )
    assert item[DocumentMetadata.PAGES_BY_SERVICE]["bda#extraction#customOutput#pages"] == Decimal(
        4
    )


def test_upsert_ddb_initializes_pages_by_service_map(ddb_doc_metadata_table):
    """upsert_ddb creates an empty pagesByService map alongside estimatedCost."""
    object_key = "service-pages-init"
    ddb_util.upsert_ddb(InitialDdbRecord(object_key=object_key, original_file_name="f.pdf"))

    item = ddb_doc_metadata_table.get_item(Key={"fileName": object_key})["Item"]
    assert item[DocumentMetadata.PAGES_BY_SERVICE] == {}
