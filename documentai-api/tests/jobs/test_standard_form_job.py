"""Tests for the form_result_processor job (jobs/form_result_processor/main.py).

Full end-to-end tests live in tests/e2e/test_e2e_standard_form.py.
Spec expansion tests live in tests/mappings/test_spec_loader.py.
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
