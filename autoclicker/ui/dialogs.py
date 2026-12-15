"""Modal dark-themed dialogs for bulk editing, hotkey configuration, and prompts."""

from __future__ import annotations

from typing import Any
import tkinter as tk
from tkinter import ttk

from autoclicker.hotkeys import format_hotkey_from_tk_event, parse_hotkey_spec
from autoclicker.models import HotkeyConfig
from autoclicker.ui.theme import COLORS, FONTS, apply_dark_theme


class _BaseModalDialog(tk.Toplevel):
    """Base class for centered, dark-themed modal Toplevel dialogs."""

    def __init__(self, parent: tk.Misc, title: str) -> None:
        super().__init__(parent)
        self.parent = parent
        self._closed = False
        self.withdraw()
        self.title(title)
        self.resizable(False, False)
        apply_dark_theme(self)
        self.configure(bg=COLORS["bg_root"])
        if isinstance(parent, (tk.Tk, tk.Toplevel)):
            self.transient(parent)
        self.protocol("WM_DELETE_WINDOW", self._on_cancel)

    def _finish_setup(self, wait: bool = False) -> None:
        """Center the dialog over parent, show it, and optionally wait until closed."""
        self.update_idletasks()
        req_w = max(self.winfo_reqwidth(), 320)
        req_h = max(self.winfo_reqheight(), 140)

        pos_x, pos_y = self._compute_center_position(req_w, req_h)
        self.geometry(f"{req_w}x{req_h}+{pos_x}+{pos_y}")
        self.deiconify()
        self.lift()
        try:
            self.grab_set()
        except tk.TclError:
            pass
        if wait:
            self.wait_window(self)

    def _compute_center_position(self, width: int, height: int) -> tuple[int, int]:
        try:
            self.parent.update_idletasks()
            if self.parent.winfo_viewable():
                px = self.parent.winfo_rootx()
                py = self.parent.winfo_rooty()
                pw = self.parent.winfo_width()
                ph = self.parent.winfo_height()
                if pw > 1 and ph > 1:
                    return max(0, px + (pw - width) // 2), max(0, py + (ph - height) // 2)
        except Exception:
            pass

        screen_w = self.winfo_screenwidth()
        screen_h = self.winfo_screenheight()
        return max(0, (screen_w - width) // 2), max(0, (screen_h - height) // 2)

    def _on_cancel(self) -> None:
        self._close()

    def _close(self) -> None:
        if self._closed:
            return
        self._closed = True
        try:
            self.grab_release()
        except Exception:
            pass
        try:
            self.destroy()
        except Exception:
            pass


class PromptNameDialog(_BaseModalDialog):
    """Modal dialog prompting for a profile or item name."""

    def __init__(
        self,
        parent: tk.Misc,
        title: str,
        prompt: str,
        initial_value: str = "",
        *,
        wait: bool = True,
    ) -> None:
        """Build and show the name prompt dialog."""
        super().__init__(parent, title)
        self.result: str | None = None

        self._name_var = tk.StringVar(value=initial_value)
        self._error_var = tk.StringVar(value="")

        container = ttk.Frame(self, padding=16)
        container.pack(fill="both", expand=True)

        ttk.Label(
            container,
            text=prompt,
            font=FONTS["body"],
            wraplength=360,
        ).pack(anchor="w", pady=(0, 8))

        self._entry = ttk.Entry(container, textvariable=self._name_var, width=40)
        self._entry.pack(fill="x", pady=(0, 6))
        self._entry.bind("<Return>", lambda _e: self._on_ok())
        self._entry.bind("<Escape>", lambda _e: self._on_cancel())

        self._error_label = tk.Label(
            container,
            textvariable=self._error_var,
            bg=COLORS["bg_root"],
            fg=COLORS["danger"],
            font=FONTS["small"],
            anchor="w",
        )
        self._error_label.pack(fill="x", pady=(0, 10))

        btn_row = ttk.Frame(container)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="ยกเลิก", command=self._on_cancel).pack(side="right")
        ttk.Button(
            btn_row,
            text="ตกลง",
            style="Accent.TButton",
            command=self._on_ok,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Escape>", lambda _e: self._on_cancel())
        self._finish_setup(wait=False)
        self._entry.focus_set()
        self._entry.selection_range(0, "end")
        if wait:
            self.wait_window(self)

    def _on_ok(self) -> None:
        value = self._name_var.get().strip()
        if not value:
            self._error_var.set("กรุณากรอกชื่อ (ห้ามเว้นว่าง)")
            self._entry.focus_set()
            return
        self.result = value
        self._close()

    def _on_cancel(self) -> None:
        self.result = None
        self._close()


class BulkEditDialog(_BaseModalDialog):
    """Modal dialog for selectively bulk-editing multiple ClickSteps."""

    _ENABLE_CHOICE = "เปิดใช้งาน (Enable)"
    _DISABLE_CHOICE = "ปิดใช้งาน (Disable)"

    def __init__(
        self,
        parent: tk.Misc,
        step_count: int,
        delay_unit: str = "ms",
        *,
        wait: bool = True,
    ) -> None:
        """Build and show the bulk-edit dialog."""
        super().__init__(parent, "แก้ไขหลายขั้นตอนพร้อมกัน")
        self.step_count = max(0, int(step_count))
        self.delay_unit = "s" if str(delay_unit).strip().lower() == "s" else "ms"
        self.result: dict[str, Any] | None = None

        self._use_delay = tk.BooleanVar(value=False)
        self._use_jitter = tk.BooleanVar(value=False)
        self._use_pos_jitter = tk.BooleanVar(value=False)
        self._use_repeat = tk.BooleanVar(value=False)
        self._use_enabled = tk.BooleanVar(value=False)

        default_delay = "0.5" if self.delay_unit == "s" else "500"
        self._delay_var = tk.StringVar(value=default_delay)
        self._jitter_var = tk.StringVar(value="0")
        self._pos_jitter_var = tk.StringVar(value="0")
        self._repeat_var = tk.StringVar(value="1")
        self._enabled_var = tk.StringVar(value=self._ENABLE_CHOICE)
        self._error_var = tk.StringVar(value="")

        container = ttk.Frame(self, padding=16)
        container.pack(fill="both", expand=True)

        ttk.Label(
            container,
            text=f"แก้ไขค่าพร้อมกัน ({self.step_count} ขั้นตอน)",
            font=FONTS["heading"],
        ).pack(anchor="w")
        ttk.Label(
            container,
            text="ติ๊กเลือกเฉพาะค่าที่ต้องการเปลี่ยน แล้วกดนำไปใช้",
            style="Secondary.TLabel",
        ).pack(anchor="w", pady=(2, 12))

        card = ttk.Frame(container, style="Card.TFrame", padding=12)
        card.pack(fill="x", pady=(0, 8))
        card.columnconfigure(1, weight=1)

        delay_label = (
            "ดีเลย์ (วินาที / s)" if self.delay_unit == "s" else "ดีเลย์ (มิลลิวินาที / ms)"
        )
        self._delay_entry = self._add_field_row(
            card, 0, self._use_delay, delay_label, self._delay_var
        )
        self._jitter_entry = self._add_field_row(
            card, 1, self._use_jitter, "สุ่มดีเลย์ ± (ms)", self._jitter_var
        )
        self._pos_jitter_entry = self._add_field_row(
            card, 2, self._use_pos_jitter, "สุ่มพิกัด ± (px)", self._pos_jitter_var
        )
        self._repeat_entry = self._add_field_row(
            card, 3, self._use_repeat, "จำนวนทำซ้ำ (ครั้ง)", self._repeat_var
        )

        cb_enabled = ttk.Checkbutton(
            card,
            text="สถานะใช้งาน",
            variable=self._use_enabled,
            command=self._sync_states,
        )
        cb_enabled.grid(row=4, column=0, sticky="w", padx=(0, 12), pady=4)
        self._enabled_combo = ttk.Combobox(
            card,
            textvariable=self._enabled_var,
            values=(self._ENABLE_CHOICE, self._DISABLE_CHOICE),
            state="disabled",
            width=22,
        )
        self._enabled_combo.grid(row=4, column=1, sticky="ew", pady=4)

        tk.Label(
            container,
            textvariable=self._error_var,
            bg=COLORS["bg_root"],
            fg=COLORS["danger"],
            font=FONTS["small"],
            anchor="w",
        ).pack(fill="x", pady=(2, 10))

        btn_row = ttk.Frame(container)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="ยกเลิก", command=self._on_cancel).pack(side="right")
        ttk.Button(
            btn_row,
            text="นำไปใช้",
            style="Accent.TButton",
            command=self._on_apply,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Return>", lambda _e: self._on_apply())
        self.bind("<Escape>", lambda _e: self._on_cancel())
        self._sync_states()
        self._finish_setup(wait=wait)

    def _add_field_row(
        self,
        parent: ttk.Frame,
        row: int,
        check_var: tk.BooleanVar,
        label: str,
        value_var: tk.StringVar,
    ) -> ttk.Entry:
        cb = ttk.Checkbutton(
            parent,
            text=label,
            variable=check_var,
            command=self._sync_states,
        )
        cb.grid(row=row, column=0, sticky="w", padx=(0, 12), pady=4)
        entry = ttk.Entry(parent, textvariable=value_var, width=22)
        entry.grid(row=row, column=1, sticky="ew", pady=4)
        return entry

    def _sync_states(self) -> None:
        self._delay_entry.configure(state="normal" if self._use_delay.get() else "disabled")
        self._jitter_entry.configure(state="normal" if self._use_jitter.get() else "disabled")
        self._pos_jitter_entry.configure(
            state="normal" if self._use_pos_jitter.get() else "disabled"
        )
        self._repeat_entry.configure(state="normal" if self._use_repeat.get() else "disabled")
        self._enabled_combo.configure(
            state="readonly" if self._use_enabled.get() else "disabled"
        )

    def _on_apply(self) -> None:
        updates: dict[str, Any] = {}
        try:
            if self._use_delay.get():
                raw_delay = self._delay_var.get().strip()
                if self.delay_unit == "s":
                    sec = float(raw_delay)
                    if sec < 0:
                        raise ValueError("ดีเลย์ต้องไม่ติดลบ")
                    updates["delay_ms"] = int(round(sec * 1000.0))
                else:
                    ms = int(round(float(raw_delay)))
                    if ms < 0:
                        raise ValueError("ดีเลย์ต้องไม่ติดลบ")
                    updates["delay_ms"] = ms

            if self._use_jitter.get():
                jitter = int(self._jitter_var.get().strip())
                if jitter < 0:
                    raise ValueError("สุ่มดีเลย์ต้องไม่ติดลบ")
                updates["jitter_ms"] = jitter

            if self._use_pos_jitter.get():
                pos_jitter = int(self._pos_jitter_var.get().strip())
                if pos_jitter < 0:
                    raise ValueError("สุ่มพิกัดต้องไม่ติดลบ")
                updates["pos_jitter_px"] = pos_jitter

            if self._use_repeat.get():
                repeat = int(self._repeat_var.get().strip())
                if repeat < 1:
                    raise ValueError("จำนวนทำซ้ำต้องอย่างน้อย 1")
                updates["repeat_count"] = repeat

            if self._use_enabled.get():
                updates["enabled"] = self._enabled_var.get() == self._ENABLE_CHOICE

        except ValueError as exc:
            self._error_var.set(f"ค่าไม่ถูกต้อง: {exc}")
            return

        if not updates:
            self._error_var.set("กรุณาเลือกอย่างน้อย 1 รายการที่ต้องการแก้ไข")
            return

        self.result = updates
        self._close()

    def _on_cancel(self) -> None:
        self.result = None
        self._close()


class HotkeySettingsDialog(_BaseModalDialog):
    """Modal dialog for configuring global hotkeys with interactive key capture."""

    _FIELDS: tuple[tuple[str, str], ...] = (
        ("start_stop", "เริ่ม / หยุดทำงาน"),
        ("pause_resume", "พัก / ทำต่อ"),
        ("capture_point", "จับพิกัดเมาส์"),
        ("emergency_stop", "หยุดฉุกเฉิน (ขณะทำงาน)"),
    )

    def __init__(
        self,
        parent: tk.Misc,
        current: HotkeyConfig,
        *,
        wait: bool = True,
    ) -> None:
        """Build and show the hotkey configuration dialog."""
        super().__init__(parent, "ตั้งค่าปุ่มลัด (Hotkeys)")
        self.result: HotkeyConfig | None = None

        self._vars: dict[str, tk.StringVar] = {
            "start_stop": tk.StringVar(value=current.start_stop),
            "pause_resume": tk.StringVar(value=current.pause_resume),
            "capture_point": tk.StringVar(value=current.capture_point),
            "emergency_stop": tk.StringVar(value=current.emergency_stop),
        }
        self._entries: dict[str, ttk.Entry] = {}
        self._status_var = tk.StringVar(
            value="คลิกที่ช่องแล้วกดปุ่มหรือคีย์ลัดที่ต้องการ (เช่น F6, Ctrl+Shift+1, Esc)"
        )
        self._error_var = tk.StringVar(value="")

        container = ttk.Frame(self, padding=16)
        container.pack(fill="both", expand=True)

        ttk.Label(
            container,
            text="ตั้งค่าปุ่มลัดควบคุมโปรแกรม",
            font=FONTS["heading"],
        ).pack(anchor="w")
        ttk.Label(
            container,
            textvariable=self._status_var,
            style="Secondary.TLabel",
            wraplength=420,
        ).pack(anchor="w", pady=(2, 12))

        card = ttk.Frame(container, style="Card.TFrame", padding=12)
        card.pack(fill="x", pady=(0, 8))
        card.columnconfigure(1, weight=1)

        for row, (field_name, label_text) in enumerate(self._FIELDS):
            ttk.Label(card, text=label_text, style="Card.TLabel").grid(
                row=row, column=0, sticky="w", padx=(0, 14), pady=5
            )
            entry = ttk.Entry(
                card,
                textvariable=self._vars[field_name],
                width=24,
                font=FONTS["mono"],
                justify="center",
            )
            entry.grid(row=row, column=1, sticky="ew", pady=5)
            entry.bind("<FocusIn>", lambda _e, fn=field_name: self._on_capture_focus(fn))
            entry.bind("<KeyPress>", lambda e, fn=field_name: self._on_capture_keypress(e, fn))
            self._entries[field_name] = entry

        tk.Label(
            container,
            textvariable=self._error_var,
            bg=COLORS["bg_root"],
            fg=COLORS["danger"],
            font=FONTS["small"],
            anchor="w",
            wraplength=420,
        ).pack(fill="x", pady=(2, 10))

        btn_row = ttk.Frame(container)
        btn_row.pack(fill="x")

        ttk.Button(
            btn_row,
            text="คืนค่าเริ่มต้น",
            command=self._on_reset_defaults,
        ).pack(side="left")

        ttk.Button(btn_row, text="ยกเลิก", command=self._on_cancel).pack(side="right")
        ttk.Button(
            btn_row,
            text="บันทึก",
            style="Accent.TButton",
            command=self._on_save,
        ).pack(side="right", padx=(0, 8))

        self.bind("<Escape>", self._on_window_escape)
        self._finish_setup(wait=wait)

    def _on_capture_focus(self, field_name: str) -> None:
        label = dict(self._FIELDS).get(field_name, field_name)
        self._status_var.set(f"กำลังรอรับปุ่มสำหรับ '{label}' — กดคีย์ที่ต้องการได้เลย")

    def _on_capture_keypress(self, event: tk.Event, field_name: str) -> str:
        formatted = format_hotkey_from_tk_event(str(event.keysym), int(event.state))
        if formatted is None:
            return "break"
        try:
            parse_hotkey_spec(formatted)
        except ValueError as exc:
            self._error_var.set(f"ปุ่มลัดนี้ไม่รองรับ: {exc}")
            return "break"

        self._vars[field_name].set(formatted)
        self._error_var.set("")
        return "break"

    def _on_window_escape(self, _event: tk.Event) -> None:
        # Allow Esc to be captured inside hotkey entries instead of closing the dialog.
        focused = self.focus_get()
        if focused in self._entries.values():
            return
        self._on_cancel()

    def _on_reset_defaults(self) -> None:
        defaults = HotkeyConfig()
        for field_name, _ in self._FIELDS:
            self._vars[field_name].set(getattr(defaults, field_name))
        self._error_var.set("")
        self._status_var.set("คืนค่าปุ่มลัดเริ่มต้นแล้ว (F6, F7, F8, Esc)")

    def _on_save(self) -> None:
        values: dict[str, str] = {}
        seen: dict[str, str] = {}
        field_labels = dict(self._FIELDS)

        for field_name, _ in self._FIELDS:
            spec = self._vars[field_name].get().strip()
            if not spec:
                self._error_var.set(f"กรุณากำหนดปุ่มลัดสำหรับ '{field_labels[field_name]}'")
                return
            try:
                parse_hotkey_spec(spec)
            except ValueError as exc:
                self._error_var.set(f"'{field_labels[field_name]}' ไม่ถูกต้อง: {exc}")
                return

            norm = spec.lower()
            if norm in seen:
                other_label = field_labels[seen[norm]]
                self._error_var.set(
                    f"ปุ่มลัดซ้ำกัน: '{field_labels[field_name]}' และ '{other_label}' ใช้ '{spec}' เหมือนกัน"
                )
                return
            seen[norm] = field_name
            values[field_name] = spec

        self.result = HotkeyConfig(
            start_stop=values["start_stop"],
            pause_resume=values["pause_resume"],
            capture_point=values["capture_point"],
            emergency_stop=values["emergency_stop"],
        )
        self._close()

    def _on_cancel(self) -> None:
        self.result = None
        self._close()
