"""Tkinter UI components for the multi-point auto clicker."""

from __future__ import annotations

from autoclicker.ui.dialogs import (
    BulkEditDialog,
    HotkeySettingsDialog,
    PromptNameDialog,
)
from autoclicker.ui.overlay import PinPreviewOverlay, ScreenPickerOverlay
from autoclicker.ui.theme import COLORS, FONTS, apply_dark_theme, create_card

__all__ = [
    "COLORS",
    "FONTS",
    "apply_dark_theme",
    "create_card",
    "ScreenPickerOverlay",
    "PinPreviewOverlay",
    "BulkEditDialog",
    "HotkeySettingsDialog",
    "PromptNameDialog",
]
