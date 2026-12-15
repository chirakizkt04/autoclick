"""Win32 input, DPI awareness, multi-monitor coordinate mapping, and window utilities.

Zero external dependencies: relies exclusively on Python 3.13 standard library
(`ctypes`, `ctypes.wintypes`, `dataclasses`, `threading`, `time`, `typing`).
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import threading
import time
from typing import Protocol


# ---------------------------------------------------------------------------
# Win32 Constants
# ---------------------------------------------------------------------------

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1
INPUT_HARDWARE = 2

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000

SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_FRAMECHANGED = 0x0020

MAPVK_VK_TO_VSC = 0

VK_BACK = 0x08
VK_TAB = 0x09
VK_RETURN = 0x0D
VK_PAUSE = 0x13
VK_CAPITAL = 0x14
VK_ESCAPE = 0x1B
VK_SPACE = 0x20
VK_PRIOR = 0x21
VK_NEXT = 0x22
VK_END = 0x23
VK_HOME = 0x24
VK_LEFT = 0x25
VK_UP = 0x26
VK_RIGHT = 0x27
VK_DOWN = 0x28
VK_SNAPSHOT = 0x2C
VK_INSERT = 0x2D
VK_DELETE = 0x2E

VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12

VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_APPS = 0x5D

VK_DIVIDE = 0x6F
VK_NUMLOCK = 0x90
VK_SCROLL = 0x91

VK_LSHIFT = 0xA0
VK_RSHIFT = 0xA1
VK_LCONTROL = 0xA2
VK_RCONTROL = 0xA3
VK_LMENU = 0xA4
VK_RMENU = 0xA5

VK_OEM_1 = 0xBA       # ;:
VK_OEM_PLUS = 0xBB    # =+
VK_OEM_COMMA = 0xBC   # ,<
VK_OEM_MINUS = 0xBD   # -_
VK_OEM_PERIOD = 0xBE  # .>
VK_OEM_2 = 0xBF       # /?
VK_OEM_3 = 0xC0       # `~
VK_OEM_4 = 0xDB       # [{
VK_OEM_5 = 0xDC       # \|
VK_OEM_6 = 0xDD       # ]}
VK_OEM_7 = 0xDE       # '"

EXTENDED_VKS: frozenset[int] = frozenset({
    VK_INSERT,
    VK_DELETE,
    VK_HOME,
    VK_END,
    VK_PRIOR,
    VK_NEXT,
    VK_LEFT,
    VK_UP,
    VK_RIGHT,
    VK_DOWN,
    VK_LWIN,
    VK_RWIN,
    VK_APPS,
    VK_RCONTROL,
    VK_RMENU,
    VK_DIVIDE,
    VK_SNAPSHOT,
    VK_NUMLOCK,
})


# ---------------------------------------------------------------------------
# 64-bit safe ctypes structures for SendInput
# ---------------------------------------------------------------------------

ULONG_PTR = ctypes.c_size_t
LONG_PTR = ctypes.c_ssize_t


class MOUSEINPUT(ctypes.Structure):
    """Win32 MOUSEINPUT structure."""

    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    """Win32 KEYBDINPUT structure."""

    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    """Win32 HARDWAREINPUT structure."""

    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    """Win32 INPUT structure (40 bytes on 64-bit Windows)."""

    _anonymous_ = ("_input",)
    _fields_ = [
        ("type", wintypes.DWORD),
        ("_input", _INPUT_UNION),
    ]


# ---------------------------------------------------------------------------
# Lazy / safe DLL handles
# ---------------------------------------------------------------------------

_user32 = None
_shcore = None


def _get_user32() -> ctypes.WinDLL:
    global _user32
    if _user32 is None:
        dll = ctypes.WinDLL("user32", use_last_error=True)
        dll.GetSystemMetrics.argtypes = [ctypes.c_int]
        dll.GetSystemMetrics.restype = ctypes.c_int

        dll.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
        dll.GetCursorPos.restype = wintypes.BOOL

        dll.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
        dll.SendInput.restype = wintypes.UINT

        dll.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
        dll.MapVirtualKeyW.restype = wintypes.UINT

        dll.SetWindowPos.argtypes = [
            wintypes.HWND,
            wintypes.HWND,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            ctypes.c_int,
            wintypes.UINT,
        ]
        dll.SetWindowPos.restype = wintypes.BOOL

        _user32 = dll
    return _user32


def _get_shcore() -> ctypes.WinDLL:
    global _shcore
    if _shcore is None:
        _shcore = ctypes.WinDLL("shcore", use_last_error=True)
    return _shcore


# ---------------------------------------------------------------------------
# DPI Awareness & Virtual Screen Geometry
# ---------------------------------------------------------------------------


def enable_dpi_awareness() -> None:
    """Enable Per-Monitor v2 DPI awareness with graceful fallbacks."""
    try:
        user32 = _get_user32()
        set_ctx = user32.SetProcessDpiAwarenessContext
        set_ctx.argtypes = [ctypes.c_void_p]
        set_ctx.restype = wintypes.BOOL
        if set_ctx(ctypes.c_void_p(-4)):
            return
    except (AttributeError, OSError):
        pass

    try:
        shcore = _get_shcore()
        set_awareness = shcore.SetProcessDpiAwareness
        set_awareness.argtypes = [ctypes.c_int]
        set_awareness.restype = ctypes.c_long
        hr = set_awareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
        if hr == 0 or hr == -2147024891:  # S_OK or E_ACCESSDENIED (already set)
            return
    except (AttributeError, OSError):
        pass

    try:
        user32 = _get_user32()
        set_aware = user32.SetProcessDPIAware
        set_aware.argtypes = []
        set_aware.restype = wintypes.BOOL
        set_aware()
    except (AttributeError, OSError):
        pass


@dataclass(frozen=True, slots=True)
class VirtualScreenRect:
    """Bounding rectangle of the Windows virtual desktop across all monitors."""

    left: int
    top: int
    width: int
    height: int


def get_virtual_screen_rect() -> VirtualScreenRect:
    """Return the virtual desktop rectangle across all connected monitors."""
    user32 = _get_user32()
    left = int(user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    top = int(user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    width = int(user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    height = int(user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))
    return VirtualScreenRect(left=left, top=top, width=width, height=height)


def normalize_absolute_coords(
    x: int,
    y: int,
    rect: VirtualScreenRect | None = None,
) -> tuple[int, int]:
    """Map physical screen coordinates (x, y) to [0, 65535] over virtual screen."""
    if rect is None:
        rect = get_virtual_screen_rect()

    if rect.width <= 1:
        nx = 0
    else:
        nx = round((x - rect.left) * 65535 / (rect.width - 1))
        nx = max(0, min(65535, nx))

    if rect.height <= 1:
        ny = 0
    else:
        ny = round((y - rect.top) * 65535 / (rect.height - 1))
        ny = max(0, min(65535, ny))

    return int(nx), int(ny)


def get_cursor_pos() -> tuple[int, int]:
    """Return the current physical cursor position (x, y)."""
    user32 = _get_user32()
    pt = wintypes.POINT()
    if not user32.GetCursorPos(ctypes.byref(pt)):
        err = ctypes.get_last_error()
        raise OSError(err, f"GetCursorPos failed with Win32 error {err}")
    return int(pt.x), int(pt.y)


# ---------------------------------------------------------------------------
# SendInput Helpers — Mouse
# ---------------------------------------------------------------------------


def _send_inputs(inputs: list[INPUT]) -> int:
    if not inputs:
        return 0
    user32 = _get_user32()
    arr = (INPUT * len(inputs))(*inputs)
    sent = int(user32.SendInput(len(inputs), arr, ctypes.sizeof(INPUT)))
    if sent == 0:
        err = ctypes.get_last_error()
        if err:
            raise OSError(err, f"SendInput failed with Win32 error {err}")
    return sent


def _make_mouse_input(dx: int, dy: int, flags: int) -> INPUT:
    return INPUT(
        type=INPUT_MOUSE,
        mi=MOUSEINPUT(dx=dx, dy=dy, mouseData=0, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def move_mouse(x: int, y: int) -> None:
    """Move the mouse cursor to physical virtual-screen coordinates (x, y)."""
    nx, ny = normalize_absolute_coords(x, y)
    flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    _send_inputs([_make_mouse_input(nx, ny, flags)])


_MOUSE_BUTTON_FLAGS: dict[str, tuple[int, int]] = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


def _interruptible_sleep(seconds: float, stop_event: threading.Event | None) -> bool:
    """Sleep for `seconds`, returning True if interrupted by `stop_event`."""
    if seconds <= 0:
        return bool(stop_event is not None and stop_event.is_set())
    if stop_event is not None:
        return stop_event.wait(seconds)
    time.sleep(seconds)
    return False


def click_mouse(
    x: int,
    y: int,
    button: str = "left",
    double: bool = False,
    hold_ms: int = 0,
    stop_event: threading.Event | None = None,
) -> None:
    """Move to (x, y) and click/double-click/hold the specified mouse button."""
    btn_key = button.strip().lower()
    if btn_key not in _MOUSE_BUTTON_FLAGS:
        raise ValueError(f"Unsupported mouse button: {button!r}")

    down_flag, up_flag = _MOUSE_BUTTON_FLAGS[btn_key]
    nx, ny = normalize_absolute_coords(x, y)
    move_flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK

    if hold_ms > 0:
        _send_inputs([
            _make_mouse_input(nx, ny, move_flags),
            _make_mouse_input(0, 0, down_flag),
        ])
        try:
            interrupted = _interruptible_sleep(hold_ms / 1000.0, stop_event)
        finally:
            _send_inputs([_make_mouse_input(0, 0, up_flag)])

        if double and not interrupted:
            if not _interruptible_sleep(0.02, stop_event):
                _send_inputs([_make_mouse_input(0, 0, down_flag)])
                try:
                    _interruptible_sleep(hold_ms / 1000.0, stop_event)
                finally:
                    _send_inputs([_make_mouse_input(0, 0, up_flag)])
        return

    if double:
        _send_inputs([
            _make_mouse_input(nx, ny, move_flags),
            _make_mouse_input(0, 0, down_flag),
            _make_mouse_input(0, 0, up_flag),
            _make_mouse_input(0, 0, down_flag),
            _make_mouse_input(0, 0, up_flag),
        ])
    else:
        _send_inputs([
            _make_mouse_input(nx, ny, move_flags),
            _make_mouse_input(0, 0, down_flag),
            _make_mouse_input(0, 0, up_flag),
        ])


# ---------------------------------------------------------------------------
# Key Mapping & Keyboard Input
# ---------------------------------------------------------------------------

KEY_VK_MAP: dict[str, int] = {
    # Modifiers
    "ctrl": VK_CONTROL,
    "control": VK_CONTROL,
    "lctrl": VK_LCONTROL,
    "rctrl": VK_RCONTROL,
    "alt": VK_MENU,
    "lalt": VK_LMENU,
    "ralt": VK_RMENU,
    "shift": VK_SHIFT,
    "lshift": VK_LSHIFT,
    "rshift": VK_RSHIFT,
    "win": VK_LWIN,
    "super": VK_LWIN,
    "lwin": VK_LWIN,
    "rwin": VK_RWIN,
    "apps": VK_APPS,
    # Common control/navigation keys
    "space": VK_SPACE,
    "enter": VK_RETURN,
    "return": VK_RETURN,
    "esc": VK_ESCAPE,
    "escape": VK_ESCAPE,
    "tab": VK_TAB,
    "backspace": VK_BACK,
    "back": VK_BACK,
    "delete": VK_DELETE,
    "del": VK_DELETE,
    "insert": VK_INSERT,
    "ins": VK_INSERT,
    "home": VK_HOME,
    "end": VK_END,
    "pageup": VK_PRIOR,
    "pgup": VK_PRIOR,
    "pagedown": VK_NEXT,
    "pgdn": VK_NEXT,
    "up": VK_UP,
    "down": VK_DOWN,
    "left": VK_LEFT,
    "right": VK_RIGHT,
    "capslock": VK_CAPITAL,
    "numlock": VK_NUMLOCK,
    "scrolllock": VK_SCROLL,
    "printscreen": VK_SNAPSHOT,
    "pause": VK_PAUSE,
    # Punctuation
    "-": VK_OEM_MINUS,
    "minus": VK_OEM_MINUS,
    "=": VK_OEM_PLUS,
    "equal": VK_OEM_PLUS,
    "equals": VK_OEM_PLUS,
    "[": VK_OEM_4,
    "]": VK_OEM_6,
    ";": VK_OEM_1,
    "'": VK_OEM_7,
    ",": VK_OEM_COMMA,
    ".": VK_OEM_PERIOD,
    "/": VK_OEM_2,
    "\\": VK_OEM_5,
    "`": VK_OEM_3,
}

# Add F1..F24
for _fn in range(1, 25):
    KEY_VK_MAP[f"f{_fn}"] = 0x70 + (_fn - 1)

# Add A..Z
for _ch_code in range(ord("a"), ord("z") + 1):
    KEY_VK_MAP[chr(_ch_code)] = ord(chr(_ch_code).upper())

# Add 0..9
for _digit in range(10):
    KEY_VK_MAP[str(_digit)] = 0x30 + _digit


def parse_key_combo(combo: str) -> list[int]:
    """Parse a key combo string like 'ctrl+shift+a' or 'space' into VK codes."""
    if not isinstance(combo, str):
        raise ValueError(f"Key combo must be a string, got {type(combo).__name__}")
    stripped = combo.strip()
    if not stripped:
        raise ValueError("Key combo cannot be empty")

    tokens = [part.strip() for part in stripped.split("+")]
    if any(not tok for tok in tokens):
        raise ValueError(f"Invalid key combo syntax: {combo!r}")

    vks: list[int] = []
    for tok in tokens:
        norm = tok.lower()
        vk = KEY_VK_MAP.get(norm)
        if vk is None:
            raise ValueError(f"Unknown key token {tok!r} in combo {combo!r}")
        vks.append(vk)
    return vks


def _make_vk_input(vk: int, key_up: bool = False) -> INPUT:
    user32 = _get_user32()
    scan = int(user32.MapVirtualKeyW(vk, MAPVK_VK_TO_VSC))
    flags = KEYEVENTF_KEYUP if key_up else 0
    if vk in EXTENDED_VKS:
        flags |= KEYEVENTF_EXTENDEDKEY
    return INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=vk, wScan=scan, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def _make_unicode_input(code_unit: int, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if key_up else 0)
    return INPUT(
        type=INPUT_KEYBOARD,
        ki=KEYBDINPUT(wVk=0, wScan=code_unit, dwFlags=flags, time=0, dwExtraInfo=0),
    )


def press_key_combo(combo: str) -> None:
    """Press keys in combo down in order, then release them in reverse order."""
    vks = parse_key_combo(combo)
    events: list[INPUT] = [_make_vk_input(vk, key_up=False) for vk in vks]
    events.extend(_make_vk_input(vk, key_up=True) for vk in reversed(vks))
    _send_inputs(events)


def type_text(
    text: str,
    char_delay_ms: int = 5,
    stop_event: threading.Event | None = None,
) -> None:
    """Type Unicode text using SendInput KEYEVENTF_UNICODE, handling newlines and surrogates."""
    if not text:
        return

    normalized = text.replace("\r\n", "\n")
    delay_s = max(0, char_delay_ms) / 1000.0

    for idx, ch in enumerate(normalized):
        if stop_event is not None and stop_event.is_set():
            return

        if ch in ("\n", "\r"):
            _send_inputs([
                _make_vk_input(VK_RETURN, key_up=False),
                _make_vk_input(VK_RETURN, key_up=True),
            ])
        else:
            codepoint = ord(ch)
            if codepoint <= 0xFFFF:
                _send_inputs([
                    _make_unicode_input(codepoint, key_up=False),
                    _make_unicode_input(codepoint, key_up=True),
                ])
            else:
                utf16 = ch.encode("utf-16-le")
                units = [
                    int.from_bytes(utf16[i : i + 2], "little")
                    for i in range(0, len(utf16), 2)
                ]
                events = [_make_unicode_input(u, key_up=False) for u in units]
                events.extend(_make_unicode_input(u, key_up=True) for u in units)
                _send_inputs(events)

        if idx + 1 < len(normalized) and delay_s > 0:
            if _interruptible_sleep(delay_s, stop_event):
                return


# ---------------------------------------------------------------------------
# Window Click-Through Utility
# ---------------------------------------------------------------------------


def set_window_click_through(hwnd: int, click_through: bool = True) -> None:
    """Toggle WS_EX_LAYERED | WS_EX_TRANSPARENT on a Win32 window handle."""
    user32 = _get_user32()
    try:
        get_long = user32.GetWindowLongPtrW
        set_long = user32.SetWindowLongPtrW
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_long.restype = LONG_PTR
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, LONG_PTR]
        set_long.restype = LONG_PTR
    except AttributeError:
        get_long = user32.GetWindowLongW
        set_long = user32.SetWindowLongW
        get_long.argtypes = [wintypes.HWND, ctypes.c_int]
        get_long.restype = wintypes.LONG
        set_long.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
        set_long.restype = wintypes.LONG

    style = int(get_long(wintypes.HWND(hwnd), GWL_EXSTYLE))
    if click_through:
        new_style = style | WS_EX_LAYERED | WS_EX_TRANSPARENT
    else:
        new_style = style & ~(WS_EX_LAYERED | WS_EX_TRANSPARENT)

    set_long(wintypes.HWND(hwnd), GWL_EXSTYLE, new_style)
    user32.SetWindowPos(
        wintypes.HWND(hwnd),
        None,
        0,
        0,
        0,
        0,
        SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_FRAMECHANGED,
    )


# ---------------------------------------------------------------------------
# Backend Protocol & Implementation
# ---------------------------------------------------------------------------


class InputBackend(Protocol):
    """Protocol for input backends used by ExecutionEngine and tests."""

    def click_mouse(
        self,
        x: int,
        y: int,
        button: str = "left",
        double: bool = False,
        hold_ms: int = 0,
        stop_event: threading.Event | None = None,
    ) -> None: ...

    def press_key_combo(self, combo: str) -> None: ...

    def type_text(
        self,
        text: str,
        char_delay_ms: int = 5,
        stop_event: threading.Event | None = None,
    ) -> None: ...

    def get_cursor_pos(self) -> tuple[int, int]: ...


class Win32InputBackend:
    """Default Win32 SendInput-backed implementation of InputBackend."""

    def click_mouse(
        self,
        x: int,
        y: int,
        button: str = "left",
        double: bool = False,
        hold_ms: int = 0,
        stop_event: threading.Event | None = None,
    ) -> None:
        click_mouse(
            x=x,
            y=y,
            button=button,
            double=double,
            hold_ms=hold_ms,
            stop_event=stop_event,
        )

    def press_key_combo(self, combo: str) -> None:
        press_key_combo(combo)

    def type_text(
        self,
        text: str,
        char_delay_ms: int = 5,
        stop_event: threading.Event | None = None,
    ) -> None:
        type_text(text=text, char_delay_ms=char_delay_ms, stop_event=stop_event)

    def get_cursor_pos(self) -> tuple[int, int]:
        return get_cursor_pos()
