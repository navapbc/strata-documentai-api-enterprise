"""Tests for FileValidation content-type normalization and classification."""

import pytest

from documentai_api.constants.file_validation import FileValidation


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ("image/jpeg", "image/jpeg"),
        ("IMAGE/JPEG", "image/jpeg"),
        ("image/jpeg; charset=utf-8", "image/jpeg"),
        ("image/jpg", "image/jpeg"),  # alias
        ("IMAGE/JPG", "image/jpeg"),  # alias + uppercase
        ("application/pdf", "application/pdf"),
    ],
)
def test_normalize(raw: str, expected: str) -> None:
    assert FileValidation.normalize(raw) == expected


@pytest.mark.parametrize(
    "content_type",
    [
        "application/pdf",
        "image/jpeg",
        "image/jpg",  # alias
        "IMAGE/PNG",  # uppercase
        "image/heic",
        "image/webp",
        "image/tiff",
    ],
)
def test_is_supported_accepts_valid(content_type: str) -> None:
    assert FileValidation.is_supported(content_type)


def test_is_supported_rejects_unknown() -> None:
    assert not FileValidation.is_supported("application/octet-stream")


@pytest.mark.parametrize(
    "content_type",
    ["image/heic", "image/heif", "image/webp", "image/tiff", "image/bmp", "image/gif"],
)
def test_needs_conversion(content_type: str) -> None:
    assert FileValidation.needs_conversion(content_type)


@pytest.mark.parametrize(
    "content_type",
    ["application/pdf", "image/jpeg", "image/jpg", "image/png"],
)
def test_no_conversion_needed(content_type: str) -> None:
    assert not FileValidation.needs_conversion(content_type)


@pytest.mark.parametrize(
    ("content_type", "expected_ext"),
    [
        ("image/jpeg", "jpg"),
        ("image/jpg", "jpg"),  # alias resolves before lookup
        ("IMAGE/PNG", "png"),  # uppercase
        ("image/tiff; dpi=300", "tiff"),  # parameters stripped
        ("application/pdf", "pdf"),
        ("application/unknown", "bin"),  # fallback
    ],
)
def test_get_extension(content_type: str, expected_ext: str) -> None:
    assert FileValidation.get_extension(content_type) == expected_ext
