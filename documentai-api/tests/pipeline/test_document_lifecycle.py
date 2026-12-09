import io
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

import pytest
from botocore.exceptions import ClientError
from freezegun import freeze_time
from pypdf import PdfReader

from documentai_api.constants.defaults import SystemDefaults
from documentai_api.constants.processing import ProcessStatus
from documentai_api.dtos.classification import (
    BedrockClassificationResult,
    PreclassificationMatchResult,
)
from documentai_api.dtos.ddb import UpdateDdbRecord
from documentai_api.dtos.processing import PreExtractionResult
from documentai_api.pipeline import document_lifecycle as lifecycle_util
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.utils.blur_detection import BlurResult
from tests.helpers.documents import generate_blank_pdf

_LIFECYCLE_MODULE = "documentai_api.pipeline.document_lifecycle"
_NON_TERMINAL_CONDITION, _NON_TERMINAL_VALUES = ProcessStatus.build_ddb_non_terminal_condition()


class _Mock:
    GET_PAGE_COUNT = "get_page_count"
    IS_PASSWORD_PROTECTED = "is_password_protected"
    IS_BLUR_DETECTION_ENABLED = "is_blur_detection_enabled"
    IS_BLUR_REJECTION_ENFORCED = "is_blur_rejection_enforced"
    DETECT_BLUR = "detect_blur"
    PRECLASSIFY_DOCUMENT = "preclassify_document"
    FIND_MATCHING_BLUEPRINT = "find_matching_blueprint"
    IS_MULTIPAGE_DOCUMENT_FLAGGING_ENABLED = "is_multipage_document_flagging_enabled"
    BUILD_V1_API_RESPONSE = "build_v1_api_response"
    GET_BBOX_IF_ENABLED = "get_bbox_if_enabled"


_DEFAULT_PRECLASSIFY = BedrockClassificationResult(
    document_type="W2", confidence=0.95, max_document_count_on_page=1
)
_DEFAULT_BLUR = BlurResult(
    is_blurry=False, is_not_document=False, word_count=20, avg_confidence=95.0
)


@pytest.fixture
def lifecycle_mocks(mocker):
    """Patch all external dependencies of upsert_initial_ddb_record with safe defaults.

    Individual tests override only the specific mock they care about, keeping
    each test focused on a single behaviour rather than repeating boilerplate.
    """
    return {
        _Mock.GET_PAGE_COUNT: mocker.patch(
            f"{_LIFECYCLE_MODULE}.document_utils.get_page_count", return_value=1
        ),
        _Mock.IS_PASSWORD_PROTECTED: mocker.patch(
            f"{_LIFECYCLE_MODULE}.document_utils.is_password_protected", return_value=False
        ),
        _Mock.IS_BLUR_DETECTION_ENABLED: mocker.patch(
            f"{_LIFECYCLE_MODULE}.is_blur_detection_enabled", return_value=True
        ),
        _Mock.IS_BLUR_REJECTION_ENFORCED: mocker.patch(
            f"{_LIFECYCLE_MODULE}.is_blur_rejection_enforced", return_value=True
        ),
        _Mock.DETECT_BLUR: mocker.patch(
            f"{_LIFECYCLE_MODULE}.detect_blur", return_value=_DEFAULT_BLUR
        ),
        _Mock.PRECLASSIFY_DOCUMENT: mocker.patch(
            f"{_LIFECYCLE_MODULE}.preclassify_document", return_value=_DEFAULT_PRECLASSIFY
        ),
        _Mock.FIND_MATCHING_BLUEPRINT: mocker.patch(
            f"{_LIFECYCLE_MODULE}.find_matching_blueprint",
            return_value=PreclassificationMatchResult(),
        ),
        _Mock.IS_MULTIPAGE_DOCUMENT_FLAGGING_ENABLED: mocker.patch(
            f"{_LIFECYCLE_MODULE}.is_multipage_document_flagging_enabled", return_value=True
        ),
        _Mock.BUILD_V1_API_RESPONSE: mocker.patch(
            "documentai_api.classifiers.api_response.build_v1_api_response",
            return_value={"status": "completed"},
        ),
        _Mock.GET_BBOX_IF_ENABLED: mocker.patch(
            f"{_LIFECYCLE_MODULE}.get_bbox_if_enabled", return_value=None
        ),
    }


def _upsert(
    s3_bucket: Any,
    content_type: str = "application/pdf",
    ddb_key: str = "test-file",
    user_provided_document_category: str | None = "income",
    **kwargs: Any,
) -> None:
    """Helper to put an S3 object and call upsert_initial_ddb_record."""
    s3_bucket.put_object(Key="input/test-file", Body=b"bytes", ContentType=content_type)
    lifecycle_util.upsert_initial_ddb_record(
        source_bucket_name=s3_bucket.name,
        source_object_key="input/test-file",
        original_file_name="test.pdf",
        ddb_key=ddb_key,
        user_provided_document_category=user_provided_document_category,
        job_id="test-job-id",
        trace_id="test-trace-id",
        **kwargs,
    )


# =============================================================================
# upsert_initial_ddb_record - status routing
# =============================================================================


@pytest.mark.parametrize(
    (
        "user_provided_document_category",
        "content_type",
        "is_password_protected",
        "preclassify_result",
        "expected_status",
        "has_internal_response",
        "blur_result",
    ),
    [
        ("income", "application/pdf", True, None, ProcessStatus.PASSWORD_PROTECTED, True, None),
        (
            "income",
            "application/pdf",
            False,
            BedrockClassificationResult(
                document_type="other_document", confidence=0.3, max_document_count_on_page=1
            ),
            ProcessStatus.BLURRY_DOCUMENT_DETECTED,
            True,
            BlurResult(is_blurry=True, is_not_document=False, avg_confidence=45.0, word_count=3),
        ),
        (
            "income",
            "application/pdf",
            False,
            BedrockClassificationResult(
                document_type="not_a_document", confidence=0.9, max_document_count_on_page=1
            ),
            ProcessStatus.NO_DOCUMENT_DETECTED,
            True,
            BlurResult(is_blurry=False, is_not_document=True, word_count=0),
        ),
        (
            "income",
            "application/pdf",
            False,
            BedrockClassificationResult(
                document_type="W2", confidence=0.95, max_document_count_on_page=2
            ),
            ProcessStatus.MULTIPLE_DOCUMENTS_ON_SINGLE_PAGE,
            True,
            None,
        ),
        (
            "income",
            "image/jpeg",
            False,
            BedrockClassificationResult(
                document_type="W2", confidence=0.95, max_document_count_on_page=1
            ),
            ProcessStatus.PENDING_IMAGE_OPTIMIZATION,
            False,
            None,
        ),
        (
            "income",
            "application/pdf",
            False,
            BedrockClassificationResult(
                document_type="W2", confidence=0.95, max_document_count_on_page=1
            ),
            ProcessStatus.NOT_STARTED,
            False,
            None,
        ),
        (
            None,
            "application/pdf",
            False,
            BedrockClassificationResult(
                document_type="W2", confidence=0.95, max_document_count_on_page=1
            ),
            ProcessStatus.NOT_STARTED,
            False,
            None,
        ),
    ],
)
def test_upsert_initial_ddb_record(
    ddb_doc_metadata_table,
    s3_bucket,
    lifecycle_mocks,
    user_provided_document_category,
    content_type,
    is_password_protected,
    preclassify_result,
    expected_status,
    has_internal_response,
    blur_result,
):
    lifecycle_mocks[_Mock.IS_PASSWORD_PROTECTED].return_value = is_password_protected
    lifecycle_mocks[_Mock.DETECT_BLUR].return_value = blur_result or _DEFAULT_BLUR
    if preclassify_result:
        lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].return_value = preclassify_result

    _upsert(
        s3_bucket,
        content_type=content_type,
        user_provided_document_category=user_provided_document_category,
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == expected_status
    assert item[DocumentMetadata.CONTENT_TYPE] == content_type
    assert item[DocumentMetadata.PAGES_DETECTED] == 1
    assert item[DocumentMetadata.IS_PASSWORD_PROTECTED] == is_password_protected
    assert item[DocumentMetadata.JOB_ID] == "test-job-id"
    assert item[DocumentMetadata.TRACE_ID] == "test-trace-id"
    assert DocumentMetadata.CREATED_AT in item
    assert DocumentMetadata.UPDATED_AT in item

    if preclassify_result and not (
        blur_result and (blur_result.is_blurry or blur_result.is_not_document)
    ):
        assert item[DocumentMetadata.PRECLASSIFICATION_CATEGORY] == preclassify_result.document_type

    if has_internal_response:
        assert DocumentMetadata.V1_API_RESPONSE_JSON in item


@pytest.mark.parametrize(
    ("blur_result", "expected_status"),
    [
        (
            BlurResult(is_blurry=True, is_not_document=False, word_count=3, avg_confidence=45.0),
            ProcessStatus.BLURRY_DOCUMENT_DETECTED,
        ),
        (
            BlurResult(is_blurry=False, is_not_document=True, word_count=0),
            ProcessStatus.NO_DOCUMENT_DETECTED,
        ),
    ],
)
def test_blur_rejection_runs_preclassification_concurrently(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks, blur_result, expected_status
):
    """Blur and preclassification concurrent execution validation."""
    lifecycle_mocks[_Mock.DETECT_BLUR].return_value = blur_result

    _upsert(s3_bucket)

    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].assert_called_once()
    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == expected_status


@pytest.mark.parametrize(
    "content_type", ["image/jpeg", "image/png", "image/tiff", "application/pdf"]
)
def test_bbox_detection_submitted_concurrently(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks, content_type
):
    """get_bbox_if_enabled is always submitted concurrently regardless of content type."""
    _upsert(s3_bucket, content_type=content_type)

    lifecycle_mocks[_Mock.GET_BBOX_IF_ENABLED].assert_called_once()


@pytest.mark.parametrize(
    "content_type", ["image/jpeg", "image/png", "image/tiff", "application/pdf"]
)
def test_upsert_returns_bbox_future_for_all_image_and_pdf_types(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks, content_type
):
    """upsert_initial_ddb_record returns a non-None future for all types that proceed to extraction."""
    s3_bucket.put_object(Key="input/test-file", Body=b"bytes", ContentType=content_type)
    result = lifecycle_util.upsert_initial_ddb_record(
        source_bucket_name=s3_bucket.name,
        source_object_key="input/test-file",
        original_file_name="test.pdf",
        ddb_key="test-file",
        user_provided_document_category="income",
        job_id="test-job-id",
        trace_id="test-trace-id",
    )

    assert result is not None


def test_pdf_is_truncated_before_compress_and_classification(mocker, lifecycle_mocks):
    """Pages beyond MAX_PAGES_PER_DOCUMENT (never read by BDA) are not compressed or classified."""
    compress = mocker.patch(
        f"{_LIFECYCLE_MODULE}.compress_pdf_for_classification", side_effect=lambda b, px: b
    )

    lifecycle_util._run_preclassification(
        generate_blank_pdf(num_pages=32), "application/pdf", "income", 32, "test-file"
    )

    limit = int(SystemDefaults.MAX_PAGES_PER_DOCUMENT)
    compressed_input = compress.call_args.args[0]
    assert len(PdfReader(io.BytesIO(compressed_input)).pages) == limit
    classified_input = lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].call_args.args[0]
    assert len(PdfReader(io.BytesIO(classified_input)).pages) == limit


def test_blur_detection_without_enforcement_proceeds_to_preclassify(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """When blur is detected but enforcement is off, preclassification still runs."""
    lifecycle_mocks[_Mock.IS_BLUR_REJECTION_ENFORCED].return_value = False
    lifecycle_mocks[_Mock.DETECT_BLUR].return_value = BlurResult(
        is_blurry=True, word_count=10, avg_confidence=50.0
    )

    _upsert(s3_bucket, content_type="image/jpeg")

    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].assert_called_once()
    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.IS_DOCUMENT_BLURRY] is True
    assert item[DocumentMetadata.PRECLASSIFICATION_CATEGORY] == "W2"


def test_upload_time_ocr_tracks_preclassification_cost(mocker, lifecycle_mocks):
    """The upload-time words+lines OCR call is recorded as preclassification cost."""
    from documentai_api.constants.processing import PipelineStep, TextractOperation

    mocker.patch("documentai_api.utils.textract_invoker.get_words_and_lines", return_value=([], []))
    mock_track = mocker.patch("documentai_api.utils.textract_invoker.track_textract_cost")

    lifecycle_util._get_blur_outcome(b"img", "image/jpeg", "test-file")

    mock_track.assert_called_once_with(
        "test-file", PipelineStep.PRECLASSIFICATION, TextractOperation.DETECT_DOCUMENT_TEXT
    )


def test_blur_analysis_failure_logs_and_continues_to_preclassify(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """When blur analysis fails, a warning is logged and preclassification still runs."""
    lifecycle_mocks[_Mock.DETECT_BLUR].return_value = BlurResult(
        is_blurry=False, is_not_document=False, word_count=0, analysis_failed=True
    )

    _upsert(s3_bucket)

    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].assert_called_once()
    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.NOT_STARTED


def test_upsert_initial_ddb_record_sampling_excluded(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks, mocker
):
    """Document excluded by sampling skips blur/preclassification and is marked excluded."""
    mocker.patch(f"{_LIFECYCLE_MODULE}.is_selected_for_processing", return_value=(False, 0.5, 0.6))
    mock_decrement = mocker.patch("documentai_api.utils.write_limit.decrement")
    mock_put_metric = mocker.patch(f"{_LIFECYCLE_MODULE}.cloudwatch_service.put_metric_data")

    _upsert(s3_bucket, tenant_id="tenant-1", upload_date="2026-07-31")

    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].assert_not_called()
    mock_decrement.assert_called_once_with("tenant-1", "2026-07-31")
    mock_put_metric.assert_called_once_with(
        "DocumentAI/DocumentProcessor",
        "ProcessingExcludedBySampling",
        1,
        dimensions={"Category": "income"},
    )
    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.PROCESSING_EXCLUDED


def test_upsert_initial_ddb_record_sampling_not_applied_to_password_protected(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks, mocker
):
    """Password-protected documents skip sampling - they're already terminal."""
    lifecycle_mocks[_Mock.IS_PASSWORD_PROTECTED].return_value = True
    mock_sampling = mocker.patch(f"{_LIFECYCLE_MODULE}.is_selected_for_processing")

    _upsert(s3_bucket, tenant_id="tenant-1")

    mock_sampling.assert_not_called()
    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.PASSWORD_PROTECTED


# =============================================================================
# BDA / atomic status setters
# =============================================================================


def test_set_bda_processing_status_started_routed_to_category(mocker):
    """used_category_specific_project is passed straight through to the DDB update."""
    mock_update = mocker.patch(f"{_LIFECYCLE_MODULE}.update_ddb")

    lifecycle_util.set_bda_processing_status_started(
        "test-file",
        "arn:aws:bda:us-east-1:123:job/1",
        "arn:aws:project/123",
        used_category_specific_project=True,
    )
    mock_update.assert_called_once_with(
        UpdateDdbRecord(
            object_key="test-file",
            status=ProcessStatus.STARTED,
            internal_api_response=None,
            bda_invocation_arn="arn:aws:bda:us-east-1:123:job/1",
            bda_project_arn_used="arn:aws:project/123",
            used_category_specific_project=True,
            pages_sent_to_bda=None,
            bda_invoke_duration_seconds=None,
            retry_count=None,
        ),
        condition_expression=_NON_TERMINAL_CONDITION,
        extra_expression_values=_NON_TERMINAL_VALUES,
    )


def test_set_bda_processing_status_started_falls_back_to_all(mocker):
    """used_category_specific_project defaults to False when the caller doesn't pass it."""
    mock_update = mocker.patch(f"{_LIFECYCLE_MODULE}.update_ddb")

    lifecycle_util.set_bda_processing_status_started(
        "test-file", "arn:aws:bda:us-east-1:123:job/1", "arn:aws:project/all"
    )
    mock_update.assert_called_once_with(
        UpdateDdbRecord(
            object_key="test-file",
            status=ProcessStatus.STARTED,
            internal_api_response=None,
            bda_invocation_arn="arn:aws:bda:us-east-1:123:job/1",
            bda_project_arn_used="arn:aws:project/all",
            used_category_specific_project=False,
            pages_sent_to_bda=None,
            bda_invoke_duration_seconds=None,
            retry_count=None,
        ),
        condition_expression=_NON_TERMINAL_CONDITION,
        extra_expression_values=_NON_TERMINAL_VALUES,
    )


def test_set_bda_processing_status_started_does_not_reopen_terminal(ddb_doc_metadata_table):
    """A terminal record is never flipped back to started (e.g. Textract already succeeded)."""
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "terminal-file",
            DocumentMetadata.PROCESS_STATUS: ProcessStatus.SUCCESS,
        }
    )

    lifecycle_util.set_bda_processing_status_started(
        "terminal-file", "arn:aws:bda:us-east-1:123:job/1", "arn:aws:project/123"
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "terminal-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.SUCCESS
    assert DocumentMetadata.BDA_INVOCATION_ARN not in item


def test_set_bda_processing_status_started_from_non_terminal(ddb_doc_metadata_table):
    ddb_doc_metadata_table.put_item(
        Item={
            DocumentMetadata.FILE_NAME: "pending-file",
            DocumentMetadata.PROCESS_STATUS: ProcessStatus.PENDING_IMAGE_OPTIMIZATION,
        }
    )

    lifecycle_util.set_bda_processing_status_started(
        "pending-file", "arn:aws:bda:us-east-1:123:job/2", "arn:aws:project/123"
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "pending-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.STARTED
    assert item[DocumentMetadata.BDA_INVOCATION_ARN] == "arn:aws:bda:us-east-1:123:job/2"


def test_set_bda_processing_status_started_reraises_other_client_errors(mocker):
    error = ClientError({"Error": {"Code": "ProvisionedThroughputExceededException"}}, "UpdateItem")
    mocker.patch(f"{_LIFECYCLE_MODULE}.update_ddb", side_effect=error)

    with pytest.raises(ClientError):
        lifecycle_util.set_bda_processing_status_started("test-file", "arn", "project")


def test_set_bda_processing_status_not_started(mocker):
    mock_update = mocker.patch(f"{_LIFECYCLE_MODULE}.update_ddb")
    lifecycle_util.set_bda_processing_status_not_started("test-file")
    mock_update.assert_called_once_with(
        UpdateDdbRecord(
            object_key="test-file",
            status=ProcessStatus.NOT_STARTED,
            internal_api_response=None,
        )
    )


def test_set_processing_status_started_claims_when_status_matches(ddb_doc_metadata_table):
    """Atomic claim succeeds and flips status to STARTED when the expected status matches."""
    ddb_doc_metadata_table.put_item(
        Item={
            "fileName": "claim-test",
            DocumentMetadata.PROCESS_STATUS: ProcessStatus.PENDING_IMAGE_OPTIMIZATION.value,
        }
    )
    claimed = lifecycle_util.set_processing_status_started(
        "claim-test", ProcessStatus.PENDING_IMAGE_OPTIMIZATION.value
    )
    assert claimed is True
    item = ddb_doc_metadata_table.get_item(Key={"fileName": "claim-test"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.STARTED


def test_set_processing_status_started_returns_false_when_already_claimed(ddb_doc_metadata_table):
    """A duplicate invocation loses the race: the conditional update fails, status untouched."""
    ddb_doc_metadata_table.put_item(
        Item={
            "fileName": "claim-test",
            DocumentMetadata.PROCESS_STATUS: ProcessStatus.STARTED.value,
        }
    )
    claimed = lifecycle_util.set_processing_status_started(
        "claim-test", ProcessStatus.PENDING_IMAGE_OPTIMIZATION.value
    )
    assert claimed is False
    item = ddb_doc_metadata_table.get_item(Key={"fileName": "claim-test"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.STARTED


def test_set_processing_status_started_returns_false_when_record_missing(ddb_doc_metadata_table):
    """No record to claim (never upserted) -> conditional update fails, returns False."""
    assert (
        lifecycle_util.set_processing_status_started(
            "does-not-exist", ProcessStatus.PENDING_IMAGE_OPTIMIZATION.value
        )
        is False
    )


def test_set_processing_status_started_reraises_non_conditional_client_errors(
    ddb_doc_metadata_table, mocker
):
    """Non-ConditionalCheckFailedException ClientErrors are re-raised, not swallowed."""
    error = ClientError(
        {"Error": {"Code": "ProvisionedThroughputExceededException", "Message": "throttled"}},
        "UpdateItem",
    )
    mocker.patch("documentai_api.services.ddb.update_item", side_effect=error)
    with pytest.raises(ClientError, match="ProvisionedThroughputExceededException"):
        lifecycle_util.set_processing_status_started(
            "some-key", ProcessStatus.PENDING_IMAGE_OPTIMIZATION.value
        )


# =============================================================================
# is_selected_for_processing
# =============================================================================


@pytest.mark.parametrize(
    ("tenant_id", "category_name", "bda_percentage", "random_val", "expected"),
    [
        (None, "income", None, None, (True, None, None)),
        ("t1", None, None, None, (True, None, None)),
        ("t1", "income", 1.0, None, (True, 1.0, None)),
        ("t1", "income", 0.5, 0.4, (True, 0.5, 0.4)),
        ("t1", "income", 0.5, 0.6, (False, 0.5, 0.6)),
        ("t1", "income", 0.0, 0.0, (False, 0.0, 0.0)),
    ],
)
def test_is_selected_for_processing(
    tenant_id, category_name, bda_percentage, random_val, expected, mocker
):
    if bda_percentage is not None:
        mocker.patch(
            f"{_LIFECYCLE_MODULE}.get_processing_percentage",
            return_value=bda_percentage,
        )
    if random_val is not None:
        mocker.patch(f"{_LIFECYCLE_MODULE}.random.random", return_value=random_val)
    assert lifecycle_util.is_selected_for_processing(tenant_id, category_name) == expected


# =============================================================================
# Textract identity routing
# =============================================================================


def test_upsert_returns_is_identity_document_when_preclassified_as_identity(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """When preclassification flags is_identity_document, upsert returns PreExtractionResult."""
    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].return_value = BedrockClassificationResult(
        document_type="driver's license",
        confidence=0.95,
        max_document_count_on_page=1,
        is_identity_document=True,
    )

    s3_bucket.put_object(Key="input/test-file", Body=b"bytes", ContentType="image/jpeg")
    result = lifecycle_util.upsert_initial_ddb_record(
        source_bucket_name=s3_bucket.name,
        source_object_key="input/test-file",
        original_file_name="test.pdf",
        ddb_key="test-file",
        user_provided_document_category="identity",
        job_id="test-job-id",
        trace_id="test-trace-id",
    )

    assert isinstance(result, PreExtractionResult)
    assert result.is_identity_document is True


def test_upsert_is_identity_document_false_for_non_identity(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """Non-identity preclassification result returns PreExtractionResult with is_identity_document=False."""
    s3_bucket.put_object(Key="input/test-file", Body=b"bytes", ContentType="image/jpeg")
    result = lifecycle_util.upsert_initial_ddb_record(
        source_bucket_name=s3_bucket.name,
        source_object_key="input/test-file",
        original_file_name="test.pdf",
        ddb_key="test-file",
        user_provided_document_category="income",
        job_id="test-job-id",
        trace_id="test-trace-id",
    )

    assert isinstance(result, PreExtractionResult)
    assert result.is_identity_document is False


# =============================================================================
# Blueprint matching
# =============================================================================


def test_upsert_initial_ddb_record_stores_blueprint_match_fields(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """Blueprint match result fields are persisted to DDB."""
    lifecycle_mocks[_Mock.FIND_MATCHING_BLUEPRINT].return_value = PreclassificationMatchResult(
        matched_document_type="W2",
        confidence=0.92,
        category="income",
        duration_seconds=Decimal("1.23"),
    )

    _upsert(s3_bucket)

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PRECLASSIFICATION_BLUEPRINT_MATCHED_TYPE] == "W2"
    assert float(
        item[DocumentMetadata.PRECLASSIFICATION_BLUEPRINT_MATCH_CONFIDENCE]
    ) == pytest.approx(0.92)
    assert float(
        item[DocumentMetadata.PRECLASSIFICATION_BLUEPRINT_MATCH_DURATION_SECONDS]
    ) == pytest.approx(1.23)


def test_upsert_initial_ddb_record_stores_blueprint_no_match(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """When blueprint matcher finds no match, fields reflect that."""
    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].return_value = BedrockClassificationResult(
        document_type="other_document", confidence=0.3, max_document_count_on_page=1
    )
    lifecycle_mocks[_Mock.FIND_MATCHING_BLUEPRINT].return_value = PreclassificationMatchResult(
        matched_document_type=None,
        confidence=0.0,
        duration_seconds=Decimal("0.95"),
    )

    _upsert(s3_bucket, user_provided_document_category=None)

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert DocumentMetadata.PRECLASSIFICATION_BLUEPRINT_MATCHED_TYPE not in item
    assert float(
        item[DocumentMetadata.PRECLASSIFICATION_BLUEPRINT_MATCH_CONFIDENCE]
    ) == pytest.approx(0.0)
    assert float(
        item[DocumentMetadata.PRECLASSIFICATION_BLUEPRINT_MATCH_DURATION_SECONDS]
    ) == pytest.approx(0.95)


# =============================================================================
# Multipage document flagging (401)
# =============================================================================


def test_upsert_initial_ddb_record_flags_multipage_with_inconsistency(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """Multipage PDF where LLM detects inconsistency across pages is flagged as 401."""
    lifecycle_mocks[_Mock.GET_PAGE_COUNT].return_value = 2
    lifecycle_mocks[_Mock.IS_BLUR_DETECTION_ENABLED].return_value = False
    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].return_value = BedrockClassificationResult(
        document_type="multipage",
        confidence=0.95,
        max_document_count_on_page=1,
        has_multipage_inconsistency=True,
    )

    _upsert(s3_bucket)

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.MULTIPLE_DOCUMENTS_IN_MULTIPAGE


def test_upsert_initial_ddb_record_multipage_flag_disabled_proceeds_to_bda(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """When flag is off, multipage doc with inconsistency proceeds normally."""
    lifecycle_mocks[_Mock.GET_PAGE_COUNT].return_value = 2
    lifecycle_mocks[_Mock.IS_BLUR_DETECTION_ENABLED].return_value = False
    lifecycle_mocks[_Mock.IS_MULTIPAGE_DOCUMENT_FLAGGING_ENABLED].return_value = False
    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].return_value = BedrockClassificationResult(
        document_type="multipage",
        confidence=0.95,
        max_document_count_on_page=1,
        has_multipage_inconsistency=True,
    )

    _upsert(s3_bucket)

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.NOT_STARTED


def test_upsert_initial_ddb_record_multipage_consistent_proceeds_to_bda(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """Multipage PDF with no inconsistency detected is NOT flagged."""
    lifecycle_mocks[_Mock.GET_PAGE_COUNT].return_value = 2
    lifecycle_mocks[_Mock.IS_BLUR_DETECTION_ENABLED].return_value = False
    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].return_value = BedrockClassificationResult(
        document_type="W2",
        confidence=0.95,
        max_document_count_on_page=1,
        has_multipage_inconsistency=False,
    )

    _upsert(s3_bucket)

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.NOT_STARTED


def test_upsert_initial_ddb_record_single_page_inconsistency_not_flagged(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """pages_detected=1 gates the check - has_multipage_inconsistency is ignored on single-page docs."""
    lifecycle_mocks[_Mock.IS_BLUR_DETECTION_ENABLED].return_value = False
    lifecycle_mocks[_Mock.PRECLASSIFY_DOCUMENT].return_value = BedrockClassificationResult(
        document_type="W2",
        confidence=0.95,
        max_document_count_on_page=1,
        has_multipage_inconsistency=True,
    )

    _upsert(s3_bucket)

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.NOT_STARTED


# =============================================================================
# Disabled blueprint list
# =============================================================================


def test_upsert_initial_ddb_record_blueprint_disabled_skips_extraction(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks, mocker
):
    """When the matched blueprint is in the tenant's disabled list, extraction is skipped."""
    lifecycle_mocks[_Mock.IS_BLUR_DETECTION_ENABLED].return_value = False
    lifecycle_mocks[_Mock.FIND_MATCHING_BLUEPRINT].return_value = PreclassificationMatchResult(
        matched_document_type="W2", confidence=0.92
    )
    mocker.patch(f"{_LIFECYCLE_MODULE}.is_selected_for_processing", return_value=(True, 1.0, None))
    mocker.patch(
        f"{_LIFECYCLE_MODULE}.get_tenant",
        return_value={"tenantId": "t1", "disabledBlueprintList": ["W2", "pay_stub"]},
    )

    _upsert(s3_bucket, tenant_id="t1")

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.BLUEPRINT_DISABLED


def test_upsert_initial_ddb_record_blueprint_not_disabled_proceeds(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks, mocker
):
    """When the matched blueprint is not in the disabled list, extraction proceeds normally."""
    lifecycle_mocks[_Mock.IS_BLUR_DETECTION_ENABLED].return_value = False
    lifecycle_mocks[_Mock.FIND_MATCHING_BLUEPRINT].return_value = PreclassificationMatchResult(
        matched_document_type="W2", confidence=0.92
    )
    mocker.patch(f"{_LIFECYCLE_MODULE}.is_selected_for_processing", return_value=(True, 1.0, None))
    mocker.patch(
        f"{_LIFECYCLE_MODULE}.get_tenant",
        return_value={"tenantId": "t1", "disabledBlueprintList": ["pay_stub"]},
    )

    _upsert(s3_bucket, tenant_id="t1")

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.NOT_STARTED


# =============================================================================
# _detect_standard_form: the classifier's match beats the user's category
# =============================================================================


def test_detect_standard_form_uses_the_classifier_match():
    from documentai_api.pipeline.document_lifecycle import _detect_standard_form

    assert _detect_standard_form(None, "wh-380-e") == (True, "wh-380-e")


def test_detect_standard_form_ignores_a_form_category_when_the_classifier_saw_something_else():
    """A driver's license (classifier: identity) tagged with a form id stays out of the form path."""
    from documentai_api.pipeline.document_lifecycle import _detect_standard_form

    assert _detect_standard_form("wh-380-e", "identity") == (False, None)


def test_detect_standard_form_classifier_form_wins_over_a_different_user_form():
    from documentai_api.pipeline.document_lifecycle import _detect_standard_form

    assert _detect_standard_form("wh-380-f", "wh-380-e") == (True, "wh-380-e")


def test_detect_standard_form_falls_back_to_user_category_only_without_a_classifier_match():
    from documentai_api.pipeline.document_lifecycle import _detect_standard_form

    assert _detect_standard_form("wh-380-e", None) == (True, "wh-380-e")
    assert _detect_standard_form("not-a-form", None) == (False, None)
    assert _detect_standard_form(None, None) == (False, None)


def test_upsert_initial_ddb_record_writes_s3_input_written_at(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks
):
    """s3InputWrittenAt is populated from the S3 object's LastModified timestamp."""
    with freeze_time("2026-01-01 12:00:00+00:00"):
        _upsert(s3_bucket)

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    s3_written_at = item[DocumentMetadata.S3_INPUT_WRITTEN_AT]
    assert datetime.fromisoformat(s3_written_at) == datetime(2026, 1, 1, 12, 0, 0, tzinfo=UTC)
    assert DocumentMetadata.S3_PREPROCESSING_WRITTEN_AT not in item


def test_upsert_initial_ddb_record_writes_both_s3_times_when_passed(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks, mocker
):
    """Caller-supplied write times are stored as given and skip the head_object lookup."""
    mock_head = mocker.patch(f"{_LIFECYCLE_MODULE}.s3_service.get_last_modified_at")

    _upsert(
        s3_bucket,
        s3_input_written_at="2026-01-01T12:00:30+00:00",
        s3_preprocessing_written_at="2026-01-01T11:59:58+00:00",
    )

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.S3_INPUT_WRITTEN_AT] == "2026-01-01T12:00:30+00:00"
    assert item[DocumentMetadata.S3_PREPROCESSING_WRITTEN_AT] == "2026-01-01T11:59:58+00:00"
    mock_head.assert_not_called()


def test_upsert_initial_ddb_record_s3_input_written_at_missing_when_head_object_fails(
    ddb_doc_metadata_table, s3_bucket, lifecycle_mocks, mocker
):
    """When get_last_modified_at raises, the record is still written without s3InputWrittenAt."""
    mocker.patch(
        f"{_LIFECYCLE_MODULE}.s3_service.get_last_modified_at",
        side_effect=Exception("head_object failed"),
    )

    _upsert(s3_bucket)

    item = ddb_doc_metadata_table.get_item(Key={"fileName": "test-file"})["Item"]
    assert item[DocumentMetadata.PROCESS_STATUS] == ProcessStatus.NOT_STARTED
    assert DocumentMetadata.S3_INPUT_WRITTEN_AT not in item
