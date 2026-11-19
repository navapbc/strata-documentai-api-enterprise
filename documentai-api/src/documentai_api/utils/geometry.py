"""Geometric types shared across utils."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class BoundingBox:
    Left: float
    Top: float
    Width: float
    Height: float


@dataclass
class Rect:
    x1: int
    y1: int
    x2: int
    y2: int
