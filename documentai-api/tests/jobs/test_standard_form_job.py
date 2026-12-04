"""Tests for the form_result_processor job (jobs/form_result_processor/main.py).

Full end-to-end tests live in tests/e2e/test_e2e_standard_form.py.
Spec expansion tests live in tests/forms/test_spec_loader.py.
Extractor unit tests live in tests/extractors/test_flatform_extractor.py.

    uv run pytest tests/jobs/test_standard_form_job.py -v
"""

from __future__ import annotations


def test_get_page_lines_groups_and_sorts():
    """_get_page_lines groups LINE blocks by page and sorts each page top-to-bottom."""
    from documentai_api.jobs.form_result_processor.main import _get_page_lines

    blocks = [
        {
            "BlockType": "LINE",
            "Text": "p1-bottom",
            "Page": 1,
            "Geometry": {"BoundingBox": {"Top": 0.9}},
        },
        {
            "BlockType": "LINE",
            "Text": "p1-top",
            "Page": 1,
            "Geometry": {"BoundingBox": {"Top": 0.1}},
        },
        {
            "BlockType": "LINE",
            "Text": "p2-only",
            "Page": 2,
            "Geometry": {"BoundingBox": {"Top": 0.5}},
        },
        {
            "BlockType": "PAGE",
            "Text": "ignored",
            "Page": 1,
            "Geometry": {"BoundingBox": {"Top": 0.0}},
        },
    ]
    assert _get_page_lines(blocks) == [["p1-top", "p1-bottom"], ["p2-only"]]


def test_source_pdf_is_fetched_from_the_tenant_scoped_input_key(monkeypatch):
    """The radio and checkbox pixel reads need the PDF, which sits under {prefix}/{tenant}/{file}."""
    from types import SimpleNamespace

    from documentai_api.jobs.form_result_processor import main as job
    from documentai_api.schemas.document_metadata import DocumentMetadata

    record = {
        DocumentMetadata.TENANT_ID: "t1",
        DocumentMetadata.PRECLASSIFICATION_MATCHED_STANDARD_FORM_ID: "wh-380-e",
    }
    line = {"BlockType": "LINE", "Text": "x", "Page": 1, "Geometry": {"BoundingBox": {"Top": 0.1}}}
    fetched: dict[str, str] = {}
    pipeline_args: dict[str, object] = {}

    class Body:
        def read(self) -> bytes:
            return b"pdf-bytes"

    def get_object(bucket: str, key: str) -> dict[str, Body]:
        fetched.update(bucket=bucket, key=key)
        return {"Body": Body()}

    monkeypatch.setattr(job, "get_ddb_record", lambda key: record)
    monkeypatch.setattr(job, "get_form_definition", lambda form_id: object())
    monkeypatch.setattr(job, "get_document_analysis_blocks", lambda job_id: [line])
    monkeypatch.setattr(job, "write_extraction_output", lambda **kwargs: None)
    monkeypatch.setattr(job, "get_env_config", lambda: SimpleNamespace(input_location="s3://b/in"))
    monkeypatch.setattr("documentai_api.services.s3.get_object", get_object)
    monkeypatch.setattr(job, "run_standard_form_result_pipeline", pipeline_args.update)

    job.main("job-1", "doc.pdf")

    assert fetched == {"bucket": "b", "key": "in/t1/doc.pdf"}
    assert pipeline_args["file_bytes"] == b"pdf-bytes"


def _sns_event(status: str, message: str | None = None) -> dict[str, object]:
    import json

    body = {"Status": status, "JobId": "textract-1", "JobTag": "doc-uuid"}
    if message:
        body["StatusMessage"] = message
    return {"Records": [{"Sns": {"Message": json.dumps(body)}}]}


def _patch_handler(monkeypatch, main_fn):
    """Patch the handler's collaborators; returns the classify_as_failed calls."""
    from documentai_api.jobs.form_result_processor import handler as mod
    from documentai_api.schemas.document_metadata import DocumentMetadata

    failed: list[dict[str, object]] = []
    monkeypatch.setattr(mod, "setup_otel", lambda: None, raising=False)
    monkeypatch.setattr(
        mod, "get_ddb_by_job_id", lambda _id: {DocumentMetadata.FILE_NAME: "doc.pdf"}
    )
    monkeypatch.setattr(
        mod, "get_ddb_record", lambda _key: {DocumentMetadata.BATCH_ID: "test-batch-id"}
    )
    monkeypatch.setattr(mod, "classify_as_failed", lambda **kw: failed.append(kw))
    monkeypatch.setattr(mod, "main", main_fn)
    return mod, failed


def test_failed_textract_notification_marks_the_document_failed(monkeypatch):
    """A FAILED job used to be ignored, leaving the document stuck in processing."""
    ran: list[str] = []
    mod, failed = _patch_handler(monkeypatch, lambda **kw: ran.append("main"))

    result = mod.handler(_sns_event("FAILED", "Unsupported document"), None)

    assert result == {"statusCode": 200}  # not raised: a retry can't fix a failed Textract job
    assert ran == []
    assert len(failed) == 1
    assert failed[0]["object_key"] == "doc.pdf"
    assert failed[0]["batch_id"] == "test-batch-id"
    assert "FAILED" in failed[0]["error_message"]
    assert "Unsupported document" in failed[0]["error_message"]


def test_succeeded_textract_notification_runs_the_job(monkeypatch):
    ran: list[dict[str, object]] = []
    mod, failed = _patch_handler(monkeypatch, lambda **kw: ran.append(kw))

    assert mod.handler(_sns_event("SUCCEEDED"), None) == {"statusCode": 200}

    assert [r["ddb_key"] for r in ran] == ["doc.pdf"]
    assert failed == []


def test_job_error_marks_the_document_failed_and_still_raises(monkeypatch):
    import pytest

    def boom(**_kw):
        raise ValueError("no revision matched")

    mod, failed = _patch_handler(monkeypatch, boom)

    with pytest.raises(ValueError, match="no revision matched"):
        mod.handler(_sns_event("SUCCEEDED"), None)

    assert len(failed) == 1
    assert failed[0]["error_message"] == "no revision matched"
