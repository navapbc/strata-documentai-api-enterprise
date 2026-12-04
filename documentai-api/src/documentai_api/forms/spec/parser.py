"""YAML front end for form specs.

A spec.yaml is a tree: `meta:` plus `sections:`, where a node is a label string (a text field), a
mapping with `type`/`label`/... (a field) or a mapping with `fields:` (a group):

    sections:
      household_members:
        page: 2
        fields:
          members:
            repeat: 8
            fields:
              name: "NAME (Last, First, Middle)"
              applying_for: {type: checkbox_yes_no, label: "APPLYING FOR (Yes or No)"}

`load_spec_parser` turns the tree into flat, header-keyed data
(`"section.table._repeat"`, `"section.group._fields"`, ...) consumed by the expanders and loader.

Labels are the one thing enforced here, because the parsed value hides how it was written: a label
must be a double-quoted string, since unquoted YAML turns `Apt. #` into `Apt.` and `YES` into a
boolean. Scalars follow the YAML 1.2 core rules (only `true`/`false` are booleans, so `yes`/`no`
stay strings) and duplicate keys are rejected, both reported with their line number.
"""

from __future__ import annotations

import re
from typing import Any

import yaml

from documentai_api.constants.forms import (
    CHECKBOX_GROUP_TYPE,
    CHECKBOX_YES_NO,
    REMOVE_IF_MISSING_KEY,
)

# Attributes a container (a section, group, table or named-row template) may carry.
_CONTAINER_KEYS = {
    "page",
    "required",
    "validated",
    "type",
    "label",
    "display_name",
    "repeat",
    "pages",
    "row_numbers",
    "arrange",
    REMOVE_IF_MISSING_KEY,
    "each",
    "fields",
}
_CONTAINER_TYPES = {CHECKBOX_GROUP_TYPE, CHECKBOX_YES_NO, "checkbox"}
_INT_RE = re.compile(r"^[-+]?[0-9]+$")


class Text(str):
    """A string scalar that remembers how and where it was written."""

    quoted: bool
    line: int

    def __new__(cls, value: str, quoted: bool, line: int) -> Text:
        obj = super().__new__(cls, value)
        obj.quoted = quoted
        obj.line = line
        return obj


class Node(dict[str, Any]):
    """A parsed mapping that remembers the line of itself and of each key."""

    line: int
    key_lines: dict[str, int]


class _Reader:
    def __init__(self, spec_name: str) -> None:
        self.spec_name = spec_name

    def fail(self, line: int, message: str) -> ValueError:
        return ValueError(f"{self.spec_name}:{line}: {message}")

    def scalar(self, node: yaml.ScalarNode) -> Any:
        line = node.start_mark.line + 1
        if node.style in ('"', "'", "|", ">"):
            return Text(node.value, node.style == '"', line)
        value = node.value
        if value in ("true", "True", "TRUE"):
            return True
        if value in ("false", "False", "FALSE"):
            return False
        if value in ("", "~", "null", "Null", "NULL"):
            return None
        if _INT_RE.match(value):
            return int(value)
        return Text(value, False, line)

    def build(self, node: yaml.Node) -> Any:
        if isinstance(node, yaml.ScalarNode):
            return self.scalar(node)
        if isinstance(node, yaml.SequenceNode):
            return [self.build(child) for child in node.value]
        if isinstance(node, yaml.MappingNode):
            result = Node()
            result.line = node.start_mark.line + 1
            result.key_lines = {}
            for key_node, value_node in node.value:
                if not isinstance(key_node, yaml.ScalarNode):
                    raise self.fail(key_node.start_mark.line + 1, "keys must be plain names")
                key = str(key_node.value)
                line = key_node.start_mark.line + 1
                if key in result:
                    raise self.fail(line, f"duplicate key {key!r}")
                result[key] = self.build(value_node)
                result.key_lines[key] = line
            return result
        raise self.fail(node.start_mark.line + 1, "unsupported YAML node")

    def label(self, value: Any, line: int, where: str) -> str:
        """Check the label standard and return the plain string."""
        if not isinstance(value, Text) or not value.strip():
            raise self.fail(line, f"{where}: label must be a non-empty string")
        if not value.quoted:
            raise self.fail(line, f'{where}: label must be double-quoted: "{value}"')
        if value != value.strip() or "\n" in value or "\t" in value:
            raise self.fail(line, f"{where}: label has leading/trailing space, a newline or a tab")
        return str(value)


def _plain(value: Any) -> Any:
    """Strip the Text/Node wrappers so the data compares equal to parsed YAML."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_plain(v) for v in value]
    if isinstance(value, str):
        return str(value)
    return value


class _Walker:
    def __init__(self, reader: _Reader) -> None:
        self.reader = reader
        self.out: dict[str, Any] = {}
        self.table_counts: dict[str, int] = {}
        self.section_names: dict[str, str] = {}

    def field_entry(self, name: str, value: Any, where: str, line: int) -> Any:
        """A field's inline mapping, with labels checked."""
        reader = self.reader
        if not isinstance(value, Node):
            raise reader.fail(
                line, f"{where}.{name}: a field is an inline mapping with a label and a description"
            )

        entry: dict[str, Any] = {}
        for key, item in value.items():
            item_line = value.key_lines[key]
            if key == "label":
                entry[key] = reader.label(item, item_line, f"{where}.{name}")
            elif key in ("yes", "no") and isinstance(item, Node):
                entry[key] = {
                    k: reader.label(v, item.key_lines[k], f"{where}.{name}.{key}")
                    if k == "label"
                    else _plain(v)
                    for k, v in item.items()
                }
            elif key in ("_if_yes", "_if_no") and isinstance(item, Node):
                entry[key] = {
                    child: self.field_entry(child, v, f"{where}.{name}", item.key_lines[child])
                    for child, v in item.items()
                }
            else:
                entry[key] = _plain(item)
        if "label" not in entry and entry.get("type") != CHECKBOX_YES_NO:
            raise reader.fail(value.line, f"{where}.{name}: field has no label")
        return entry

    def flush(self, prefix: list[str], defaults: dict[str, Any], fields: dict[str, Any]) -> None:
        if not fields:
            return
        base = ".".join(prefix)
        count = self.table_counts.get(base, 0)
        self.table_counts[base] = count + 1
        table: dict[str, Any] = {}
        for key, reserved in (
            ("page", "_page"),
            ("type", "_type"),
        ):
            if key in defaults:
                table[reserved] = defaults[key]
        table.update(fields)
        self.out[f"{base}._fields" + (f"_s{count}" if count else "")] = table

    def container(
        self,
        prefix: list[str],
        node: Node,
        inherited: dict[str, Any],
        where: str,
        in_repeat: bool = False,
    ) -> None:
        reader = self.reader
        unknown = [k for k in node if k not in _CONTAINER_KEYS]
        if unknown:
            raise reader.fail(node.key_lines[unknown[0]], f"{where}: unknown key {unknown[0]!r}")

        defaults = dict(inherited)
        for key in ("page", "required", "validated"):
            if key in node:
                defaults[key] = _plain(node[key])
        own_type = _plain(node["type"]) if "type" in node else None
        if own_type is not None and own_type not in _CONTAINER_TYPES:
            raise reader.fail(
                node.key_lines["type"], f"{where}: type must be one of {sorted(_CONTAINER_TYPES)}"
            )
        if "label" in node:
            reader.label(node["label"], node.key_lines["label"], where)

        if len(prefix) == 1:
            name = node.get("display_name")
            if not isinstance(name, Text) or not name.strip():
                raise reader.fail(node.line, f"{where}: a section needs a display_name")
            self.section_names[prefix[0]] = str(name)
        elif "display_name" in node:
            raise reader.fail(
                node.key_lines["display_name"], f"{where}: display_name belongs on a section"
            )

        if "repeat" in node:
            if not (len(prefix) == 2 or (len(prefix) == 3 and in_repeat)) or not isinstance(
                node["repeat"], int
            ):
                raise reader.fail(
                    node.key_lines["repeat"],
                    f"{where}: repeat needs an integer and sits directly in a section or in a repeat",
                )
            header: dict[str, Any] = {"_instances": node["repeat"]}
            if "pages" in node:
                header["_pages"] = _plain(node["pages"])
            if "row_numbers" in node:
                header["_row_numbers"] = bool(_plain(node["row_numbers"]))
            if "arrange" in node:
                if _plain(node["arrange"]) not in ("across", "down"):
                    raise reader.fail(
                        node.key_lines["arrange"], f"{where}: arrange must be 'across' or 'down'"
                    )
                header["_arrange"] = _plain(node["arrange"])
            if REMOVE_IF_MISSING_KEY in node:
                key = _plain(node[REMOVE_IF_MISSING_KEY])
                if not isinstance(key, str) or not key:
                    raise reader.fail(
                        node.key_lines[REMOVE_IF_MISSING_KEY],
                        f"{where}: {REMOVE_IF_MISSING_KEY} names a field of the repeat",
                    )
                header[REMOVE_IF_MISSING_KEY] = key
            self.out[".".join(prefix) + "._repeat"] = header
        else:
            for needs in ("pages", "row_numbers", "arrange", REMOVE_IF_MISSING_KEY):
                if needs in node:
                    raise reader.fail(node.key_lines[needs], f"{where}: {needs} needs repeat")

        if "each" in node:
            if len(prefix) != 2 or "repeat" in node:
                raise reader.fail(
                    node.key_lines["each"],
                    f"{where}: each sits directly in a section, without repeat",
                )
            each = node["each"]
            if isinstance(each, Node):
                # { name: "Printed row label", ... }: the label is what the row is found by
                labels = {
                    str(name): reader.label(text, each.key_lines[name], f"{where}.each.{name}")
                    for name, text in each.items()
                }
                self.out[".".join(prefix) + "._each"] = {
                    "_names": list(labels),
                    "_labels": labels,
                }
            else:
                self.out[".".join(prefix) + "._each"] = {"_names": _plain(each)}

        fields = node.get("fields")
        if not isinstance(fields, Node):
            raise reader.fail(node.line, f"{where}: needs a fields mapping")

        segment: dict[str, Any] = {}
        seg_defaults = dict(defaults)
        if own_type is not None:
            seg_defaults["type"] = own_type
        for name, value in fields.items():
            line = fields.key_lines[name]
            if isinstance(value, Node) and "fields" in value:
                self.flush(prefix, seg_defaults, segment)
                segment = {}
                self.container(
                    [*prefix, name], value, defaults, f"{where}.{name}", "repeat" in node
                )
            else:
                segment[name] = self.field_entry(name, value, where, line)
        self.flush(prefix, seg_defaults, segment)


def load_spec_parser(text: str, spec_name: str) -> tuple[dict[str, Any], dict[str, Any]]:
    """Parse a spec.yaml into (meta, flat header-keyed data)."""
    reader = _Reader(spec_name)
    try:
        root = yaml.compose(text, Loader=yaml.SafeLoader)
    except yaml.YAMLError as e:
        mark = getattr(e, "problem_mark", None)
        line = mark.line + 1 if mark else 0
        raise ValueError(f"{spec_name}:{line}: invalid YAML: {getattr(e, 'problem', e)}") from None
    if root is None:
        raise ValueError(f"{spec_name}: empty spec")

    doc = reader.build(root)
    if not isinstance(doc, Node):
        raise reader.fail(1, "a spec is a mapping with meta: and sections:")
    unknown = [k for k in doc if k not in ("meta", "sections")]
    if unknown:
        raise reader.fail(doc.key_lines[unknown[0]], f"unknown top-level key {unknown[0]!r}")

    meta = _plain(doc.get("meta") or {})
    sections = doc.get("sections")
    if not isinstance(sections, Node):
        raise reader.fail(doc.line, "sections: must be a mapping of section ids")

    walker = _Walker(reader)
    for section_id, node in sections.items():
        if not isinstance(node, Node):
            raise reader.fail(
                sections.key_lines[section_id], f"{section_id}: a section is a mapping"
            )
        walker.container([section_id], node, {}, section_id)

    meta["_section_display_names"] = walker.section_names
    return meta, {"meta": meta, **walker.out}
