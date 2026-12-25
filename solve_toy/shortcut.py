"""PC-side MODE_SHORTCUT gesture recognizer and dual-board Easter egg coordinator.

Implements the PC counterpart specified in andrew/andrew.ino:
- Tracks per-board MODE_SHORTCUT updown_count and sends EASTER=ON to both boards
  when LEFT and RIGHT reach 10 vertical cycles within 250 ms of each other.
- Recognizes crisp wrist-flick shortcuts in MODE_SHORTCUT with rebound hysteresis
  and firmware-specified per-action cooldowns (SAVE 300ms, UNDO/REDO 700ms, CAPTURE 1000ms).
- Optional OS keystroke dispatch on Windows (off by default for safety).
"""

from __future__ import annotations

import math
import os
import sys
from collections import deque
from dataclasses import dataclass
from typing import Any, Callable

EASTER_THRESHOLD = 10
EASTER_DURATION_MS = 6000
PAIR_WINDOW_MS = 250

SAVE_COOLDOWN_MS = 300
UNDO_COOLDOWN_MS = 700
CAPTURE_COOLDOWN_MS = 1000

FLICK_THRESHOLD_RAD_S = 3.2
REARM_QUIET_RAD_S = 0.9
REARM_QUIET_FRAMES = 4

# Windows virtual-key codes for optional keystroke dispatch
_VK = {
    "CTRL": 0x11,
    "SHIFT": 0x10,
    "S": 0x53,
    "Y": 0x59,
    "Z": 0x5A,
}


def _send_windows_Chord(keys: tuple[str, ...]) -> bool:
    if sys.platform != "win32":  # pragma: no cover - OS specific
        return False
    try:
        import ctypes

        user32 = ctypes.windll.user32
        KEYEVENTF_KEYUP = 0x0002
        codes = [_VK[k] for k in keys]
        for code in codes:
            user32.keybd_event(code, 0, 0, 0)
        for code in reversed(codes):
            user32.keybd_event(code, 0, KEYEVENTF_KEYUP, 0)
        return True
    except Exception:  # pragma: no cover
        return False


@dataclass(frozen=True)
class ShortcutSpec:
    action: str
    hotkey: str
    label: str
    cooldown_ms: int
    keys: tuple[str, ...]


SHORTCUTS: dict[str, ShortcutSpec] = {
    "SAVE": ShortcutSpec("SAVE", "Ctrl+S", "저장", SAVE_COOLDOWN_MS, ("CTRL", "S")),
    "UNDO": ShortcutSpec("UNDO", "Ctrl+Z", "실행 취소", UNDO_COOLDOWN_MS, ("CTRL", "Z")),
    "REDO": ShortcutSpec("REDO", "Ctrl+Y", "다시 실행", UNDO_COOLDOWN_MS, ("CTRL", "Y")),
    "CAPTURE": ShortcutSpec("CAPTURE", "Ctrl+Shift+S", "캡처", CAPTURE_COOLDOWN_MS, ("CTRL", "SHIFT", "S")),
}


@dataclass
class _BoardShortcutState:
    crossed_ms: int | None = None
    last_ms: int | None = None
    mode_id: str = "raw"
    updown_count: int = 0
    zero_valid: bool = False
    easter: bool = False
    armed: bool = True
    quiet_frames: int = REARM_QUIET_FRAMES
    cooldown_until_ms: int = 0


class ShortcutEngine:
    """Coordinates MODE_SHORTCUT gestures and the dual-board Easter egg."""

    def __init__(
        self,
        os_keys_enabled: bool | None = None,
        key_dispatcher: Callable[[tuple[str, ...]], bool] = _send_windows_Chord,
    ) -> None:
        if os_keys_enabled is None:
            os_keys_enabled = os.environ.get("SOLVE_TOY_OS_KEYS") == "1"
        self.os_keys_enabled = bool(os_keys_enabled)
        self._dispatch_keys = key_dispatcher
        self._boards: dict[str, _BoardShortcutState] = {}
        self._easter_latched = False
        self._easter_until_ms = 0
        self.easter_trigger_count = 0
        self.recent_actions: deque[dict[str, Any]] = deque(maxlen=12)

    def set_os_keys(self, enabled: bool) -> dict[str, Any]:
        if not isinstance(enabled, bool):
            raise ValueError("os_keys_enabled는 불리언이어야 합니다.")
        self.os_keys_enabled = enabled
        return self.status()

    def disconnect(self, board: str) -> None:
        self._boards.pop(board, None)
        if board in ("LEFT", "RIGHT"):
            self._easter_latched = False

    def observe(
        self,
        board: str,
        extra: dict[str, Any],
        gyro_aligned: dict[str, float],
        now_ms: int,
        *,
        resumed: bool = False,
    ) -> tuple[list[dict[str, Any]], list[str]]:
        """Process one packet. Returns (ws_events_to_broadcast, serial_commands_to_send)."""
        events: list[dict[str, Any]] = []
        commands: list[str] = []

        st = self._boards.setdefault(board, _BoardShortcutState())
        # The first packet after a gap may still carry a count or flick from
        # the previous session. Require fresh motion before dispatching again.
        if resumed:
            st.crossed_ms = None
            st.armed = False
            st.quiet_frames = 0
        previous = EASTER_THRESHOLD if resumed else st.updown_count
        st.mode_id = str(extra.get("mode_id", "raw")).strip().lower()
        st.updown_count = int(extra.get("updown_count", 0))
        if st.mode_id != "shortcut" or st.updown_count < EASTER_THRESHOLD:
            st.crossed_ms = None
            if st.mode_id != "shortcut":
                st.updown_count = 0
        elif previous < EASTER_THRESHOLD:
            st.crossed_ms = now_ms
        st.last_ms = now_ms
        st.zero_valid = bool(extra.get("zero_valid", False))
        st.easter = bool(extra.get("easter", False))

        # 1. Dual-board Easter egg check (andrew.ino lines 31-36):
        left = self._boards.get("LEFT")
        right = self._boards.get("RIGHT")
        both_ready = (
            left is not None
            and right is not None
            and left.mode_id == "shortcut"
            and right.mode_id == "shortcut"
            and left.updown_count >= EASTER_THRESHOLD
            and right.updown_count >= EASTER_THRESHOLD
        )
        if not both_ready:
            self._easter_latched = False
        elif (
            not self._easter_latched and now_ms >= self._easter_until_ms
            and all(s.crossed_ms is not None and 0 <= now_ms - s.crossed_ms <= PAIR_WINDOW_MS
                    for s in (left, right))
        ):
            self._easter_latched = True
            self._easter_until_ms = now_ms + EASTER_DURATION_MS
            self.easter_trigger_count += 1
            commands.append("EASTER=ON")
            events.append(
                {
                    "type": "easter_egg",
                    "status": "triggered",
                    "boards": ["LEFT", "RIGHT"],
                    "counts": {"LEFT": left.updown_count, "RIGHT": right.updown_count},
                    "trigger_count": self.easter_trigger_count,
                }
            )

        # 2. MODE_SHORTCUT wrist-flick gesture detection with rebound hysteresis:
        if st.mode_id != "shortcut":
            st.armed = True
            st.quiet_frames = REARM_QUIET_FRAMES
            return events, commands

        gx, gy, gz = gyro_aligned["x"], gyro_aligned["y"], gyro_aligned["z"]
        speed = math.sqrt(gx * gx + gy * gy + gz * gz)
        if speed < REARM_QUIET_RAD_S:
            st.quiet_frames = min(REARM_QUIET_FRAMES, st.quiet_frames + 1)
            if st.quiet_frames >= REARM_QUIET_FRAMES:
                st.armed = True
            return events, commands

        st.quiet_frames = 0
        if not st.armed or now_ms < st.cooldown_until_ms:
            return events, commands

        action_key = self._classify_flick(gx, gy, gz)
        if action_key is None:
            return events, commands

        spec = SHORTCUTS[action_key]
        st.armed = False
        st.cooldown_until_ms = now_ms + spec.cooldown_ms
        injected = self._dispatch_keys(spec.keys) if self.os_keys_enabled else False
        record = {
            "type": "shortcut",
            "board": board,
            "action": spec.action,
            "hotkey": spec.hotkey,
            "label": spec.label,
            "injected": injected,
            "timestamp_ms": now_ms,
        }
        self.recent_actions.append(record)
        events.append(record)
        return events, commands

    @staticmethod
    def _classify_flick(gx: float, gy: float, gz: float) -> str | None:
        ay, az, ax = abs(gy), abs(gz), abs(gx)
        if az >= FLICK_THRESHOLD_RAD_S and az > max(ax, ay) * 1.35:
            return "UNDO" if gz > 0 else "REDO"
        if ay >= FLICK_THRESHOLD_RAD_S and ay > max(ax, az) * 1.35:
            return "SAVE" if gy > 0 else "CAPTURE"
        return None

    def status(self, now_ms: int | None = None) -> dict[str, Any]:
        return {
            "os_keys_enabled": self.os_keys_enabled,
            "easter_trigger_count": self.easter_trigger_count,
            "boards": {
                board: {
                    "mode_id": st.mode_id,
                    "updown_count": st.updown_count,
                    "zero_valid": st.zero_valid,
                    "easter": st.easter,
                }
                for board, st in self._boards.items()
                if now_ms is None or (st.last_ms is not None and 0 <= now_ms - st.last_ms < 2000)
            },
            "recent_actions": list(self.recent_actions),
        }
