"""Data models and serialization helpers for the multi-point auto clicker."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
import math
from typing import Any
import uuid


def _to_int(value: Any, default: int) -> int:
    """Safely convert a value to int, returning default on invalid input."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        if isinstance(value, float) and (math.isnan(value) or math.isinf(value)):
            return default
        return int(value)
    except (TypeError, ValueError):
        return default


def _to_float(value: Any, default: float) -> float:
    """Safely convert a value to float, returning default on invalid input."""
    if isinstance(value, bool) or value is None:
        return default
    try:
        parsed = float(value)
        if math.isnan(parsed) or math.isinf(parsed):
            return default
        return parsed
    except (TypeError, ValueError):
        return default


def _to_bool(value: Any, default: bool) -> bool:
    """Safely convert a value to bool, returning default when None."""
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"true", "1", "yes", "on"}:
            return True
        if lowered in {"false", "0", "no", "off"}:
            return False
        return default
    return bool(value)


class ActionType(str, Enum):
    """Supported automation step action types."""

    LEFT_CLICK = "left_click"
    RIGHT_CLICK = "right_click"
    MIDDLE_CLICK = "middle_click"
    DOUBLE_CLICK = "double_click"
    HOLD_LEFT = "hold_left"
    KEY_PRESS = "key_press"
    TYPE_TEXT = "type_text"
    WAIT = "wait"

    @classmethod
    def label_th(cls, action: "ActionType") -> str:
        """Return the Thai display label for the given ActionType."""
        if not isinstance(action, cls):
            action = cls(action)
        return _ACTION_LABELS_TH[action]

    @classmethod
    def from_label_th(cls, label: str) -> "ActionType":
        """Resolve an ActionType from its Thai display label."""
        normalized = label.strip()
        if normalized in _LABELS_TH_TO_ACTION:
            return _LABELS_TH_TO_ACTION[normalized]
        raise ValueError(f"Unknown Thai action label: {label!r}")

    @property
    def is_mouse(self) -> bool:
        """Return True when this action targets a mouse screen coordinate."""
        return self in _MOUSE_ACTIONS


_ACTION_LABELS_TH: dict[ActionType, str] = {
    ActionType.LEFT_CLICK: "คลิกซ้าย",
    ActionType.RIGHT_CLICK: "คลิกขวา",
    ActionType.MIDDLE_CLICK: "คลิกกลาง",
    ActionType.DOUBLE_CLICK: "ดับเบิลคลิก",
    ActionType.HOLD_LEFT: "กดซ้ายค้าง",
    ActionType.KEY_PRESS: "กดปุ่ม/คีย์ลัด",
    ActionType.TYPE_TEXT: "พิมพ์ข้อความ",
    ActionType.WAIT: "รอเวลา",
}

_LABELS_TH_TO_ACTION: dict[str, ActionType] = {
    label: action for action, label in _ACTION_LABELS_TH.items()
}

_MOUSE_ACTIONS: frozenset[ActionType] = frozenset(
    {
        ActionType.LEFT_CLICK,
        ActionType.RIGHT_CLICK,
        ActionType.MIDDLE_CLICK,
        ActionType.DOUBLE_CLICK,
        ActionType.HOLD_LEFT,
    }
)


@dataclass
class ClickStep:
    """Single automation step in a profile sequence."""

    id: str = field(default_factory=lambda: uuid.uuid4().hex[:8])
    name: str = ""
    action: ActionType = ActionType.LEFT_CLICK
    enabled: bool = True
    x: int = 0
    y: int = 0
    hold_ms: int = 200
    key_value: str = ""
    delay_ms: int = 500
    jitter_ms: int = 0
    pos_jitter_px: int = 0
    repeat_count: int = 1

    def to_dict(self) -> dict[str, Any]:
        """Serialize this step to a JSON-compatible dictionary."""
        return {
            "id": self.id,
            "name": self.name,
            "action": self.action.value,
            "enabled": self.enabled,
            "x": self.x,
            "y": self.y,
            "hold_ms": self.hold_ms,
            "key_value": self.key_value,
            "delay_ms": self.delay_ms,
            "jitter_ms": self.jitter_ms,
            "pos_jitter_px": self.pos_jitter_px,
            "repeat_count": self.repeat_count,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "ClickStep":
        """Deserialize a ClickStep from a dictionary, clamping invalid bounds."""
        raw = data if isinstance(data, dict) else {}

        raw_action = raw.get("action", ActionType.LEFT_CLICK.value)
        try:
            action = ActionType(raw_action)
        except (ValueError, TypeError):
            action = ActionType.LEFT_CLICK

        raw_id = raw.get("id")
        step_id = str(raw_id).strip() if raw_id is not None else ""
        if not step_id:
            step_id = uuid.uuid4().hex[:8]

        raw_name = raw.get("name", "")
        name = str(raw_name) if raw_name is not None else ""

        raw_key = raw.get("key_value", "")
        key_value = str(raw_key) if raw_key is not None else ""

        return cls(
            id=step_id,
            name=name,
            action=action,
            enabled=_to_bool(raw.get("enabled"), True),
            x=_to_int(raw.get("x"), 0),
            y=_to_int(raw.get("y"), 0),
            hold_ms=max(0, _to_int(raw.get("hold_ms"), 200)),
            key_value=key_value,
            delay_ms=max(0, _to_int(raw.get("delay_ms"), 500)),
            jitter_ms=max(0, _to_int(raw.get("jitter_ms"), 0)),
            pos_jitter_px=max(0, _to_int(raw.get("pos_jitter_px"), 0)),
            repeat_count=max(1, _to_int(raw.get("repeat_count"), 1)),
        )

    def clone(self) -> "ClickStep":
        """Create a copy of this step with a fresh unique identifier."""
        return ClickStep(
            id=uuid.uuid4().hex[:8],
            name=self.name,
            action=self.action,
            enabled=self.enabled,
            x=self.x,
            y=self.y,
            hold_ms=self.hold_ms,
            key_value=self.key_value,
            delay_ms=self.delay_ms,
            jitter_ms=self.jitter_ms,
            pos_jitter_px=self.pos_jitter_px,
            repeat_count=self.repeat_count,
        )

    def summary_th(self) -> str:
        """Return a concise Thai summary describing this step."""
        label = ActionType.label_th(self.action)
        if self.action == ActionType.HOLD_LEFT:
            detail = f"{label} ({self.x}, {self.y}) {self.hold_ms} ms"
        elif self.action.is_mouse:
            detail = f"{label} ({self.x}, {self.y})"
        elif self.action == ActionType.KEY_PRESS:
            key_display = self.key_value.strip() or "-"
            detail = f"{label}: {key_display}"
        elif self.action == ActionType.TYPE_TEXT:
            preview = self.key_value.replace("\n", " ")
            if len(preview) > 20:
                preview = f"{preview[:20]}..."
            detail = f'{label}: "{preview}"'
        else:
            detail = f"{label} {self.delay_ms} ms"

        if self.repeat_count > 1:
            detail = f"{detail} x{self.repeat_count}"
        if self.name.strip():
            return f"{self.name.strip()} ({detail})"
        return detail


@dataclass
class LoopConfig:
    """Loop execution settings for a profile."""

    loop_count: int = 1
    loop_delay_ms: int = 1000
    loop_jitter_ms: int = 0
    start_delay_s: float = 2.0

    def to_dict(self) -> dict[str, Any]:
        """Serialize loop configuration to a JSON-compatible dictionary."""
        return {
            "loop_count": self.loop_count,
            "loop_delay_ms": self.loop_delay_ms,
            "loop_jitter_ms": self.loop_jitter_ms,
            "start_delay_s": self.start_delay_s,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "LoopConfig":
        """Deserialize a LoopConfig from a dictionary, clamping negative values."""
        raw = data if isinstance(data, dict) else {}
        return cls(
            loop_count=max(0, _to_int(raw.get("loop_count"), 1)),
            loop_delay_ms=max(0, _to_int(raw.get("loop_delay_ms"), 1000)),
            loop_jitter_ms=max(0, _to_int(raw.get("loop_jitter_ms"), 0)),
            start_delay_s=max(0.0, _to_float(raw.get("start_delay_s"), 2.0)),
        )


@dataclass
class HotkeyConfig:
    """Global hotkey bindings for controlling execution and capture."""

    start_stop: str = "F6"
    pause_resume: str = "F7"
    capture_point: str = "F8"
    emergency_stop: str = "Esc"

    def to_dict(self) -> dict[str, Any]:
        """Serialize hotkey configuration to a JSON-compatible dictionary."""
        return {
            "start_stop": self.start_stop,
            "pause_resume": self.pause_resume,
            "capture_point": self.capture_point,
            "emergency_stop": self.emergency_stop,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "HotkeyConfig":
        """Deserialize a HotkeyConfig from a dictionary."""
        raw = data if isinstance(data, dict) else {}

        def _hotkey_str(key: str, default: str) -> str:
            val = raw.get(key)
            if val is None:
                return default
            text = str(val).strip()
            return text or default

        return cls(
            start_stop=_hotkey_str("start_stop", "F6"),
            pause_resume=_hotkey_str("pause_resume", "F7"),
            capture_point=_hotkey_str("capture_point", "F8"),
            emergency_stop=_hotkey_str("emergency_stop", "Esc"),
        )


@dataclass
class Profile:
    """Named automation profile containing steps and loop settings."""

    name: str = "Default"
    steps: list[ClickStep] = field(default_factory=list)
    loop_config: LoopConfig = field(default_factory=LoopConfig)
    updated_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        """Serialize this profile to a JSON-compatible dictionary."""
        return {
            "name": self.name,
            "steps": [step.to_dict() for step in self.steps],
            "loop_config": self.loop_config.to_dict(),
            "updated_at": self.updated_at,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Profile":
        """Deserialize a Profile from a dictionary."""
        raw = data if isinstance(data, dict) else {}

        raw_name = raw.get("name", "Default")
        name = str(raw_name).strip() if raw_name is not None else "Default"
        if not name:
            name = "Default"

        raw_steps = raw.get("steps", [])
        steps: list[ClickStep] = []
        if isinstance(raw_steps, list):
            for item in raw_steps:
                if isinstance(item, dict):
                    steps.append(ClickStep.from_dict(item))

        raw_loop = raw.get("loop_config", {})
        loop_config = LoopConfig.from_dict(raw_loop if isinstance(raw_loop, dict) else {})

        raw_updated = raw.get("updated_at", "")
        updated_at = str(raw_updated) if raw_updated is not None else ""

        return cls(
            name=name,
            steps=steps,
            loop_config=loop_config,
            updated_at=updated_at,
        )


@dataclass
class AppConfig:
    """Application-wide persistent UI and hotkey settings."""

    active_profile: str = "Default"
    always_on_top: bool = False
    delay_unit: str = "ms"
    window_geometry: str = "1160x720"
    hotkeys: HotkeyConfig = field(default_factory=HotkeyConfig)
    target_mode: str = "desktop"
    cdp_port: int = 9222

    def to_dict(self) -> dict[str, Any]:
        """Serialize application config to a JSON-compatible dictionary."""
        return {
            "active_profile": self.active_profile,
            "always_on_top": self.always_on_top,
            "delay_unit": self.delay_unit,
            "window_geometry": self.window_geometry,
            "hotkeys": self.hotkeys.to_dict(),
            "target_mode": self.target_mode,
            "cdp_port": self.cdp_port,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "AppConfig":
        """Deserialize an AppConfig from a dictionary."""
        raw = data if isinstance(data, dict) else {}

        raw_active = raw.get("active_profile", "Default")
        active_profile = str(raw_active).strip() if raw_active is not None else "Default"
        if not active_profile:
            active_profile = "Default"

        raw_unit = str(raw.get("delay_unit", "ms") or "ms").strip().lower()
        delay_unit = raw_unit if raw_unit in {"ms", "s"} else "ms"

        raw_geom = raw.get("window_geometry", "1160x720")
        window_geometry = str(raw_geom).strip() if raw_geom is not None else "1160x720"
        if not window_geometry:
            window_geometry = "1160x720"

        raw_hotkeys = raw.get("hotkeys", {})
        hotkeys = HotkeyConfig.from_dict(raw_hotkeys if isinstance(raw_hotkeys, dict) else {})

        raw_mode = str(raw.get("target_mode", "desktop") or "desktop").strip().lower()
        target_mode = raw_mode if raw_mode in {"desktop", "web_cdp"} else "desktop"

        raw_port = _to_int(raw.get("cdp_port"), 9222)
        cdp_port = max(1, min(65535, raw_port))

        return cls(
            active_profile=active_profile,
            always_on_top=_to_bool(raw.get("always_on_top"), False),
            delay_unit=delay_unit,
            window_geometry=window_geometry,
            hotkeys=hotkeys,
            target_mode=target_mode,
            cdp_port=cdp_port,
        )
