"""Form reader: flatten stored standard-form output (nested `sections`) to dotted field keys."""

from typing import Any

from documentai_api.dtos.processing import ReaderResult
from documentai_api.logging import get_logger

logger = get_logger(__name__)

FORM_SOURCES = frozenset({"acroform", "textract_standard_form"})


def is_form_output(result_json: dict[str, Any]) -> bool:
    """True when the stored result claims to come from a standard-form pipeline."""
    return result_json.get("source") in FORM_SOURCES


def has_standard_structure(result_json: dict[str, Any]) -> bool:
    """True when stored output has the standard form shape: source, form id and dict sections."""
    return (
        result_json.get("source") in FORM_SOURCES
        and isinstance(result_json.get("form"), str)
        and bool(result_json["form"])
        and isinstance(result_json.get("sections"), dict)
    )


def _flatten(node: Any, prefix: str, out: dict[str, Any]) -> None:
    """Flatten with the same keys as utils.form_output.flat_key: "a.b", "a.t[0].c"."""
    if isinstance(node, dict):
        for key, child in node.items():
            _flatten(child, f"{prefix}.{key}" if prefix else key, out)
    elif isinstance(node, list):
        for idx, child in enumerate(node):
            _flatten(child, f"{prefix}[{idx}]", out)
    else:
        out[prefix] = node


def read_form_output(
    result_json: dict[str, Any],
    include_geometry: bool = False,
    confidence_map_list: list[dict[str, float]] | None = None,
) -> ReaderResult:
    """Extract values from stored form output.

    Confidence is not stored in the result file; pass the DDB `fieldConfidenceScores` list to
    keep invalid/fallback scores accurate. Without it every field defaults to 1.0.
    """
    if not has_standard_structure(result_json):
        logger.warning("Stored form output does not have the standard structure; ignoring")
        return ReaderResult.empty()

    field_values: dict[str, Any] = {}
    _flatten(result_json.get("sections", {}), "", field_values)

    if confidence_map_list is None:
        confidence_map_list = [{name: 1.0} for name in field_values]

    raw_geometry: dict[str, Any] = result_json.get("geometry") or {}
    field_geometry: dict[str, Any] = (
        {
            k: {
                "geometry": [
                    {
                        "boundingBox": {
                            "left": v.get("left", v.get("Left")),
                            "top": v.get("top", v.get("Top")),
                            "width": v.get("width", v.get("Width")),
                            "height": v.get("height", v.get("Height")),
                        },
                        "page": v.get("page", v.get("Page")),
                    }
                ]
            }
            for k, v in raw_geometry.items()
        }
        if include_geometry
        else {}
    )

    return ReaderResult(
        field_confidence_map_list=confidence_map_list,
        field_values=field_values,
        field_geometry=field_geometry,
        empty_fields=[name for name, value in field_values.items() if not value],
    )
