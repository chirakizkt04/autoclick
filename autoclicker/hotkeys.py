"""Global Win32 hotkey registration, dispatch thread, and Tk key formatting.

RegisterHotKey delivers WM_HOTKEY messages exclusively to the thread that
called RegisterHotKey and pumps a Win32 message loop. HotkeyManager therefore
owns a dedicated daemon thread running PeekMessageW + GetMessageW and executes
all RegisterHotKey / UnregisterHotKey calls on that thread.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import queue
import threading
from typing import TYPE_CHECKING, Any, Callable

from autoclicker.win32_input import KEY_VK_MAP

if TYPE_CHECKING:
    from autoclicker.models import HotkeyConfig


# ---------------------------------------------------------------------------
# Win32 Hotkey & Message Constants
# ---------------------------------------------------------------------------

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

WM_QUIT = 0x0012
WM_HOTKEY = 0x0312
WM_APP = 0x8000
WM_HK_CMD = WM_APP + 1

PM_NOREMOVE = 0x0000

ERROR_HOTKEY_ALREADY_REGISTERED = 1409

_MODIFIER_TOKEN_MAP: dict[str, int] = {
    "alt": MOD_ALT,
    "ctrl": MOD_CONTROL,
    "control": MOD_CONTROL,
    "shift": MOD_SHIFT,
    "win": MOD_WIN,
    "super": MOD_WIN,
    "meta": MOD_WIN,
}

_MODIFIER_ONLY_KEYS: frozenset[str] = frozenset({
    "ctrl",
    "control",
    "lctrl",
    "rctrl",
    "alt",
    "lalt",
    "ralt",
    "shift",
    "lshift",
    "rshift",
    "win",
    "super",
    "lwin",
    "rwin",
    "meta",
})


# ---------------------------------------------------------------------------
# Lazy Win32 DLL Handles
# ---------------------------------------------------------------------------

_user32 = None
_kernel32 = None


def _get_user32() -> ctypes.WinDLL:
    global _user32
    if _user32 is None:
        dll = ctypes.WinDLL("user32", use_last_error=True)
        dll.PeekMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
            wintypes.UINT,
        ]
        dll.PeekMessageW.restype = wintypes.BOOL

        dll.GetMessageW.argtypes = [
            ctypes.POINTER(wintypes.MSG),
            wintypes.HWND,
            wintypes.UINT,
            wintypes.UINT,
        ]
        dll.GetMessageW.restype = ctypes.c_int

        dll.PostThreadMessageW.argtypes = [
            wintypes.DWORD,
            wintypes.UINT,
            wintypes.WPARAM,
            wintypes.LPARAM,
        ]
        dll.PostThreadMessageW.restype = wintypes.BOOL

        dll.RegisterHotKey.argtypes = [
            wintypes.HWND,
            ctypes.c_int,
            wintypes.UINT,
            wintypes.UINT,
        ]
        dll.RegisterHotKey.restype = wintypes.BOOL

        dll.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
        dll.UnregisterHotKey.restype = wintypes.BOOL

        _user32 = dll
    return _user32


def _get_kernel32() -> ctypes.WinDLL:
    global _kernel32
    if _kernel32 is None:
        dll = ctypes.WinDLL("kernel32", use_last_error=True)
        dll.GetCurrentThreadId.argtypes = []
        dll.GetCurrentThreadId.restype = wintypes.DWORD
        _kernel32 = dll
    return _kernel32


# ---------------------------------------------------------------------------
# Hotkey Spec Parsing & Tk Event Formatting
# ---------------------------------------------------------------------------


def parse_hotkey_spec(spec: str) -> tuple[int, int]:
    """Parse a hotkey string (e.g. 'Ctrl+Shift+F6') into (modifiers, vk).

    Always includes MOD_NOREPEAT (0x4000) in modifiers.
    Raises ValueError if the spec is empty, unknown, or missing a trigger key.
    """
    if not isinstance(spec, str):
        raise ValueError(f"Hotkey spec must be a string, got {type(spec).__name__}")
    stripped = spec.strip()
    if not stripped:
        raise ValueError("Hotkey spec cannot be empty")

    tokens = [part.strip() for part in stripped.split("+")]
    if any(not tok for tok in tokens):
        raise ValueError(f"Invalid hotkey spec syntax: {spec!r}")

    modifiers = MOD_NOREPEAT
    trigger_vk: int | None = None

    for tok in tokens:
        norm = tok.lower()
        mod_flag = _MODIFIER_TOKEN_MAP.get(norm)
        if mod_flag is not None:
            modifiers |= mod_flag
            continue

        if norm in _MODIFIER_ONLY_KEYS:
            raise ValueError(f"Modifier key {tok!r} cannot be used as trigger key in {spec!r}")

        vk = KEY_VK_MAP.get(norm)
        if vk is None:
            raise ValueError(f"Unknown hotkey token {tok!r} in {spec!r}")
        if trigger_vk is not None:
            raise ValueError(f"Multiple non-modifier keys in hotkey spec: {spec!r}")
        trigger_vk = vk

    if trigger_vk is None:
        raise ValueError(f"Hotkey spec must include a non-modifier key: {spec!r}")

    return modifiers, trigger_vk


_BARE_MODIFIER_KEYSYMS: frozenset[str] = frozenset({
    "Control_L",
    "Control_R",
    "Shift_L",
    "Shift_R",
    "Alt_L",
    "Alt_R",
    "Super_L",
    "Super_R",
    "Meta_L",
    "Meta_R",
    "Win_L",
    "Win_R",
    "Hyper_L",
    "Hyper_R",
    "ISO_Level3_Shift",
    "Mode_switch",
})

_TK_KEYSYM_CANONICAL: dict[str, str] = {
    "escape": "Esc",
    "esc": "Esc",
    "return": "Enter",
    "kp_enter": "Enter",
    "space": "Space",
    "tab": "Tab",
    "iso_left_tab": "Tab",
    "backspace": "Backspace",
    "delete": "Delete",
    "kp_delete": "Delete",
    "insert": "Insert",
    "kp_insert": "Insert",
    "home": "Home",
    "kp_home": "Home",
    "end": "End",
    "kp_end": "End",
    "prior": "PageUp",
    "kp_prior": "PageUp",
    "page_up": "PageUp",
    "next": "PageDown",
    "kp_next": "PageDown",
    "page_down": "PageDown",
    "up": "Up",
    "kp_up": "Up",
    "down": "Down",
    "kp_down": "Down",
    "left": "Left",
    "kp_left": "Left",
    "right": "Right",
    "kp_right": "Right",
    "caps_lock": "CapsLock",
    "num_lock": "NumLock",
    "scroll_lock": "ScrollLock",
    "print": "PrintScreen",
    "pause": "Pause",
    "break": "Pause",
    # Punctuation & shifted US equivalents
    "minus": "-",
    "underscore": "-",
    "kp_subtract": "-",
    "equal": "=",
    "plus": "=",
    "bracketleft": "[",
    "braceleft": "[",
    "bracketright": "]",
    "braceright": "]",
    "semicolon": ";",
    "colon": ";",
    "apostrophe": "'",
    "quoteright": "'",
    "quotedbl": "'",
    "comma": ",",
    "less": ",",
    "period": ".",
    "greater": ".",
    "kp_decimal": ".",
    "slash": "/",
    "question": "/",
    "kp_divide": "/",
    "backslash": "\\",
    "bar": "\\",
    "grave": "`",
    "quoteleft": "`",
    "asciitilde": "`",
    # Shifted digit keysyms
    "exclam": "1",
    "at": "2",
    "numbersign": "3",
    "dollar": "4",
    "percent": "5",
    "asciicircum": "6",
    "ampersand": "7",
    "asterisk": "8",
    "parenleft": "9",
    "parenright": "0",
}

for _kp in range(10):
    _TK_KEYSYM_CANONICAL[f"kp_{_kp}"] = str(_kp)


def _normalize_tk_keysym(keysym: str) -> str | None:
    if not keysym or keysym == "??" or keysym in _BARE_MODIFIER_KEYSYMS:
        return None

    low = keysym.lower()
    if low in _TK_KEYSYM_CANONICAL:
        return _TK_KEYSYM_CANONICAL[low]

    if len(keysym) == 1:
        if keysym.isalpha():
            return keysym.upper()
        if keysym.isdigit() or keysym in "-=[];',./\\`":
            return keysym

    if low.startswith("f") and low[1:].isdigit():
        num = int(low[1:])
        if 1 <= num <= 24:
            return f"F{num}"

    return None


def format_hotkey_from_tk_event(keysym: str, state: int) -> str | None:
    """Convert Tkinter <KeyPress> keysym and state bitmask to canonical hotkey string.

    Returns None when keysym is a bare modifier or cannot be mapped.
    """
    key_name = _normalize_tk_keysym(keysym)
    if key_name is None:
        return None

    parts: list[str] = []
    if state & 0x0004:
        parts.append("Ctrl")
    if state & (0x20000 | 0x0008 | 0x80000):
        parts.append("Alt")
    if state & 0x0001:
        parts.append("Shift")
    if state & (0x0040 | 0x40000):
        parts.append("Win")

    parts.append(key_name)
    candidate = "+".join(parts)

    try:
        parse_hotkey_spec(candidate)
    except ValueError:
        return None
    return candidate


# ---------------------------------------------------------------------------
# HotkeyManager
# ---------------------------------------------------------------------------


class _Command:
    __slots__ = ("fn", "done", "result")

    def __init__(self, fn: Callable[[], Any]) -> None:
        self.fn = fn
        self.done = threading.Event()
        self.result: Any = None


class HotkeyManager:
    """Thread-safe Win32 global hotkey manager backed by a dedicated message loop."""

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._thread: threading.Thread | None = None
        self._thread_id: int | None = None
        self._ready_event = threading.Event()
        self._running = False
        self._cmd_queue: queue.Queue[_Command] = queue.Queue()
        self._next_id = 1
        self._name_to_id: dict[str, int] = {}
        self._id_to_entry: dict[int, tuple[str, str, Callable[[], None]]] = {}

    def start(self) -> None:
        """Start the dedicated hotkey message-loop thread."""
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._ready_event.clear()
            self._running = True
            self._thread = threading.Thread(
                target=self._message_loop,
                name="HotkeyManagerThread",
                daemon=True,
            )
            self._thread.start()

        self._ready_event.wait(timeout=5.0)

    def stop(self) -> None:
        """Unregister all hotkeys, post WM_QUIT, and join the message-loop thread."""
        with self._lock:
            thread = self._thread
            thread_id = self._thread_id
            if not self._running and thread is None:
                return
            self._running = False

        if thread_id is not None:
            user32 = _get_user32()
            user32.PostThreadMessageW(thread_id, WM_QUIT, 0, 0)

        if thread is not None and thread is not threading.current_thread():
            thread.join(timeout=3.0)

        with self._lock:
            self._thread = None
            self._thread_id = None

    def register(
        self,
        name: str,
        hotkey_spec: str,
        callback: Callable[[], None],
    ) -> tuple[bool, str]:
        """Register or replace a named global hotkey."""
        try:
            modifiers, vk = parse_hotkey_spec(hotkey_spec)
        except ValueError as exc:
            return False, str(exc)

        def _do_register() -> tuple[bool, str]:
            user32 = _get_user32()
            old_id = self._name_to_id.pop(name, None)
            if old_id is not None:
                user32.UnregisterHotKey(None, old_id)
                self._id_to_entry.pop(old_id, None)

            hk_id = self._next_id
            self._next_id += 1

            ctypes.set_last_error(0)
            ok = bool(user32.RegisterHotKey(None, hk_id, modifiers, vk))
            if not ok:
                err = ctypes.get_last_error()
                if err == ERROR_HOTKEY_ALREADY_REGISTERED:
                    return (
                        False,
                        f"ปุ่มลัด '{hotkey_spec}' ถูกโปรแกรมอื่นใช้งานอยู่แล้ว (error {err})",
                    )
                return False, f"ลงทะเบียนปุ่มลัด '{hotkey_spec}' ไม่สำเร็จ (Win32 error {err})"

            self._name_to_id[name] = hk_id
            self._id_to_entry[hk_id] = (name, hotkey_spec, callback)
            return True, ""

        ok, result = self._run_on_loop(_do_register)
        if not ok:
            return False, "HotkeyManager ยังไม่เริ่มทำงาน"
        return result

    def unregister(self, name: str) -> None:
        """Unregister a named hotkey if currently registered."""

        def _do_unregister() -> None:
            hk_id = self._name_to_id.pop(name, None)
            if hk_id is not None:
                _get_user32().UnregisterHotKey(None, hk_id)
                self._id_to_entry.pop(hk_id, None)

        self._run_on_loop(_do_unregister)

    def unregister_all(self) -> None:
        """Unregister all currently registered hotkeys."""

        def _do_unregister_all() -> None:
            user32 = _get_user32()
            for hk_id in list(self._id_to_entry.keys()):
                user32.UnregisterHotKey(None, hk_id)
            self._name_to_id.clear()
            self._id_to_entry.clear()

        self._run_on_loop(_do_unregister_all)

    def apply_config(
        self,
        config: HotkeyConfig | Any,
        callbacks: dict[str, Callable[[], None]],
        include_emergency: bool = False,
    ) -> dict[str, str]:
        """Apply HotkeyConfig registrations and return {name: error} for failures."""
        self.unregister_all()

        names = ["start_stop", "pause_resume", "capture_point"]
        if include_emergency:
            names.append("emergency_stop")

        errors: dict[str, str] = {}
        for name in names:
            cb = callbacks.get(name)
            if cb is None:
                continue
            spec = str(getattr(config, name, "") or "").strip()
            if not spec:
                continue
            ok, err = self.register(name, spec, cb)
            if not ok:
                errors[name] = err
        return errors

    def set_emergency_active(
        self,
        active: bool,
        spec: str,
        callback: Callable[[], None],
    ) -> bool:
        """Activate or deactivate the global emergency-stop hotkey."""
        if active:
            ok, _ = self.register("emergency_stop", spec, callback)
            return ok
        self.unregister("emergency_stop")
        return True

    # ------------------------------------------------------------------
    # Internal message loop & command dispatch
    # ------------------------------------------------------------------

    def _run_on_loop(self, fn: Callable[[], Any]) -> tuple[bool, Any]:
        with self._lock:
            thread = self._thread
            thread_id = self._thread_id
            running = self._running

        if not running or thread is None or not thread.is_alive() or thread_id is None:
            return False, None

        if threading.current_thread() is thread:
            return True, fn()

        cmd = _Command(fn)
        self._cmd_queue.put(cmd)
        user32 = _get_user32()
        posted = bool(user32.PostThreadMessageW(thread_id, WM_HK_CMD, 0, 0))
        if not posted:
            return False, None

        if not cmd.done.wait(timeout=5.0):
            return False, None
        return True, cmd.result

    def _drain_commands(self) -> None:
        while True:
            try:
                cmd = self._cmd_queue.get_nowait()
            except queue.Empty:
                break
            try:
                cmd.result = cmd.fn()
            finally:
                cmd.done.set()

    def _message_loop(self) -> None:
        user32 = _get_user32()
        kernel32 = _get_kernel32()
        msg = wintypes.MSG()

        # Ensure the thread's Win32 message queue exists before signaling ready.
        user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, PM_NOREMOVE)
        self._thread_id = int(kernel32.GetCurrentThreadId())
        self._ready_event.set()

        try:
            while True:
                self._drain_commands()
                ret = int(user32.GetMessageW(ctypes.byref(msg), None, 0, 0))
                if ret <= 0:  # 0 = WM_QUIT, -1 = error
                    break

                if msg.message == WM_HOTKEY:
                    hk_id = int(msg.wParam)
                    entry = self._id_to_entry.get(hk_id)
                    if entry is not None:
                        _, _, callback = entry
                        try:
                            callback()
                        except Exception:
                            pass
                elif msg.message == WM_HK_CMD:
                    self._drain_commands()
        finally:
            for hk_id in list(self._id_to_entry.keys()):
                user32.UnregisterHotKey(None, hk_id)
            self._name_to_id.clear()
            self._id_to_entry.clear()
            self._drain_commands()
            with self._lock:
                self._running = False
                self._thread_id = None
