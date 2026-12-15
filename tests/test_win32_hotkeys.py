"""Unit tests for autoclicker.win32_input and autoclicker.hotkeys."""

from __future__ import annotations

import ctypes
import sys
import threading
import unittest
from unittest import mock

import autoclicker.hotkeys as hotkeys_mod
from autoclicker.hotkeys import (
    ERROR_HOTKEY_ALREADY_REGISTERED,
    MOD_ALT,
    MOD_CONTROL,
    MOD_NOREPEAT,
    MOD_SHIFT,
    MOD_WIN,
    WM_QUIT,
    HotkeyManager,
    format_hotkey_from_tk_event,
    parse_hotkey_spec,
)
from autoclicker.models import HotkeyConfig
from autoclicker.win32_input import (
    INPUT,
    VirtualScreenRect,
    normalize_absolute_coords,
    parse_key_combo,
)


class TestWin32Input(unittest.TestCase):
    """Tests for Win32 SendInput structs, coordinate normalization, and key combo parsing."""

    def test_input_struct_size_on_64bit_windows(self) -> None:
        if sys.maxsize > 2**32:
            self.assertEqual(ctypes.sizeof(INPUT), 40)
        else:
            self.assertEqual(ctypes.sizeof(INPUT), 28)

    def test_normalize_absolute_coords_primary_monitor(self) -> None:
        rect = VirtualScreenRect(left=0, top=0, width=1920, height=1080)
        self.assertEqual(normalize_absolute_coords(0, 0, rect), (0, 0))
        self.assertEqual(normalize_absolute_coords(1919, 1079, rect), (65535, 65535))
        nx, ny = normalize_absolute_coords(960, 540, rect)
        self.assertTrue(32000 <= nx <= 33500)
        self.assertTrue(32000 <= ny <= 33500)

    def test_normalize_absolute_coords_negative_multimonitor_and_clamping(self) -> None:
        rect = VirtualScreenRect(left=-1920, top=-200, width=3840, height=1280)
        self.assertEqual(normalize_absolute_coords(-1920, -200, rect), (0, 0))
        self.assertEqual(normalize_absolute_coords(1919, 1079, rect), (65535, 65535))
        # Out-of-bounds clamping
        self.assertEqual(normalize_absolute_coords(-5000, -1000, rect), (0, 0))
        self.assertEqual(normalize_absolute_coords(9999, 9999, rect), (65535, 65535))

        # Edge case: 1x1 or 0x0 virtual rect must not divide by zero
        tiny = VirtualScreenRect(left=10, top=20, width=1, height=1)
        nx, ny = normalize_absolute_coords(10, 20, tiny)
        self.assertTrue(0 <= nx <= 65535)
        self.assertTrue(0 <= ny <= 65535)

    def test_parse_key_combo_valid_and_invalid(self) -> None:
        self.assertEqual(parse_key_combo("Ctrl+C"), [0x11, 0x43])
        self.assertEqual(parse_key_combo("ctrl + shift + a"), [0x11, 0x10, 0x41])
        self.assertEqual(parse_key_combo("Alt+Tab"), [0x12, 0x09])
        self.assertEqual(parse_key_combo("Win+D"), [0x5B, 0x44])
        self.assertEqual(parse_key_combo("F1"), [0x70])
        self.assertEqual(parse_key_combo("F12"), [0x7B])
        self.assertEqual(parse_key_combo("Enter"), [0x0D])
        self.assertEqual(parse_key_combo("Esc"), [0x1B])
        self.assertEqual(parse_key_combo("Space"), [0x20])
        self.assertEqual(parse_key_combo("PgUp"), [0x21])
        self.assertEqual(parse_key_combo("PgDn"), [0x22])
        self.assertEqual(parse_key_combo("Delete"), [0x2E])
        self.assertEqual(parse_key_combo("Up"), [0x26])
        self.assertEqual(parse_key_combo("0"), [0x30])

        for bad in ("", "   ", "Ctrl+", "+A", "NotAValidKeyXYZ"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_key_combo(bad)


class TestHotkeys(unittest.TestCase):
    """Tests for hotkey parsing, Tkinter event formatting, and HotkeyManager lifecycle."""

    def test_parse_hotkey_spec(self) -> None:
        mods, vk = parse_hotkey_spec("F6")
        self.assertEqual(vk, 0x75)
        self.assertTrue(mods & MOD_NOREPEAT)
        self.assertEqual(mods & (MOD_CONTROL | MOD_ALT | MOD_SHIFT | MOD_WIN), 0)

        mods, vk = parse_hotkey_spec("Ctrl+Shift+A")
        self.assertEqual(vk, 0x41)
        self.assertTrue(mods & MOD_NOREPEAT)
        self.assertTrue(mods & MOD_CONTROL)
        self.assertTrue(mods & MOD_SHIFT)

        mods, vk = parse_hotkey_spec("Alt+Win+Esc")
        self.assertEqual(vk, 0x1B)
        self.assertTrue(mods & MOD_ALT)
        self.assertTrue(mods & MOD_WIN)

        for bad in ("", "Ctrl", "Ctrl+UnknownKey", "Ctrl+Shift"):
            with self.subTest(bad=bad):
                with self.assertRaises(ValueError):
                    parse_hotkey_spec(bad)

    def test_format_hotkey_from_tk_event(self) -> None:
        # Bare modifiers must return None
        for keysym in ("Control_L", "Control_R", "Shift_L", "Shift_R", "Alt_L", "Alt_R", "Super_L", "Super_R"):
            self.assertIsNone(format_hotkey_from_tk_event(keysym, 0))

        self.assertEqual(format_hotkey_from_tk_event("F6", 0), "F6")
        self.assertEqual(format_hotkey_from_tk_event("Escape", 0), "Esc")
        self.assertEqual(format_hotkey_from_tk_event("Return", 0), "Enter")
        self.assertEqual(format_hotkey_from_tk_event("a", 0x4), "Ctrl+A")
        self.assertEqual(format_hotkey_from_tk_event("F8", 0x1 | 0x4), "Ctrl+Shift+F8")
        self.assertEqual(format_hotkey_from_tk_event("s", 0x20000), "Alt+S")

    def test_hotkey_manager_lifecycle_real_and_mocked(self) -> None:
        # 1. Real Win32 message-loop start/register/stop check (handles sandbox ERROR_ACCESS_DENIED=5)
        mgr = HotkeyManager()
        mgr.start()
        try:
            ok, msg = mgr.register("test_hk", "Ctrl+Alt+Shift+F20", lambda: None)
            if not ok:
                # Sandboxed processes often deny RegisterHotKey with Win32 error 5
                self.assertIn("Win32 error 5", msg)

            bad_ok, bad_msg = mgr.register("bad_hk", "InvalidKeySpecXYZ", lambda: None)
            self.assertFalse(bad_ok)
            self.assertTrue(len(bad_msg) > 0)
            mgr.unregister("test_hk")
            mgr.unregister_all()
        finally:
            mgr.stop()

        # 2. Mocked Win32 user32 verifying thread-affinity and full lifecycle
        real_user32 = hotkeys_mod._get_user32()
        caller_tid = threading.get_ident()
        register_tids: list[int] = []
        unregister_tids: list[int] = []
        registered_ids: set[int] = set()

        class FakeUser32:
            def PeekMessageW(self, msg_ptr, hwnd, fmin, fmax, remove):
                return real_user32.PeekMessageW(msg_ptr, hwnd, fmin, fmax, remove)

            def GetMessageW(self, msg_ptr, hwnd, fmin, fmax):
                return real_user32.GetMessageW(msg_ptr, hwnd, fmin, fmax)

            def PostThreadMessageW(self, tid, msg_id, wp, lp):
                return real_user32.PostThreadMessageW(tid, msg_id, wp, lp)

            def RegisterHotKey(self, hwnd, hk_id, mods, vk):
                register_tids.append(threading.get_ident())
                registered_ids.add(hk_id)
                return 1

            def UnregisterHotKey(self, hwnd, hk_id):
                unregister_tids.append(threading.get_ident())
                registered_ids.discard(hk_id)
                return 1

        fake_user32 = FakeUser32()
        with mock.patch.object(hotkeys_mod, "_get_user32", return_value=fake_user32):
            mocked_mgr = HotkeyManager()
            mocked_mgr.start()
            try:
                ok, msg = mocked_mgr.register("hk1", "Ctrl+Shift+F9", lambda: None)
                self.assertTrue(ok, msg)
                self.assertEqual(len(register_tids), 1)
                self.assertNotEqual(register_tids[0], caller_tid)

                cfg = HotkeyConfig(
                    start_stop="F6",
                    pause_resume="F7",
                    capture_point="F8",
                    emergency_stop="Esc",
                )
                failures = mocked_mgr.apply_config(
                    cfg,
                    {
                        "start_stop": lambda: None,
                        "pause_resume": lambda: None,
                        "capture_point": lambda: None,
                        "emergency_stop": lambda: None,
                    },
                    include_emergency=False,
                )
                self.assertEqual(failures, {})
                # Emergency should not be registered while include_emergency=False
                self.assertEqual(len(registered_ids), 3)

                self.assertTrue(mocked_mgr.set_emergency_active(True, cfg.emergency_stop, lambda: None))
                self.assertEqual(len(registered_ids), 4)
                self.assertTrue(mocked_mgr.set_emergency_active(False, cfg.emergency_stop, lambda: None))
                self.assertEqual(len(registered_ids), 3)

                # Verify RegisterHotKey failure (1409 already registered) surfaces clean error
                with mock.patch.object(fake_user32, "RegisterHotKey", return_value=0), mock.patch.object(
                    ctypes, "get_last_error", return_value=ERROR_HOTKEY_ALREADY_REGISTERED
                ):
                    dup_ok, dup_msg = mocked_mgr.register("dup", "F10", lambda: None)
                    self.assertFalse(dup_ok)
                    self.assertIn("1409", dup_msg)

                mocked_mgr.unregister_all()
                self.assertEqual(len(registered_ids), 0)
                self.assertTrue(all(tid != caller_tid for tid in unregister_tids))
            finally:
                mocked_mgr.stop()
                self.assertEqual(WM_QUIT, 0x0012)


if __name__ == "__main__":
    unittest.main()
