"""Filter factory: Rust backend when installed, pure Python otherwise."""

from __future__ import annotations

import os

from .motion_filter import OrientationFilter, PythonMotionFilter
from .rust_filter import RustMotionFilter, rust_available


def create_filter(prefer_rust: bool | None = None) -> OrientationFilter:
    """Build an orientation filter.

    Set SOLVE_TOY_NO_RUST=1 to force the Python reference implementation.
    """
    if prefer_rust is None:
        prefer_rust = os.environ.get("SOLVE_TOY_NO_RUST") != "1"
    if prefer_rust and rust_available():
        return RustMotionFilter()
    return PythonMotionFilter()
