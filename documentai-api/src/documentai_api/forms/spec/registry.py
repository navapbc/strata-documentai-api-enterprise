"""Standard form registry: loads YAML spec files and provides form/revision lookup."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from documentai_api.forms.spec.footer import (
    SEARCH_LINES,
    normalize_footer,
)
from documentai_api.forms.spec.loader import load_revision
from documentai_api.forms.spec.types import (
    FieldMappings,
    FormDefinition,
    RevisionDefinition,
    SpecField,
)
from documentai_api.logging import get_logger

if TYPE_CHECKING:
    from documentai_api.utils.schemas import DocumentSchema

logger = get_logger(__name__)

_FORMS_DIR = Path(__file__).parent.parent
_PRODUCTION_FORMS_DIR = _FORMS_DIR / "definitions"

SPEC_FILENAME = "spec.yaml"


def _load_registry(forms_dir: Path) -> dict[str, FormDefinition]:
    """Walk forms_dir for spec.yaml files; each is one revision, grouped into forms by [meta] form_slug."""
    registry: dict[str, FormDefinition] = {}

    if not forms_dir.is_dir():
        logger.debug(f"Standard form directory not found: {forms_dir}")
        return registry

    for spec_path in sorted(forms_dir.rglob(SPEC_FILENAME)):
        try:
            meta, rev = load_revision(spec_path)
        except Exception as e:
            logger.warning(f"Failed to load standard form spec {spec_path}: {e}")
            continue

        form_id = meta.form_slug
        defn = registry.setdefault(
            form_id, FormDefinition(form_id=form_id, title=meta.title or form_id)
        )
        defn.revisions.append(rev)
        # union built from revisions only — never seeded with the default
        defn.form_textract_features = sorted(
            set(defn.form_textract_features) | set(rev.textract_features)
        )
        logger.info(f"Loaded standard form: {form_id!r} revision {rev.revision!r}")

    return registry


@lru_cache(maxsize=1)
def _get_registry(forms_dir: Path) -> dict[str, FormDefinition]:
    return _load_registry(forms_dir)


def get_registry(forms_dir: Path | None = None) -> dict[str, FormDefinition]:
    return _get_registry(forms_dir or _PRODUCTION_FORMS_DIR)


def get_form_definition(
    standard_form_id: str, forms_dir: Path | None = None
) -> FormDefinition | None:
    """Return the FormDefinition for a form_id, or None if not registered."""
    if forms_dir is not None:
        return _get_registry(forms_dir).get(standard_form_id)
    return _get_registry(_PRODUCTION_FORMS_DIR).get(standard_form_id)


@lru_cache(maxsize=1)
def _display_names() -> dict[str, dict[str, str]]:
    """{document type or form id: {field path: display name}} for every production form."""
    names: dict[str, dict[str, str]] = {}
    for form in get_registry().values():
        for rev in form.revisions:
            key = rev.document_type or f"{form.form_id} {rev.revision}"
            by_path = {m.path.lower(): m.display_name for m in rev.fields}
            names[key.lower()] = by_path
            # jobs record the form id as their document class: any revision's names serve it
            for path, name in by_path.items():
                names.setdefault(form.form_id.lower(), {}).setdefault(path, name)
    return names


_FORMAT_FIELD_TYPES = {"date": "date", "money": "currency"}


def _field_type(spec_field: SpecField) -> str:
    """The API field type (the viewer's palette key) for a spec field."""
    if spec_field.type in ("checkbox", "radio"):
        return "boolean"
    return _FORMAT_FIELD_TYPES.get(spec_field.format or "", "string")


@lru_cache(maxsize=1)
def _field_types() -> dict[str, dict[str, str]]:
    """{document type or form id: {field path: API field type}} for every production form."""
    types: dict[str, dict[str, str]] = {}
    for form in get_registry().values():
        for rev in form.revisions:
            key = rev.document_type or f"{form.form_id} {rev.revision}"
            by_path = {m.path.lower(): _field_type(m) for m in rev.fields}
            types[key.lower()] = by_path
            for path, ftype in by_path.items():
                types.setdefault(form.form_id.lower(), {}).setdefault(path, ftype)
    return types


def get_field_type(document_type: str, field_path: str) -> str | None:
    """The API field type of a standard-form field (boolean, date, currency, string), if known."""
    return _field_types().get(document_type.lower(), {}).get(field_path.lower())


@lru_cache(maxsize=1)
def _section_display_names() -> dict[str, dict[str, str]]:
    """{document type or form id: {section id: display name}} for every production form."""
    names: dict[str, dict[str, str]] = {}
    for form in get_registry().values():
        for rev in form.revisions:
            key = rev.document_type or f"{form.form_id} {rev.revision}"
            names[key.lower()] = dict(rev.section_display_names)
            for section, name in rev.section_display_names.items():
                names.setdefault(form.form_id.lower(), {}).setdefault(section, name)
    return names


def get_section_display_name(document_type: str, field_path: str) -> str | None:
    """The spec's display name for the section a field of a standard form belongs to."""
    section = field_path.split(".", 1)[0]
    return _section_display_names().get(document_type.lower(), {}).get(section)


def get_display_name(document_type: str, field_path: str) -> str | None:
    """The spec's display name for a field of a standard form, or None if it has none."""
    return _display_names().get(document_type.lower(), {}).get(field_path.lower())


def get_standard_form_schemas(forms_dir: Path | None = None) -> dict[str, DocumentSchema]:
    """Return DocumentSchema entries for all standard form revisions.

    Keyed by the revision's explicit `document_type` if set, otherwise "{form_id} {revision}".
    The category field is set to the form_id so callers can resolve back to the FormDefinition.
    """
    from documentai_api.utils.schemas import DocumentSchema, SchemaField

    result: dict[str, DocumentSchema] = {}
    for form in get_registry(forms_dir or _PRODUCTION_FORMS_DIR).values():
        for rev in form.revisions:
            fields: dict[str, SchemaField] = {}
            for mapping in rev.fields:
                name = mapping.path
                fields.setdefault(
                    name,
                    SchemaField(name=name, type=mapping.type, description=mapping.description),
                )

            key = rev.document_type or f"{form.form_id} {rev.revision}"
            result[key] = DocumentSchema(
                document_type=key,
                description=f"{form.title} (revision {rev.revision})",
                fields=list(fields.values()),
                category=form.form_id,
            )

    return result


def match_revision(form: FormDefinition, page_lines: list[list[str]]) -> RevisionDefinition | None:
    """Return the first revision whose footer pattern matches any page's edge lines."""
    for rev in form.revisions:
        if not rev.footer_pattern:
            continue

        for lines in page_lines:
            if rev.footer_position == "top":
                candidate = " ".join(lines[:SEARCH_LINES])
            else:
                candidate = " ".join(lines[-SEARCH_LINES:])
            if rev.footer_pattern.search(normalize_footer(candidate)):
                return rev

    return None


def apply_revision(form: FormDefinition, revision: RevisionDefinition) -> FormDefinition:
    """Return a copy of `form` carrying `revision`'s field mappings."""
    from dataclasses import fields as dc_fields

    mapping_kwargs = {f.name: getattr(revision, f.name) for f in dc_fields(FieldMappings)}
    return FormDefinition(
        form_id=form.form_id,
        title=form.title,
        revisions=form.revisions,
        **mapping_kwargs,
    )
