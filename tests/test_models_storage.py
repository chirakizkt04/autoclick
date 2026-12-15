"""Unit tests for autoclicker.models and autoclicker.storage."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from autoclicker.models import (
    ActionType,
    AppConfig,
    ClickStep,
    HotkeyConfig,
    LoopConfig,
    Profile,
)
from autoclicker.storage import ProfileManager


class TestModels(unittest.TestCase):
    """Tests for data models, Thai labels, serialization, and validation."""

    def test_action_type_thai_labels_and_round_trip(self) -> None:
        expected = {
            ActionType.LEFT_CLICK: "คลิกซ้าย",
            ActionType.RIGHT_CLICK: "คลิกขวา",
            ActionType.MIDDLE_CLICK: "คลิกกลาง",
            ActionType.DOUBLE_CLICK: "ดับเบิลคลิก",
            ActionType.HOLD_LEFT: "กดซ้ายค้าง",
            ActionType.KEY_PRESS: "กดปุ่ม/คีย์ลัด",
            ActionType.TYPE_TEXT: "พิมพ์ข้อความ",
            ActionType.WAIT: "รอเวลา",
        }
        for action, label in expected.items():
            self.assertEqual(ActionType.label_th(action), label)
            self.assertEqual(ActionType.from_label_th(label), action)

        self.assertTrue(ActionType.LEFT_CLICK.is_mouse)
        self.assertTrue(ActionType.RIGHT_CLICK.is_mouse)
        self.assertTrue(ActionType.MIDDLE_CLICK.is_mouse)
        self.assertTrue(ActionType.DOUBLE_CLICK.is_mouse)
        self.assertTrue(ActionType.HOLD_LEFT.is_mouse)
        self.assertFalse(ActionType.KEY_PRESS.is_mouse)
        self.assertFalse(ActionType.TYPE_TEXT.is_mouse)
        self.assertFalse(ActionType.WAIT.is_mouse)

    def test_click_step_round_trip_and_clone(self) -> None:
        step = ClickStep(
            name="ปุ่มยืนยัน",
            action=ActionType.HOLD_LEFT,
            enabled=False,
            x=-500,
            y=420,
            hold_ms=350,
            key_value="",
            delay_ms=1200,
            jitter_ms=50,
            pos_jitter_px=4,
            repeat_count=3,
        )
        restored = ClickStep.from_dict(step.to_dict())
        self.assertEqual(restored.id, step.id)
        self.assertEqual(restored.name, "ปุ่มยืนยัน")
        self.assertEqual(restored.action, ActionType.HOLD_LEFT)
        self.assertFalse(restored.enabled)
        self.assertEqual(restored.x, -500)
        self.assertEqual(restored.y, 420)
        self.assertEqual(restored.hold_ms, 350)
        self.assertEqual(restored.delay_ms, 1200)
        self.assertEqual(restored.jitter_ms, 50)
        self.assertEqual(restored.pos_jitter_px, 4)
        self.assertEqual(restored.repeat_count, 3)

        cloned = step.clone()
        self.assertNotEqual(cloned.id, step.id)
        self.assertEqual(cloned.name, step.name)
        self.assertEqual(cloned.action, step.action)
        self.assertEqual(cloned.x, step.x)
        self.assertEqual(cloned.y, step.y)
        self.assertEqual(cloned.repeat_count, step.repeat_count)
        self.assertTrue(isinstance(step.summary_th(), str) and len(step.summary_th()) > 0)

    def test_click_step_clamping_and_invalid_action(self) -> None:
        restored = ClickStep.from_dict(
            {
                "action": "totally_invalid_action",
                "hold_ms": -100,
                "delay_ms": -50,
                "jitter_ms": -10,
                "pos_jitter_px": -5,
                "repeat_count": 0,
            }
        )
        self.assertIsInstance(restored.action, ActionType)
        self.assertEqual(restored.hold_ms, 0)
        self.assertEqual(restored.delay_ms, 0)
        self.assertEqual(restored.jitter_ms, 0)
        self.assertEqual(restored.pos_jitter_px, 0)
        self.assertEqual(restored.repeat_count, 1)

    def test_loop_config_round_trip_and_clamping(self) -> None:
        cfg = LoopConfig(loop_count=5, loop_delay_ms=250, loop_jitter_ms=40, start_delay_s=1.5)
        restored = LoopConfig.from_dict(cfg.to_dict())
        self.assertEqual(restored, cfg)

        clamped = LoopConfig.from_dict(
            {
                "loop_count": -3,
                "loop_delay_ms": -200,
                "loop_jitter_ms": -15,
                "start_delay_s": -2.5,
            }
        )
        self.assertEqual(clamped.loop_count, 0)
        self.assertEqual(clamped.loop_delay_ms, 0)
        self.assertEqual(clamped.loop_jitter_ms, 0)
        self.assertEqual(clamped.start_delay_s, 0.0)

    def test_hotkey_profile_and_app_config_round_trip(self) -> None:
        hk = HotkeyConfig(
            start_stop="Ctrl+F6",
            pause_resume="Ctrl+F7",
            capture_point="Alt+C",
            emergency_stop="Esc",
        )
        self.assertEqual(HotkeyConfig.from_dict(hk.to_dict()), hk)

        profile = Profile(
            name="โปรไฟล์ทดสอบ",
            steps=[
                ClickStep(name="Step 1", action=ActionType.LEFT_CLICK, x=100, y=200),
                ClickStep(name="Step 2", action=ActionType.TYPE_TEXT, key_value="สวัสดี"),
            ],
            loop_config=LoopConfig(loop_count=2, loop_delay_ms=500),
            updated_at="2026-01-01T00:00:00",
        )
        restored_profile = Profile.from_dict(profile.to_dict())
        self.assertEqual(restored_profile.name, "โปรไฟล์ทดสอบ")
        self.assertEqual(len(restored_profile.steps), 2)
        self.assertEqual(restored_profile.steps[1].key_value, "สวัสดี")
        self.assertEqual(restored_profile.loop_config.loop_count, 2)

        app_cfg = AppConfig(
            active_profile="โปรไฟล์ทดสอบ",
            always_on_top=True,
            delay_unit="s",
            window_geometry="1280x800",
            hotkeys=hk,
            target_mode="web_cdp",
            cdp_port=9333,
        )
        restored_app = AppConfig.from_dict(app_cfg.to_dict())
        self.assertEqual(restored_app.active_profile, "โปรไฟล์ทดสอบ")
        self.assertTrue(restored_app.always_on_top)
        self.assertEqual(restored_app.delay_unit, "s")
        self.assertEqual(restored_app.window_geometry, "1280x800")
        self.assertEqual(restored_app.hotkeys, hk)
        self.assertEqual(restored_app.target_mode, "web_cdp")
        self.assertEqual(restored_app.cdp_port, 9333)

        clamped_app = AppConfig.from_dict(
            {"target_mode": "invalid_mode", "cdp_port": 999999}
        )
        self.assertEqual(clamped_app.target_mode, "desktop")
        self.assertEqual(clamped_app.cdp_port, 65535)


class TestProfileManager(unittest.TestCase):
    """Tests for ProfileManager persistence and lifecycle using TemporaryDirectory."""

    def setUp(self) -> None:
        self._tmpdir = tempfile.TemporaryDirectory()
        self.base_dir = Path(self._tmpdir.name)
        self.pm = ProfileManager(base_dir=self.base_dir)

    def tearDown(self) -> None:
        self._tmpdir.cleanup()

    def test_initial_default_profile_created(self) -> None:
        profiles = self.pm.list_profiles()
        self.assertIn("Default", profiles)
        default_profile = self.pm.load_profile("Default")
        self.assertEqual(default_profile.name, "Default")

    def test_config_persistence(self) -> None:
        cfg = self.pm.load_config()
        cfg.always_on_top = True
        cfg.delay_unit = "s"
        cfg.hotkeys.start_stop = "F9"
        self.pm.save_config(cfg)

        reloaded = self.pm.load_config()
        self.assertTrue(reloaded.always_on_top)
        self.assertEqual(reloaded.delay_unit, "s")
        self.assertEqual(reloaded.hotkeys.start_stop, "F9")

    def test_thai_and_special_char_profile_crud(self) -> None:
        thai_name = "โปรไฟล์เกม: <ทดสอบ>/1"
        steps = [ClickStep(name="คลิกแรก", action=ActionType.LEFT_CLICK, x=150, y=250)]
        created = self.pm.create_profile(thai_name, steps=steps, loop_config=LoopConfig(loop_count=3))
        self.assertEqual(created.name, thai_name)
        self.assertIn(thai_name, self.pm.list_profiles())

        loaded = self.pm.load_profile(thai_name)
        self.assertEqual(loaded.name, thai_name)
        self.assertEqual(len(loaded.steps), 1)
        self.assertEqual(loaded.steps[0].name, "คลิกแรก")
        self.assertEqual(loaded.loop_config.loop_count, 3)

        # Duplicate
        dup_name = "สำเนาโปรไฟล์ไทย"
        dup = self.pm.duplicate_profile(thai_name, dup_name)
        self.assertEqual(dup.name, dup_name)
        self.assertIn(dup_name, self.pm.list_profiles())
        self.assertEqual(len(dup.steps), 1)

        # Rename
        renamed_name = "โปรไฟล์ใหม่"
        renamed = self.pm.rename_profile(dup_name, renamed_name)
        self.assertEqual(renamed.name, renamed_name)
        self.assertNotIn(dup_name, self.pm.list_profiles())
        self.assertIn(renamed_name, self.pm.list_profiles())

        # Save updates updated_at
        old_ts = renamed.updated_at
        renamed.steps.append(ClickStep(name="ขั้นที่สอง", action=ActionType.WAIT, delay_ms=200))
        self.pm.save_profile(renamed)
        reloaded_renamed = self.pm.load_profile(renamed_name)
        self.assertEqual(len(reloaded_renamed.steps), 2)
        self.assertTrue(bool(reloaded_renamed.updated_at))
        if old_ts:
            self.assertGreaterEqual(reloaded_renamed.updated_at, old_ts)

    def test_delete_keeps_default_available(self) -> None:
        self.pm.create_profile("TempProfile")
        self.pm.delete_profile("TempProfile")
        self.assertNotIn("TempProfile", self.pm.list_profiles())

        # Deleting Default when it's the only profile still ensures Default exists (or forbids removal)
        self.pm.delete_profile("Default")
        profiles = self.pm.list_profiles()
        self.assertGreaterEqual(len(profiles), 1)
        self.assertIn("Default", profiles)

    def test_export_and_import_with_collision_handling(self) -> None:
        p = self.pm.create_profile(
            "ฟาร์มของ",
            steps=[ClickStep(name="เก็บของ", action=ActionType.RIGHT_CLICK, x=800, y=600)],
        )
        export_path = self.base_dir / "exported.json"
        self.pm.export_profile(p, export_path)
        self.assertTrue(export_path.exists())
        data = json.loads(export_path.read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "ฟาร์มของ")

        imported1 = self.pm.import_profile(export_path)
        self.assertEqual(imported1.name, "ฟาร์มของ (2)")
        self.assertIn("ฟาร์มของ (2)", self.pm.list_profiles())

        imported2 = self.pm.import_profile(export_path)
        self.assertEqual(imported2.name, "ฟาร์มของ (3)")
        self.assertIn("ฟาร์มของ (3)", self.pm.list_profiles())


if __name__ == "__main__":
    unittest.main()
