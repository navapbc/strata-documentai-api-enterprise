"""Expansion of spec YAML shorthand headers into flat field dictionaries.

Handles _fields, _checkbox_yes_no, _each, and _repeat headers.
Called by spec_loader.load_revision before field registration.
"""

from __future__ import annotations

import re
from typing import Any, NamedTuple

from documentai_api.constants.forms import (
    CHECKBOX_GROUP_TYPE,
    CHECKBOX_YES_NO,
    NO_CHECKBOX,
    REMOVE_IF_MISSING_KEY,
    YES_CHECKBOX,
)

REPEAT_HEADER = "_repeat"
FIELDS_HEADER = "_fields"
_FIELDS_KEY_RE = re.compile(r"^_fields(_s\d+)?$")
YES_NO_HEADER = "_checkbox_yes_no"

EACH_HEADER = "_each"
_EACH_NAME_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")

FOLLOW_UPS = ("_if_yes", "_if_no")
_MIN_PARTS = 2
_MAX_PARTS = 7


class RepeatExpansion(NamedTuple):
    """Return value of _expand_repeats: expanded fields plus table metadata."""

    fields: dict[str, Any]
    declared_tables: set[str]
    across_tables: set[str]
    row_keys: dict[str, str]


# ---------------------------------------------------------------------------
# Shared helpers
# ---------------------------------------------------------------------------


def _check_header_depth(spec_name: str, key: str, parts: list[str], kind: str, header: str) -> None:
    """Raise if the dotted key has fewer than _MIN_PARTS or more than _MAX_PARTS segments."""
    if not _MIN_PARTS <= len(parts) <= _MAX_PARTS:
        raise ValueError(
            f"{spec_name}: {key}: a {kind} must be 'section.{header}' or 'section.group.{header}'"
        )


def _is_yes_no_header(key: str, entry: Any) -> bool:
    """True when key ends with the yes/no header suffix and entry is a dict."""
    return key.endswith(f".{YES_NO_HEADER}") and isinstance(entry, dict)


def _is_valid_yes_no_header(key: str) -> bool:
    """True when a yes/no header key has a valid depth (2-7 parts)."""
    return _MIN_PARTS <= len(key.split(".")) <= _MAX_PARTS


def _is_each_header(key: str, entry: Any) -> bool:
    """True when key ends with the each header suffix and entry is a dict."""
    return key.endswith(f".{EACH_HEADER}") and isinstance(entry, dict)


def _is_valid_each_header(key: str) -> bool:
    """True when an each header key has exactly 3 parts (section.template._each)."""
    return len(key.split(".")) == 3


def _is_repeat_header(key: str, entry: Any) -> bool:
    """True when key ends with the repeat header suffix and entry is a dict."""
    return key.endswith(f".{REPEAT_HEADER}") and isinstance(entry, dict)


def _is_valid_repeat_header(key: str) -> bool:
    """True when a repeat header key has 3 or 4 parts (section.table._repeat or section.table.child._repeat)."""
    return len(key.split(".")) in (3, 4)


def _yes_no_pair(
    spec_name: str, key: str, group: str, entry: dict[str, Any]
) -> list[tuple[str, dict[str, Any]]]:
    """Return the (key, entry) pair for the yes_checkbox and no_checkbox children of a group."""
    base = {k: v for k, v in entry.items() if k not in ("label", "type", "yes", "no", *FOLLOW_UPS)}
    base["type"] = "checkbox"
    if entry.get("label"):
        base["group_label"] = entry["label"]

    pair = []
    for name, label in ((YES_CHECKBOX, "Yes"), (NO_CHECKBOX, "No")):
        overrides = entry.get(label.lower(), {})
        if not isinstance(overrides, dict):
            raise ValueError(f"{spec_name}: {key}: yes/no overrides must be inline tables")
        pair.append((f"{group}.{name}", {**base, "label": label, **overrides}))
    return pair


# ---------------------------------------------------------------------------
# _fields expansion
# ---------------------------------------------------------------------------


def _extract_field_defaults(
    spec_name: str, key: str, entry: dict[str, Any]
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Return (defaults, fields) from a _fields entry, raising on unknown keys or empty fields."""
    defaults: dict[str, Any] = {}
    if "_page" in entry:
        defaults["page"] = entry["_page"]
    if "_type" in entry:
        defaults["type"] = entry["_type"]
    if defaults.get("type") == CHECKBOX_GROUP_TYPE:
        defaults["type"] = "checkbox"
    unknown = [k for k in entry if k.startswith("_") and k not in ("_page", "_type")]
    if unknown:
        raise ValueError(f"{spec_name}: {key}: unknown key {unknown[0]!r}")
    fields = {k: v for k, v in entry.items() if not k.startswith("_")}
    if not fields:
        raise ValueError(f"{spec_name}: {key}: has no fields")
    return defaults, fields


def _expand_yes_no_children(
    spec_name: str,
    key: str,
    name: str,
    group: str,
    merged: dict[str, Any],
    children: dict[str, Any],
    defaults: dict[str, Any],
) -> list[tuple[str, dict[str, Any]]]:
    """Expand a checkbox_yes_no field and its follow-up children into (key, entry) pairs."""
    expanded = _yes_no_pair(spec_name, key, group, merged)
    for child, child_value in children.items():
        if isinstance(child_value, str):
            child_value = {"label": child_value}
        elif not isinstance(child_value, dict):
            raise ValueError(
                f"{spec_name}: {key}: {name}.{child} must be a label or an inline table"
            )
        child_entry = {k: v for k, v in defaults.items() if k != "type"}
        expanded.append((f"{group}.{child}", {**child_entry, **child_value}))
    return expanded


def _expand_fields(spec_name: str, data: dict[str, Any]) -> dict[str, Any]:
    """Expand `["prefix._fields"]` shorthand tables into one full entry per field."""
    out: dict[str, Any] = {}
    for key, value_ in data.items():
        parts = key.split(".")
        is_tables = isinstance(value_, dict) or (
            isinstance(value_, list) and value_ and all(isinstance(t, dict) for t in value_)
        )
        if not _FIELDS_KEY_RE.match(parts[-1]) or not is_tables:
            out[key] = value_
            continue
        _check_header_depth(spec_name, key, parts, "fields table", FIELDS_HEADER)

        prefix = ".".join(parts[:-1])
        for entry in value_ if isinstance(value_, list) else [value_]:
            defaults, fields = _extract_field_defaults(spec_name, key, entry)
            for name, value in fields.items():
                if isinstance(value, str):
                    value = {"label": value}
                elif not isinstance(value, dict):
                    raise ValueError(
                        f"{spec_name}: {key}: {name} must be a label or an inline table"
                    )
                if value.get("type") == CHECKBOX_GROUP_TYPE:
                    raise ValueError(
                        f"{spec_name}: {key}: {name}: a single field can't be a "
                        f"{CHECKBOX_GROUP_TYPE!r}; set it as the table's _type, or use 'checkbox'"
                    )
                merged = {**defaults, **value}
                children: dict[str, Any] = {}
                for follow_up in FOLLOW_UPS:
                    given = merged.get(follow_up)
                    if given is None:
                        continue
                    if merged.get("type") != CHECKBOX_YES_NO:
                        raise ValueError(
                            f"{spec_name}: {key}: {name}: {follow_up} only goes on a "
                            f"{CHECKBOX_YES_NO!r} field"
                        )
                    if not isinstance(given, dict):
                        raise ValueError(
                            f"{spec_name}: {key}: {name}: {follow_up} must be a table of fields"
                        )
                    children.update(given)
                for follow_up in FOLLOW_UPS:
                    merged.pop(follow_up, None)
                if merged.get("type") == CHECKBOX_YES_NO:
                    expanded = _expand_yes_no_children(
                        spec_name, key, name, f"{prefix}.{name}", merged, children, defaults
                    )
                else:
                    expanded = [(f"{prefix}.{name}", merged)]
                for new_key, new_entry in expanded:
                    if new_key in data or new_key in out:
                        raise ValueError(
                            f"{spec_name}: {key}: expands to {new_key!r}, which already exists"
                        )
                    out[new_key] = new_entry

    return out


# ---------------------------------------------------------------------------
# _checkbox_yes_no expansion
# ---------------------------------------------------------------------------


def _expand_yes_no(spec_name: str, data: dict[str, Any]) -> dict[str, Any]:
    """Expand `["prefix._checkbox_yes_no"]` into the `yes_checkbox` / `no_checkbox` entry pair."""
    out: dict[str, Any] = {}
    for key, entry in data.items():
        if not _is_yes_no_header(key, entry):
            out[key] = entry
            continue
        if not _is_valid_yes_no_header(key):
            raise ValueError(
                f"{spec_name}: {key}: a yes/no header must be 'section.{YES_NO_HEADER}' "
                f"or 'section.group.{YES_NO_HEADER}'"
            )
        allowed = {"_page", "_label", "yes", "no"}
        unknown = [k for k in entry if k not in allowed]
        if unknown:
            raise ValueError(f"{spec_name}: {key}: unknown key {unknown[0]!r}")

        base: dict[str, Any] = {"type": "checkbox"}
        if "_page" in entry:
            base["page"] = entry["_page"]
        if "_label" in entry:
            base["group_label"] = entry["_label"]

        prefix = ".".join(key.split(".")[:-1])
        for name, label, overrides in (
            (YES_CHECKBOX, "Yes", entry.get("yes", {})),
            (NO_CHECKBOX, "No", entry.get("no", {})),
        ):
            if not isinstance(overrides, dict):
                raise ValueError(f"{spec_name}: {key}: yes/no overrides must be inline tables")
            new_key = f"{prefix}.{name}"
            if new_key in data or new_key in out:
                raise ValueError(
                    f"{spec_name}: {key}: expands to {new_key!r}, which already exists"
                )
            out[new_key] = {**base, "label": label, **overrides}

    return out


# ---------------------------------------------------------------------------
# _each expansion
# ---------------------------------------------------------------------------


def _validate_each_names(spec_name: str, key: str, names: Any) -> None:
    """Raise if names is not a non-empty list of unique identifier strings."""
    if (
        not isinstance(names, list)
        or not names
        or not all(isinstance(n, str) and _EACH_NAME_RE.match(n) for n in names)
        or len(set(names)) != len(names)
    ):
        raise ValueError(f"{spec_name}: {key}: names must be a list of unique identifiers")


def _expand_each_field(
    spec_name: str,
    key: str,
    entry: dict[str, Any],
    parts: list[str],
    names: list[str],
    row_labels: dict[str, str],
    template_key: str,
    data: dict[str, Any],
    out: dict[str, Any],
) -> None:
    """Expand one _each template field into one entry per name."""
    acroform = entry.get("acroform")
    if len(names) > 1 and acroform and "{name}" not in acroform and "{n}" not in acroform:
        raise ValueError(
            f"{spec_name}: {key}: acroform must contain '{{name}}' or '{{n}}' "
            f"when its each header has more than one name"
        )
    for n, name in enumerate(names, start=1):
        row = dict(entry)
        if row_labels.get(name):
            row["row_label"] = row_labels[name]
            row["each_group"] = template_key
        if row.get("acroform"):
            row["acroform"] = row["acroform"].replace("{name}", name).replace("{n}", str(n))
        new_key = f"{parts[0]}.{name}.{parts[2]}"
        if new_key in data or new_key in out:
            raise ValueError(f"{spec_name}: {key}: expands to {new_key!r}, which already exists")
        out[new_key] = row


def _expand_each(spec_name: str, data: dict[str, Any]) -> dict[str, Any]:
    """Expand `["section.template._each"]` headers into one named group per entry of `names`."""
    headers: dict[str, list[str]] = {}
    labels: dict[str, dict[str, str]] = {}
    for key, entry in data.items():
        if not _is_each_header(key, entry):
            continue
        parts = key.split(".")
        if not _is_valid_each_header(key):
            raise ValueError(
                f"{spec_name}: {key}: an each header must be 'section.template.{EACH_HEADER}'"
            )
        names = entry.get("_names", entry.get("names"))
        _validate_each_names(spec_name, key, names)
        template_key = ".".join(parts[:2])
        labels[template_key] = dict(entry.get("_labels") or entry.get("labels") or {})
        headers[template_key] = names

    out: dict[str, Any] = {}
    used: set[str] = set()

    for key, entry in data.items():
        if _is_each_header(key, entry):
            continue
        parts = key.split(".")
        if key == "meta" or not isinstance(entry, dict) or len(parts) != 3:
            out[key] = entry
            continue
        template_key = ".".join(parts[:2])
        if template_key not in headers:
            out[key] = entry
            continue
        used.add(template_key)
        _expand_each_field(
            spec_name,
            key,
            entry,
            parts,
            headers[template_key],
            labels.get(template_key, {}),
            template_key,
            data,
            out,
        )

    empty = set(headers) - used
    if empty:
        raise ValueError(f"{spec_name}: [{min(empty)}.{EACH_HEADER}] has no fields")

    return out


# ---------------------------------------------------------------------------
# _repeat expansion
# ---------------------------------------------------------------------------


def _expand_repeats(spec_name: str, data: dict[str, Any]) -> RepeatExpansion:
    """Expand `_repeat` headers into N indexed rows of a repeating table."""
    headers: dict[str, dict[str, Any]] = {}
    across_tables: set[str] = set()
    row_keys: dict[str, str] = {}
    for key, entry in data.items():
        if not _is_repeat_header(key, entry):
            continue
        parts = key.split(".")
        if not _is_valid_repeat_header(key):
            raise ValueError(
                f"{spec_name}: {key}: a repeat header must be 'section.table.{REPEAT_HEADER}' "
                f"or 'section.table.child.{REPEAT_HEADER}'"
            )
        instances = entry.get("_instances", entry.get("instances"))
        if isinstance(instances, bool) or not isinstance(instances, int) or instances < 1:
            raise ValueError(f"{spec_name}: {key}: instances must be a positive integer")
        pages = entry.get("_pages", entry.get("pages"))
        if pages is not None and (
            not isinstance(pages, list)
            or len(pages) != instances
            or not all(isinstance(pg, int) and not isinstance(pg, bool) for pg in pages)
        ):
            raise ValueError(f"{spec_name}: {key}: pages must be {instances} integers")
        table = ".".join(parts[:-1])
        headers[table] = {
            "instances": instances,
            "pages": pages,
            "row_numbers": bool(entry.get("_row_numbers", entry.get("row_numbers"))),
        }
        if entry.get("_arrange", entry.get("arrange")) == "across":
            across_tables.add(table)
        if entry.get(REMOVE_IF_MISSING_KEY):
            row_keys[table] = str(entry[REMOVE_IF_MISSING_KEY])

    for table_key in headers:
        parent = table_key.rsplit(".", 1)[0]
        if table_key.count(".") == 2 and parent not in headers:
            raise ValueError(
                f"{spec_name}: [{table_key}.{REPEAT_HEADER}] needs a [{parent}.{REPEAT_HEADER}] header"
            )

    def check_placeholder(key: str, entry: dict[str, Any], placeholder: str, rows: int) -> None:
        if rows > 1 and entry.get("acroform") and placeholder not in entry["acroform"]:
            raise ValueError(
                f"{spec_name}: {key}: acroform must contain '{placeholder}' when its repeat "
                f"has more than one row"
            )

    def fill(row: dict[str, Any], **values: int) -> None:
        if row.get("acroform"):
            for name, number in values.items():
                row["acroform"] = row["acroform"].replace("{" + name + "}", str(number))

    out: dict[str, Any] = {}
    used: set[str] = set()

    for key, entry in data.items():
        parts = key.split(".")
        if key == "meta" or not isinstance(entry, dict):
            out[key] = entry
            continue
        if _is_repeat_header(key, entry):
            continue
        parts = key.split(".")
        if "instances" in entry or "_instances" in entry:
            raise ValueError(
                f"{spec_name}: {key}: instances belongs on a [<section>.<table>.{REPEAT_HEADER}] header"
            )

        table_key = None
        groups: list[str] = []
        for length in (3, 2):
            candidate = ".".join(parts[:length])
            if len(parts) > length and candidate in headers:
                table_key, groups = candidate, parts[length:-1]
                break
        if table_key is None:
            out[key] = entry
            continue

        header = headers[table_key]
        used.add(table_key)
        field_id = parts[-1]
        suffix = ".".join([*groups, field_id])

        if table_key.count(".") == 1:
            check_placeholder(key, entry, "{n}", header["instances"])
            for i in range(header["instances"]):
                row = dict(entry)
                if header.get("row_numbers") and "format" not in row:
                    row["format"] = "row_number"
                if header.get("pages"):
                    row["page"] = header["pages"][i]
                fill(row, n=i + 1)
                out[f"{table_key}.{i}.{suffix}"] = row
            continue

        parent_key, child = table_key.rsplit(".", 1)
        parent_rows = headers[parent_key]["instances"]
        check_placeholder(key, entry, "{n}", parent_rows)
        check_placeholder(key, entry, "{m}", header["instances"])
        for i in range(parent_rows):
            for j in range(header["instances"]):
                row = dict(entry)
                if header.get("pages"):
                    row["page"] = header["pages"][j]
                fill(row, n=i + 1, m=j + 1)
                out[f"{parent_key}.{i}.{child}.{j}.{suffix}"] = row

    empty = set(headers) - used
    if empty:
        raise ValueError(f"{spec_name}: [{min(empty)}.{REPEAT_HEADER}] has no fields")

    return RepeatExpansion(out, set(headers), across_tables, row_keys)


def expand_spec(spec_name: str, data: dict[str, Any]) -> RepeatExpansion:
    """Run all four expansion passes and return the final RepeatExpansion."""
    fields = _expand_fields(spec_name, data)
    fields = _expand_yes_no(spec_name, fields)
    fields = _expand_each(spec_name, fields)
    return _expand_repeats(spec_name, fields)
