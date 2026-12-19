#!/usr/bin/env python3
"""Render docs/documentai-api/spec/openapi.json as a static SVG tree.

Tree shape: API -> group -> tag -> endpoint, using each operation's first tag
("Group:Tag", or just "Group"). Pure standard library; no network.

Usage (from docs/documentai-api):
    python3 spec/generate_api_tree.py > media/diagrams/api-tree.svg
"""

import json
import sys
from collections.abc import Generator
from html import escape
from pathlib import Path
from typing import Any

SPEC = Path(__file__).resolve().parent / "openapi.json"
METHODS = ("get", "post", "put", "patch", "delete")
METHOD_COLORS = {
    "GET": "#2f7d4f",
    "POST": "#2f6fb0",
    "PUT": "#b07a1f",
    "PATCH": "#b07a1f",
    "DELETE": "#b03a3a",
}
ROOT_LABEL = "Document AI API"

ROW = 24  # vertical space per leaf
CHAR_W = 7.4  # estimated glyph width at FONT px
FONT = 13
RADIUS = 8
GAP = 16  # node edge to label
COL_GAP = 60  # label end to next column's node
PAD = 24


class Node:
    def __init__(self, label: str, method: str | None = None) -> None:
        self.label = label
        self.method = method
        self.children: list[Node] = []
        self.depth = 0
        self.y = 0.0

    @property
    def leaf(self) -> bool:
        return not self.children

    def leaves(self) -> int:
        return 1 if self.leaf else sum(c.leaves() for c in self.children)

    @property
    def text(self) -> str:
        if self.method:
            return f"{self.method} {self.label}"
        if self.depth == 0 or self.leaf:
            return self.label
        return f"{self.label} ({self.leaves()})"


def build_tree(spec: dict[str, Any]) -> Node:
    groups: dict[str, dict[str, list[Node]]] = {}
    for path, ops in spec["paths"].items():
        for method in METHODS:
            if method not in ops:
                continue
            tags = ops[method].get("tags") or ["Untagged"]
            group, _, sub = tags[0].partition(":")
            endpoint = Node(path, method.upper())
            groups.setdefault(group, {}).setdefault(sub, []).append(endpoint)

    root = Node(ROOT_LABEL)
    for group, subs in sorted(groups.items()):
        gnode = Node(group)
        if list(subs) == [""]:
            gnode.children = subs[""]
        else:
            for sub, endpoints in sorted(subs.items()):
                snode = Node(sub or group)
                snode.children = endpoints
                gnode.children.append(snode)
        root.children.append(gnode)
    return root


def walk(node: Node, depth: int = 0) -> Generator[Node, None, None]:
    node.depth = depth
    yield node
    for child in node.children:
        yield from walk(child, depth + 1)


def layout(root: Node) -> tuple[list[Node], dict[int, float], dict[int, float], float]:
    nodes = list(walk(root))
    next_row = [0]

    def place(node: Node) -> None:
        if node.leaf:
            node.y = next_row[0] * ROW
            next_row[0] += 1
        else:
            for child in node.children:
                place(child)
            node.y = (node.children[0].y + node.children[-1].y) / 2

    place(root)

    widths: dict[int, float] = {}
    for n in nodes:
        widths[n.depth] = max(widths.get(n.depth, 0), len(n.text) * CHAR_W)
    xs: dict[int, float] = {}
    x = 0.0
    for depth in sorted(widths):
        xs[depth] = x
        x += RADIUS * 2 + GAP + widths[depth] + COL_GAP
    return nodes, xs, widths, next_row[0] * ROW


def render(root: Node) -> str:
    nodes, xs, widths, height = layout(root)
    # The root label sits to the left of its node, so shift everything right.
    left = len(root.text) * CHAR_W + GAP + PAD
    width = left + xs[max(xs)] + RADIUS * 2 + GAP + widths[max(xs)] + PAD
    total_h = height + PAD * 2

    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width:.0f} {total_h:.0f}" '
        f'width="{width:.0f}" height="{total_h:.0f}" font-family="-apple-system, '
        f'BlinkMacSystemFont, Segoe UI, Helvetica, Arial, sans-serif" font-size="{FONT}">',
        '<rect width="100%" height="100%" fill="#ffffff"/>',
        f'<g transform="translate({left:.1f},{PAD})">',
    ]

    def cx(n: Node) -> float:
        return xs[n.depth]

    for n in nodes:
        for c in n.children:
            x1, y1, x2, y2 = cx(n) + RADIUS, n.y, cx(c) - RADIUS, c.y
            mx = (x1 + x2) / 2
            out.append(
                f'<path d="M{x1:.1f},{y1:.1f} C{mx:.1f},{y1:.1f} {mx:.1f},{y2:.1f} {x2:.1f},{y2:.1f}" '
                f'fill="none" stroke="#c8c8c8" stroke-width="1.2"/>'
            )

    for n in nodes:
        x, y = cx(n), n.y
        out.append(
            f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{RADIUS}" fill="#ffffff" stroke="#e8a45a" stroke-width="2.2"/>'
        )
        if n.depth == 0:
            tx, anchor = x - RADIUS - GAP + RADIUS, "end"
        else:
            tx, anchor = x + RADIUS + GAP - RADIUS, "start"
        if n.method:
            body = (
                f'<tspan font-weight="600" font-size="{FONT - 1}" fill="{METHOD_COLORS[n.method]}">'
                f"{n.method}</tspan> {escape(n.label)}"
            )
        else:
            body = escape(n.label)
            if n.depth > 0 and not n.leaf:
                body += f' <tspan fill="#888" font-size="{FONT - 1}">({n.leaves()})</tspan>'
        out.append(
            f'<text x="{tx:.1f}" y="{y:.1f}" text-anchor="{anchor}" dominant-baseline="central" '
            f'fill="#222" stroke="#ffffff" stroke-width="4" paint-order="stroke" '
            f'stroke-linejoin="round" xml:space="preserve">{body}</text>'
        )

    out.append("</g></svg>")
    return "\n".join(out)


if __name__ == "__main__":
    spec = json.loads(SPEC.read_text())
    sys.stdout.write(render(build_tree(spec)) + "\n")
