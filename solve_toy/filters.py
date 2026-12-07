"""Filter factory: choose the algorithm and backend at runtime."""

from __future__ import annotations

import os

from .madgwick import MadgwickMotionFilter
from .motion_filter import OrientationFilter, PythonMotionFilter
from .rust_filter import RustMotionFilter, rust_available

ALGORITHMS = ("complementary", "madgwick")


def create_filter(prefer_rust: bool | None = None, algorithm: str | None = None) -> OrientationFilter:
    """Build an orientation filter.

    algorithm: "complementary" (default) or "madgwick"; also settable with the
    SOLVE_TOY_FILTER environment variable. The Rust backend only implements the
    complementary filter; SOLVE_TOY_NO_RUST=1 forces the Python implementation.
    """
    algorithm = (algorithm or os.environ.get("SOLVE_TOY_FILTER", "complementary")).lower()
    if algorithm not in ALGORITHMS:
        raise ValueError(f"unknown filter {algorithm!r}; choose from {ALGORITHMS}")
    if algorithm == "madgwick":
        return MadgwickMotionFilter()
    if prefer_rust is None:
        prefer_rust = os.environ.get("SOLVE_TOY_NO_RUST") != "1"
    if prefer_rust and rust_available():
        return RustMotionFilter()
    return PythonMotionFilter()
