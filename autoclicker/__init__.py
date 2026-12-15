"""Multi-point Auto Clicker & Keyboard Automation core package."""

from autoclicker.cdp_client import CDPInputBackend
from autoclicker.engine import EngineProgress, EngineState, ExecutionEngine
from autoclicker.models import (
    ActionType,
    AppConfig,
    ClickStep,
    HotkeyConfig,
    LoopConfig,
    Profile,
)
from autoclicker.storage import ProfileManager

__version__ = "1.1.0"

__all__ = [
    "__version__",
    "ActionType",
    "AppConfig",
    "CDPInputBackend",
    "ClickStep",
    "EngineProgress",
    "EngineState",
    "ExecutionEngine",
    "HotkeyConfig",
    "LoopConfig",
    "Profile",
    "ProfileManager",
]
