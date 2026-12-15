#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Main application window for the Multi-Point Auto Clicker & Keyboard Tool."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox, ttk
from typing import Any, Callable

from autoclicker.cdp_client import (
    CDPInputBackend,
    CDPTarget,
    launch_debug_browser,
    list_cdp_targets,
)
from autoclicker.engine import EngineProgress, EngineState, ExecutionEngine
from autoclicker.hotkeys import HotkeyManager
from autoclicker.models import (
    ActionType,
    AppConfig,
    ClickStep,
    HotkeyConfig,
    LoopConfig,
    Profile,
)
from autoclicker.storage import ProfileManager
from autoclicker.ui.dialogs import BulkEditDialog, HotkeySettingsDialog, PromptNameDialog
from autoclicker.ui.overlay import PinPreviewOverlay, ScreenPickerOverlay
from autoclicker.ui.theme import COLORS, FONTS, apply_dark_theme, create_card
from autoclicker.win32_input import get_cursor_pos


_STATE_LABELS_TH: dict[EngineState, tuple[str, str]] = {
    EngineState.IDLE: ("พร้อมทำงาน", COLORS.get("text_secondary", "#94A3B8")),
    EngineState.COUNTDOWN: ("นับถอยหลัง", COLORS.get("warning", "#F59E0B")),
    EngineState.RUNNING: ("กำลังทำงาน", COLORS.get("success", "#10B981")),
    EngineState.PAUSED: ("พักชั่วคราว", COLORS.get("warning", "#F59E0B")),
    EngineState.STOPPING: ("กำลังหยุด", COLORS.get("danger", "#EF4444")),
}

_TREE_COLUMNS: tuple[str, ...] = (
    "index",
    "enabled",
    "name",
    "action",
    "target",
    "delay",
    "jitter",
    "repeat",
)

_WEB_INPUT_MODE_OPTIONS: tuple[tuple[str, str], ...] = (
    ("อัตโนมัติ (CDP+DOM)", "auto"),
    ("CDP แท้ (isTrusted)", "cdp"),
    ("DOM พื้นหลัง", "dom"),
)
_WEB_INPUT_LABEL_TO_MODE: dict[str, str] = {
    label: mode for label, mode in _WEB_INPUT_MODE_OPTIONS
}
_WEB_INPUT_MODE_TO_LABEL: dict[str, str] = {
    mode: label for label, mode in _WEB_INPUT_MODE_OPTIONS
}


class MainWindow:
    """Primary desktop window coordinating profiles, step editing, overlays, and execution."""

    def __init__(
        self,
        root: tk.Tk,
        profile_manager: ProfileManager | None = None,
    ) -> None:
        """Initialize the main window, load persisted state, and start background services."""
        self.root = root
        self.profile_manager = profile_manager or ProfileManager()
        self.config: AppConfig = self.profile_manager.load_config()
        self.profile: Profile = self._load_initial_profile()

        self._is_closing = False
        self._syncing_inspector = False
        self._syncing_loop = False
        self._selected_step_id: str | None = None
        self._active_step_id: str | None = None
        self._active_step_index: int = -1
        self._last_positive_loop_count: int = max(1, self.profile.loop_config.loop_count)
        self._picker_overlay: ScreenPickerOverlay | None = None
        self._web_picker_active = False
        self._web_picker_stop_event = threading.Event()
        self._ui_queue: queue.SimpleQueue[Callable[[], None]] = queue.SimpleQueue()
        self._ui_pump_id: str | None = None
        self._log_line_count = 0

        # Apply theme and window configuration
        self.style = apply_dark_theme(self.root)
        self.style.configure("CardBody.TFrame", background=COLORS["bg_card"])
        self.style.configure(
            "CardSecondary.TLabel",
            background=COLORS["bg_card"],
            foreground=COLORS["text_secondary"],
            font=FONTS.get("small", FONTS["body"]),
        )
        self.root.title("Multi-Point Auto Clicker & Keyboard Automation")
        self.root.geometry(self.config.window_geometry or "1180x780")
        self.root.minsize(1020, 700)
        self.root.attributes("-topmost", bool(self.config.always_on_top))

        # Overlay & core services
        self._pin_overlay = PinPreviewOverlay(self.root)
        self._cdp_backend = CDPInputBackend(on_log=self._on_engine_log_thread)
        self._cdp_targets: list[CDPTarget] = []
        self._cdp_viewport: tuple[int, int] | None = None
        self.engine = ExecutionEngine(
            on_progress=self._on_engine_progress_thread,
            on_log=self._on_engine_log_thread,
            on_finished=self._on_engine_finished_thread,
        )
        self.hotkey_manager = HotkeyManager()
        self.hotkey_manager.start()

        # Tkinter Variables
        self._profile_var = tk.StringVar(value=self.profile.name)
        self._show_pins_var = tk.BooleanVar(value=False)
        self._always_on_top_var = tk.BooleanVar(value=bool(self.config.always_on_top))
        self._delay_unit_var = tk.StringVar(
            value=self.config.delay_unit if self.config.delay_unit in ("ms", "s") else "ms"
        )
        self._target_mode_var = tk.StringVar(
            value=self.config.target_mode
            if self.config.target_mode in ("desktop", "web_cdp")
            else "desktop"
        )
        self._cdp_port_var = tk.StringVar(value=str(self.config.cdp_port))
        self._cdp_tab_var = tk.StringVar(value="")
        self._cdp_status_var = tk.StringVar(value="ยังไม่เชื่อมต่อ")
        self._cdp_input_mode_var = tk.StringVar(
            value=_WEB_INPUT_MODE_TO_LABEL.get(
                self._cdp_backend.input_mode, _WEB_INPUT_MODE_OPTIONS[0][0]
            )
        )

        # Inspector variables
        self._insp_name_var = tk.StringVar()
        self._insp_enabled_var = tk.BooleanVar(value=True)
        self._insp_action_var = tk.StringVar()
        self._insp_x_var = tk.StringVar(value="0")
        self._insp_y_var = tk.StringVar(value="0")
        self._insp_hold_ms_var = tk.StringVar(value="200")
        self._insp_pos_jitter_var = tk.StringVar(value="0")
        self._insp_key_value_var = tk.StringVar(value="")
        self._insp_delay_var = tk.StringVar(value="500")
        self._insp_jitter_var = tk.StringVar(value="0")
        self._insp_repeat_var = tk.StringVar(value="1")

        # Loop settings variables
        self._loop_count_var = tk.StringVar(value="1")
        self._loop_infinite_var = tk.BooleanVar(value=False)
        self._loop_delay_var = tk.StringVar(value="1000")
        self._loop_jitter_var = tk.StringVar(value="0")
        self._start_delay_var = tk.StringVar(value="2.0")

        # Status & progress variables
        self._status_text_var = tk.StringVar(value="พร้อมทำงาน")
        self._progress_var = tk.StringVar(value="รอบ 0/1 | ขั้น - | เวลา 0.0s")

        # Build UI & bind traces
        self._build_ui()
        self._bind_inspector_traces()
        self._bind_loop_traces()
        self._refresh_profile_combo()
        self._load_profile_into_ui(self.profile)
        self._apply_target_mode_ui()
        self._register_idle_hotkeys()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)
        self._ui_pump_id = self.root.after(15, self._drain_ui_queue)
        if self._target_mode_var.get() == "web_cdp":
            self.root.after(200, lambda: self._refresh_cdp_tabs(silent=True))
        self._append_log(f"โหลดโปรไฟล์ '{self.profile.name}' ({len(self.profile.steps)} ขั้นตอน)")

    # ==================================================================
    # Initialization & Persistence Helpers
    # ==================================================================
    def _load_initial_profile(self) -> Profile:
        """Load the configured active profile or fall back to an available profile."""
        profiles = self.profile_manager.list_profiles()
        target = self.config.active_profile
        if target not in profiles:
            target = "Default" if "Default" in profiles else (profiles[0] if profiles else "Default")
            self.config.active_profile = target
            self._safe_save_config()
        try:
            return self.profile_manager.load_profile(target)
        except Exception:
            return self.profile_manager.create_profile("Default")

    def _safe_save_profile(self) -> None:
        """Persist the active profile to disk without crashing the UI on I/O error."""
        try:
            self.profile_manager.save_profile(self.profile)
        except OSError as exc:
            self._append_log(f"[เตือน] บันทึกโปรไฟล์ไม่สำเร็จ: {exc}")

    def _safe_save_config(self) -> None:
        """Persist application configuration to disk without crashing the UI."""
        try:
            self.profile_manager.save_config(self.config)
        except OSError as exc:
            self._append_log(f"[เตือน] บันทึกการตั้งค่าไม่สำเร็จ: {exc}")

    # ==================================================================
    # UI Construction
    # ==================================================================
    def _build_ui(self) -> None:
        """Construct the top bar, mode/web bar, bottom control/log bar, and main split layout."""
        self.root.configure(background=COLORS["bg_root"])

        self._build_top_bar()
        self._build_mode_bar()
        self._build_bottom_bar()
        self._build_main_split()

    def _build_top_bar(self) -> None:
        """Build the top profile management and global toggle bar."""
        top_bar = ttk.Frame(self.root)
        top_bar.pack(side="top", fill="x", padx=12, pady=(10, 6))

        left_group = ttk.Frame(top_bar)
        left_group.pack(side="left", fill="x", expand=True)

        ttk.Label(left_group, text="โปรไฟล์:", font=FONTS.get("heading", FONTS["body"])).pack(
            side="left", padx=(0, 6)
        )
        self.profile_combo = ttk.Combobox(
            left_group,
            textvariable=self._profile_var,
            state="readonly",
            width=22,
        )
        self.profile_combo.pack(side="left", padx=(0, 6))
        self.profile_combo.bind("<<ComboboxSelected>>", self._on_profile_selected)

        profile_buttons = [
            ("ใหม่", self._new_profile, None),
            ("เปลี่ยนชื่อ", self._rename_profile, None),
            ("คัดลอก", self._duplicate_profile, None),
            ("ลบ", self._delete_profile, "Danger.TButton"),
            ("นำเข้า", self._import_profile, None),
            ("ส่งออก", self._export_profile, None),
        ]
        for label, cmd, style_name in profile_buttons:
            kwargs = {"style": style_name} if style_name else {}
            ttk.Button(left_group, text=label, command=cmd, **kwargs).pack(
                side="left", padx=2
            )

        right_group = ttk.Frame(top_bar)
        right_group.pack(side="right")

        self._show_pins_chk = ttk.Checkbutton(
            right_group,
            text="แสดงหมุดบนจอ",
            style="Root.TCheckbutton",
            variable=self._show_pins_var,
            command=self._toggle_pins,
        )
        self._show_pins_chk.pack(side="left", padx=(0, 10))

        ttk.Button(
            right_group,
            text="ปุ่มลัด",
            command=self._open_hotkey_settings,
        ).pack(side="left", padx=(0, 10))

        ttk.Checkbutton(
            right_group,
            text="อยู่บนสุด",
            style="Root.TCheckbutton",
            variable=self._always_on_top_var,
            command=self._toggle_always_on_top,
        ).pack(side="left")

    def _build_mode_bar(self) -> None:
        """Build the target mode selector and Chrome/Edge CDP connection strip."""
        mode_card = create_card(self.root, padding=6)
        mode_card.pack(side="top", fill="x", padx=12, pady=(0, 4))

        top_row = ttk.Frame(mode_card, style="CardBody.TFrame")
        top_row.pack(side="top", fill="x")

        ttk.Label(
            top_row,
            text="โหมดเป้าหมาย:",
            style="Card.TLabel",
            font=FONTS.get("subheading", FONTS["body"]),
        ).pack(side="left", padx=(2, 10))

        ttk.Radiobutton(
            top_row,
            text="หน้าจอ Windows (Desktop)",
            value="desktop",
            variable=self._target_mode_var,
            command=self._on_target_mode_changed,
        ).pack(side="left", padx=(0, 12))

        ttk.Radiobutton(
            top_row,
            text="หน้าเว็บพื้นหลัง (Chrome/Edge CDP — ไม่แย่งเมาส์)",
            value="web_cdp",
            variable=self._target_mode_var,
            command=self._on_target_mode_changed,
        ).pack(side="left", padx=(0, 10))

        self._mode_hint_label = ttk.Label(
            top_row,
            text="",
            style="CardSecondary.TLabel",
        )
        self._mode_hint_label.pack(side="right", padx=(6, 2))

        self._web_cdp_row = ttk.Frame(mode_card, style="CardBody.TFrame")

        ttk.Label(self._web_cdp_row, text="พอร์ต:", style="Card.TLabel").pack(
            side="left", padx=(2, 4)
        )
        port_entry = ttk.Entry(self._web_cdp_row, textvariable=self._cdp_port_var, width=6)
        port_entry.pack(side="left", padx=(0, 6))
        port_entry.bind("<FocusOut>", lambda _e: self._normalize_cdp_port())

        ttk.Button(
            self._web_cdp_row,
            text="เปิด Chrome/Edge",
            style="Small.TButton",
            command=self._launch_cdp_browser,
        ).pack(side="left", padx=(0, 4))

        ttk.Button(
            self._web_cdp_row,
            text="รีเฟรชแท็บ",
            style="Small.TButton",
            command=self._refresh_cdp_tabs,
        ).pack(side="left", padx=(0, 6))

        ttk.Label(self._web_cdp_row, text="วิธีคลิก:", style="Card.TLabel").pack(
            side="left", padx=(0, 4)
        )
        self._cdp_input_mode_combo = ttk.Combobox(
            self._web_cdp_row,
            textvariable=self._cdp_input_mode_var,
            values=[label for label, _ in _WEB_INPUT_MODE_OPTIONS],
            state="readonly",
            width=18,
        )
        self._cdp_input_mode_combo.pack(side="left", padx=(0, 6))
        self._cdp_input_mode_combo.bind(
            "<<ComboboxSelected>>", self._on_cdp_input_mode_changed
        )

        ttk.Label(self._web_cdp_row, text="แท็บ:", style="Card.TLabel").pack(
            side="left", padx=(0, 4)
        )
        self._cdp_tab_combo = ttk.Combobox(
            self._web_cdp_row,
            textvariable=self._cdp_tab_var,
            state="readonly",
            width=24,
        )
        self._cdp_tab_combo.pack(side="left", padx=(0, 6), fill="x", expand=True)

        self._cdp_connect_btn = ttk.Button(
            self._web_cdp_row,
            text="เชื่อมต่อ",
            style="Accent.TButton",
            command=self._toggle_cdp_connection,
        )
        self._cdp_connect_btn.pack(side="left", padx=(0, 8))

        self._cdp_status_label = tk.Label(
            self._web_cdp_row,
            textvariable=self._cdp_status_var,
            bg=COLORS["bg_card"],
            fg=COLORS["text_muted"],
            font=FONTS.get("small_bold", FONTS["body"]),
        )
        self._cdp_status_label.pack(side="left", padx=(0, 2))

    def _build_main_split(self) -> None:
        """Build the two-column workspace: step table on left, inspector + loop on right."""
        main_frame = ttk.Frame(self.root)
        main_frame.pack(side="top", fill="both", expand=True, padx=12, pady=4)
        main_frame.columnconfigure(0, weight=3, minsize=560)
        main_frame.columnconfigure(1, weight=2, minsize=360)
        main_frame.rowconfigure(0, weight=1)

        # ---- Left Column: Steps List & Toolbar ----
        left_card = create_card(main_frame, title="รายการขั้นตอน (Steps)")
        left_card.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        toolbar_row1 = ttk.Frame(left_card, style="CardBody.TFrame")
        toolbar_row1.pack(side="top", fill="x", padx=4, pady=(2, 3))

        self._pick_single_btn = ttk.Button(
            toolbar_row1,
            text="+ เลือก 1 จุด",
            style="Accent.TButton",
            command=lambda: self._open_screen_picker("single"),
        )
        self._pick_single_btn.pack(side="left", padx=(0, 4))
        self._pick_multi_btn = ttk.Button(
            toolbar_row1,
            text="+ เลือกหลายจุด",
            style="Accent.TButton",
            command=lambda: self._open_screen_picker("multi"),
        )
        self._pick_multi_btn.pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar_row1,
            text="+ เพิ่มขั้น",
            style="Small.TButton",
            command=self._add_blank_step,
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar_row1,
            text="แก้หลายขั้น",
            style="Small.TButton",
            command=self._bulk_edit_steps,
        ).pack(side="left", padx=(0, 4))

        toolbar_row2 = ttk.Frame(left_card, style="CardBody.TFrame")
        toolbar_row2.pack(side="top", fill="x", padx=4, pady=(2, 6))

        ttk.Button(
            toolbar_row2, text="คัดลอก", style="Small.TButton", command=self._duplicate_selected_steps
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar_row2, text="ขึ้น", style="Small.TButton", command=lambda: self._move_selected_steps(-1)
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar_row2, text="ลง", style="Small.TButton", command=lambda: self._move_selected_steps(1)
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar_row2, text="เปิด/ปิด", style="Small.TButton", command=self._toggle_selected_enabled
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar_row2,
            text="ลบ",
            style="Danger.TButton",
            command=self._delete_selected_steps,
        ).pack(side="left", padx=(0, 4))
        ttk.Button(
            toolbar_row2,
            text="ทดสอบขั้นนี้",
            style="Small.TButton",
            command=self._test_selected_step,
        ).pack(side="right")

        tree_container = ttk.Frame(left_card, style="CardBody.TFrame")
        tree_container.pack(side="top", fill="both", expand=True, padx=6, pady=(0, 6))
        tree_container.rowconfigure(0, weight=1)
        tree_container.columnconfigure(0, weight=1)

        self.step_tree = ttk.Treeview(
            tree_container,
            columns=_TREE_COLUMNS,
            show="headings",
            selectmode="extended",
            height=8,
        )
        headings: list[tuple[str, str, int, str]] = [
            ("index", "#", 38, "center"),
            ("enabled", "เปิด", 44, "center"),
            ("name", "ชื่อ/โน้ต", 140, "w"),
            ("action", "ประเภท", 105, "w"),
            ("target", "พิกัด/ค่า", 145, "w"),
            ("delay", "ดีเลย์", 74, "e"),
            ("jitter", "สุ่ม (±)", 68, "e"),
            ("repeat", "ซ้ำ", 46, "center"),
        ]
        for col_id, title, width, anchor in headings:
            self.step_tree.heading(col_id, text=title)
            self.step_tree.column(
                col_id,
                width=width,
                minwidth=min(width, 36),
                anchor=anchor,  # type: ignore[arg-type]
                stretch=(col_id in ("name", "target")),
            )

        self.step_tree.tag_configure(
            "active",
            background=COLORS.get("row_active", "#1E3A5F"),
            foreground=COLORS.get("text_primary", "#F8FAFC"),
        )
        self.step_tree.tag_configure(
            "disabled",
            foreground=COLORS.get("row_disabled", COLORS.get("text_muted", "#64748B")),
        )

        y_scroll = ttk.Scrollbar(tree_container, orient="vertical", command=self.step_tree.yview)
        x_scroll = ttk.Scrollbar(tree_container, orient="horizontal", command=self.step_tree.xview)
        self.step_tree.configure(yscrollcommand=y_scroll.set, xscrollcommand=x_scroll.set)

        self.step_tree.grid(row=0, column=0, sticky="nsew")
        y_scroll.grid(row=0, column=1, sticky="ns")
        x_scroll.grid(row=1, column=0, sticky="ew")

        self.step_tree.bind("<<TreeviewSelect>>", self._on_tree_select)
        self.step_tree.bind("<Double-1>", self._on_tree_double_click)
        self.step_tree.bind("<Delete>", lambda _e: self._delete_selected_steps())
        self.step_tree.bind("<Control-d>", lambda _e: self._duplicate_selected_steps())
        self.step_tree.bind("<Control-D>", lambda _e: self._duplicate_selected_steps())

        # ---- Right Column: Step Inspector + Loop Settings ----
        right_col = ttk.Frame(main_frame)
        right_col.grid(row=0, column=1, sticky="nsew")
        right_col.columnconfigure(0, weight=1)
        right_col.rowconfigure(0, weight=1)

        self._build_inspector_card(right_col)
        self._build_loop_card(right_col)

    def _build_inspector_card(self, parent: ttk.Frame) -> None:
        """Build the live Step Inspector card on the top-right."""
        card = create_card(parent, title="รายละเอียดขั้นตอน (Step Inspector)")
        card.grid(row=0, column=0, sticky="nsew", pady=(0, 8))
        card.columnconfigure(1, weight=1)

        self._inspector_empty_label = ttk.Label(
            card,
            text="เลือกขั้นตอนจากรายการทางซ้ายเพื่อแก้ไขรายละเอียด",
            style="CardSecondary.TLabel",
        )
        self._inspector_body = ttk.Frame(card, style="CardBody.TFrame")
        self._inspector_body.pack(fill="both", expand=True, padx=4, pady=4)
        self._inspector_body.columnconfigure(1, weight=1)

        row = 0
        ttk.Label(self._inspector_body, text="ชื่อ/โน้ต:", style="Card.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, 8), pady=3
        )
        self._insp_name_entry = ttk.Entry(self._inspector_body, textvariable=self._insp_name_var)
        self._insp_name_entry.grid(row=row, column=1, sticky="ew", pady=3)

        row += 1
        ttk.Label(self._inspector_body, text="สถานะ:", style="Card.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, 8), pady=3
        )
        ttk.Checkbutton(
            self._inspector_body,
            text="เปิดใช้งานขั้นตอนนี้",
            variable=self._insp_enabled_var,
        ).grid(row=row, column=1, sticky="w", pady=3)

        row += 1
        ttk.Label(self._inspector_body, text="ประเภท:", style="Card.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, 8), pady=3
        )
        action_labels = [ActionType.label_th(action) for action in ActionType]
        self._insp_action_combo = ttk.Combobox(
            self._inspector_body,
            textvariable=self._insp_action_var,
            values=action_labels,
            state="readonly",
        )
        self._insp_action_combo.grid(row=row, column=1, sticky="ew", pady=3)

        # Dynamic action-specific container
        row += 1
        self._dynamic_fields_frame = ttk.Frame(self._inspector_body, style="CardBody.TFrame")
        self._dynamic_fields_frame.grid(row=row, column=0, columnspan=2, sticky="ew", pady=(4, 4))
        self._dynamic_fields_frame.columnconfigure(1, weight=1)

        # Timing & repeat section
        row += 1
        ttk.Separator(self._inspector_body, orient="horizontal").grid(
            row=row, column=0, columnspan=2, sticky="ew", pady=6
        )

        row += 1
        ttk.Label(self._inspector_body, text="ดีเลย์:", style="Card.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, 8), pady=3
        )
        delay_row = ttk.Frame(self._inspector_body, style="CardBody.TFrame")
        delay_row.grid(row=row, column=1, sticky="ew", pady=3)
        self._insp_delay_entry = ttk.Entry(delay_row, textvariable=self._insp_delay_var, width=10)
        self._insp_delay_entry.pack(side="left", padx=(0, 6))
        self._insp_delay_entry.bind("<FocusOut>", lambda _e: self._normalize_inspector_inputs())
        self._unit_toggle_btn = ttk.Button(
            delay_row,
            text="หน่วย: ms",
            style="Small.TButton",
            width=10,
            command=self._toggle_delay_unit,
        )
        self._unit_toggle_btn.pack(side="left")

        row += 1
        ttk.Label(self._inspector_body, text="สุ่มดีเลย์ (±ms):", style="Card.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, 8), pady=3
        )
        self._insp_jitter_entry = ttk.Entry(
            self._inspector_body, textvariable=self._insp_jitter_var, width=10
        )
        self._insp_jitter_entry.grid(row=row, column=1, sticky="w", pady=3)
        self._insp_jitter_entry.bind("<FocusOut>", lambda _e: self._normalize_inspector_inputs())

        row += 1
        ttk.Label(self._inspector_body, text="ทำซ้ำ (ครั้ง):", style="Card.TLabel").grid(
            row=row, column=0, sticky="w", padx=(0, 8), pady=3
        )
        self._insp_repeat_entry = ttk.Entry(
            self._inspector_body, textvariable=self._insp_repeat_var, width=10
        )
        self._insp_repeat_entry.grid(row=row, column=1, sticky="w", pady=3)
        self._insp_repeat_entry.bind("<FocusOut>", lambda _e: self._normalize_inspector_inputs())

    def _rebuild_dynamic_inspector_fields(self, action: ActionType) -> None:
        """Render action-specific fields (mouse coords, keyboard text, or wait info)."""
        for child in self._dynamic_fields_frame.winfo_children():
            child.destroy()

        if action.is_mouse:
            ttk.Label(self._dynamic_fields_frame, text="พิกัด (X, Y):", style="Card.TLabel").grid(
                row=0, column=0, sticky="w", padx=(0, 8), pady=3
            )
            coords_row = ttk.Frame(self._dynamic_fields_frame, style="CardBody.TFrame")
            coords_row.grid(row=0, column=1, sticky="ew", pady=3)
            ttk.Label(coords_row, text="X:", style="Card.TLabel").pack(side="left")
            x_entry = ttk.Entry(coords_row, textvariable=self._insp_x_var, width=7)
            x_entry.pack(side="left", padx=(2, 8))
            x_entry.bind("<FocusOut>", lambda _e: self._normalize_inspector_inputs())

            ttk.Label(coords_row, text="Y:", style="Card.TLabel").pack(side="left")
            y_entry = ttk.Entry(coords_row, textvariable=self._insp_y_var, width=7)
            y_entry.pack(side="left", padx=(2, 8))
            y_entry.bind("<FocusOut>", lambda _e: self._normalize_inspector_inputs())

            ttk.Button(
                coords_row,
                text="เลือกจุดใหม่",
                style="Small.TButton",
                command=self._repick_selected_step,
            ).pack(side="left")

            ttk.Label(self._dynamic_fields_frame, text="สุ่มพิกัด (±px):", style="Card.TLabel").grid(
                row=1, column=0, sticky="w", padx=(0, 8), pady=3
            )
            pos_jitter_entry = ttk.Entry(
                self._dynamic_fields_frame, textvariable=self._insp_pos_jitter_var, width=10
            )
            pos_jitter_entry.grid(row=1, column=1, sticky="w", pady=3)
            pos_jitter_entry.bind("<FocusOut>", lambda _e: self._normalize_inspector_inputs())

            if action == ActionType.HOLD_LEFT:
                ttk.Label(self._dynamic_fields_frame, text="กดค้าง (ms):", style="Card.TLabel").grid(
                    row=2, column=0, sticky="w", padx=(0, 8), pady=3
                )
                hold_entry = ttk.Entry(
                    self._dynamic_fields_frame, textvariable=self._insp_hold_ms_var, width=10
                )
                hold_entry.grid(row=2, column=1, sticky="w", pady=3)
                hold_entry.bind("<FocusOut>", lambda _e: self._normalize_inspector_inputs())

        elif action in (ActionType.KEY_PRESS, ActionType.TYPE_TEXT):
            field_label = "ปุ่ม / คีย์ลัด:" if action == ActionType.KEY_PRESS else "ข้อความที่พิมพ์:"
            hint_text = (
                "ตัวอย่าง: space, enter, f1, ctrl+c, alt+tab"
                if action == ActionType.KEY_PRESS
                else "รองรับข้อความภาษาไทย/อังกฤษ และขึ้นบรรทัดใหม่"
            )
            ttk.Label(self._dynamic_fields_frame, text=field_label, style="Card.TLabel").grid(
                row=0, column=0, sticky="w", padx=(0, 8), pady=3
            )
            ttk.Entry(
                self._dynamic_fields_frame, textvariable=self._insp_key_value_var
            ).grid(row=0, column=1, sticky="ew", pady=3)
            ttk.Label(
                self._dynamic_fields_frame,
                text=hint_text,
                style="CardSecondary.TLabel",
            ).grid(row=1, column=0, columnspan=2, sticky="w", pady=(0, 2))

        else:  # ActionType.WAIT
            ttk.Label(
                self._dynamic_fields_frame,
                text="ขั้นตอนนี้จะรอเวลาตามค่าดีเลย์ที่กำหนด โดยไม่ส่งคำสั่งเมาส์/คีย์บอร์ด",
                style="CardSecondary.TLabel",
                wraplength=300,
            ).grid(row=0, column=0, columnspan=2, sticky="w", pady=4)

    def _build_loop_card(self, parent: ttk.Frame) -> None:
        """Build the Loop Settings card on the bottom-right."""
        card = create_card(parent, title="ตั้งค่าการวนรอบ (Loop Settings)")
        card.grid(row=1, column=0, sticky="ew")

        body = ttk.Frame(card, style="CardBody.TFrame")
        body.pack(fill="x", padx=4, pady=4)
        body.columnconfigure(1, weight=1)

        ttk.Label(body, text="จำนวนรอบ:", style="Card.TLabel").grid(
            row=0, column=0, sticky="w", padx=(0, 8), pady=3
        )
        loop_row = ttk.Frame(body, style="CardBody.TFrame")
        loop_row.grid(row=0, column=1, sticky="ew", pady=3)
        self._loop_count_entry = ttk.Entry(loop_row, textvariable=self._loop_count_var, width=10)
        self._loop_count_entry.pack(side="left", padx=(0, 8))
        self._loop_count_entry.bind("<FocusOut>", lambda _e: self._normalize_loop_inputs())

        ttk.Checkbutton(
            loop_row,
            text="วนไม่จำกัด",
            variable=self._loop_infinite_var,
            command=self._on_infinite_toggled,
        ).pack(side="left")

        ttk.Label(body, text="ดีเลย์ระหว่างรอบ (ms):", style="Card.TLabel").grid(
            row=1, column=0, sticky="w", padx=(0, 8), pady=3
        )
        loop_delay_entry = ttk.Entry(body, textvariable=self._loop_delay_var, width=10)
        loop_delay_entry.grid(row=1, column=1, sticky="w", pady=3)
        loop_delay_entry.bind("<FocusOut>", lambda _e: self._normalize_loop_inputs())

        ttk.Label(body, text="สุ่มดีเลย์รอบ (±ms):", style="Card.TLabel").grid(
            row=2, column=0, sticky="w", padx=(0, 8), pady=3
        )
        loop_jitter_entry = ttk.Entry(body, textvariable=self._loop_jitter_var, width=10)
        loop_jitter_entry.grid(row=2, column=1, sticky="w", pady=3)
        loop_jitter_entry.bind("<FocusOut>", lambda _e: self._normalize_loop_inputs())

        ttk.Label(body, text="นับถอยหลังก่อนเริ่ม (วิ):", style="Card.TLabel").grid(
            row=3, column=0, sticky="w", padx=(0, 8), pady=3
        )
        start_delay_entry = ttk.Entry(body, textvariable=self._start_delay_var, width=10)
        start_delay_entry.grid(row=3, column=1, sticky="w", pady=3)
        start_delay_entry.bind("<FocusOut>", lambda _e: self._normalize_loop_inputs())

    def _build_bottom_bar(self) -> None:
        """Build execution buttons, status/progress indicators, and scrollable activity log."""
        bottom = ttk.Frame(self.root)
        bottom.pack(side="bottom", fill="x", padx=12, pady=(4, 10))

        ctrl_row = ttk.Frame(bottom)
        ctrl_row.pack(side="top", fill="x", pady=(0, 6))

        self._start_btn = ttk.Button(
            ctrl_row,
            text=f"▶ เริ่มทำงาน ({self.config.hotkeys.start_stop})",
            style="Success.TButton",
            command=self._start_execution,
        )
        self._start_btn.pack(side="left", padx=(0, 6))

        self._pause_btn = ttk.Button(
            ctrl_row,
            text=f"⏸ พัก/ทำต่อ ({self.config.hotkeys.pause_resume})",
            command=self._toggle_pause,
            state="disabled",
        )
        self._pause_btn.pack(side="left", padx=(0, 6))

        self._emergency_btn = ttk.Button(
            ctrl_row,
            text=f"■ หยุดฉุกเฉิน ({self.config.hotkeys.emergency_stop})",
            style="Danger.TButton",
            command=lambda: self._stop_execution(emergency=True),
            state="disabled",
        )
        self._emergency_btn.pack(side="left", padx=(0, 14))

        self._status_badge = tk.Label(
            ctrl_row,
            textvariable=self._status_text_var,
            font=FONTS.get("heading", FONTS["body"]),
            bg=COLORS.get("bg_surface", "#1E293B"),
            fg=COLORS.get("text_secondary", "#94A3B8"),
            padx=10,
            pady=3,
            relief="flat",
        )
        self._status_badge.pack(side="left", padx=(0, 10))

        ttk.Label(
            ctrl_row,
            textvariable=self._progress_var,
            font=FONTS.get("mono", FONTS["body"]),
        ).pack(side="left", fill="x", expand=True)

        ttk.Button(ctrl_row, text="ล้างบันทึก", command=self._clear_log).pack(side="right")

        log_card = create_card(bottom, title="บันทึกการทำงาน (Activity Log)")
        log_card.pack(side="top", fill="x")

        log_inner = ttk.Frame(log_card, style="CardBody.TFrame")
        log_inner.pack(fill="both", expand=True, padx=4, pady=2)
        log_inner.columnconfigure(0, weight=1)
        log_inner.rowconfigure(0, weight=1)

        self._log_text = tk.Text(
            log_inner,
            height=4,
            wrap="word",
            state="disabled",
            bg=COLORS.get("bg_input", "#0F172A"),
            fg=COLORS.get("text_primary", "#F1F5F9"),
            insertbackground=COLORS.get("text_primary", "#F1F5F9"),
            font=FONTS.get("mono", FONTS["body"]),
            relief="flat",
            borderwidth=0,
            padx=6,
            pady=4,
        )
        log_scroll = ttk.Scrollbar(log_inner, orient="vertical", command=self._log_text.yview)
        self._log_text.configure(yscrollcommand=log_scroll.set)
        self._log_text.grid(row=0, column=0, sticky="nsew")
        log_scroll.grid(row=0, column=1, sticky="ns")

    # ==================================================================
    # Variable Traces & Live Inspector / Loop Sync
    # ==================================================================
    def _bind_inspector_traces(self) -> None:
        """Attach write traces to Step Inspector variables for instant live editing."""
        for var in (
            self._insp_name_var,
            self._insp_enabled_var,
            self._insp_x_var,
            self._insp_y_var,
            self._insp_hold_ms_var,
            self._insp_pos_jitter_var,
            self._insp_key_value_var,
            self._insp_delay_var,
            self._insp_jitter_var,
            self._insp_repeat_var,
        ):
            var.trace_add("write", self._on_inspector_changed)

        self._insp_action_var.trace_add("write", self._on_inspector_action_changed)

    def _bind_loop_traces(self) -> None:
        """Attach write traces to Loop Settings variables for instant live editing."""
        for var in (
            self._loop_count_var,
            self._loop_delay_var,
            self._loop_jitter_var,
            self._start_delay_var,
        ):
            var.trace_add("write", self._on_loop_changed)

    def _get_step_by_id(self, step_id: str | None) -> ClickStep | None:
        """Find a ClickStep in the active profile by its unique id."""
        if not step_id:
            return None
        for step in self.profile.steps:
            if step.id == step_id:
                return step
        return None

    def _on_inspector_action_changed(self, *_args: object) -> None:
        """Handle action type change from the inspector combobox."""
        if self._syncing_inspector:
            return
        step = self._get_step_by_id(self._selected_step_id)
        if step is None:
            return
        try:
            new_action = ActionType.from_label_th(self._insp_action_var.get())
        except ValueError:
            return
        if step.action != new_action:
            step.action = new_action
            self._rebuild_dynamic_inspector_fields(new_action)
            self._refresh_tree_row(step)
            self._refresh_pins_if_visible()
            self._safe_save_profile()

    def _on_inspector_changed(self, *_args: object) -> None:
        """Apply live inspector field edits to the currently selected ClickStep."""
        if self._syncing_inspector:
            return
        step = self._get_step_by_id(self._selected_step_id)
        if step is None:
            return

        step.name = self._insp_name_var.get()
        step.enabled = bool(self._insp_enabled_var.get())
        step.key_value = self._insp_key_value_var.get()

        x_val = self._parse_int(self._insp_x_var.get())
        if x_val is not None:
            step.x = x_val

        y_val = self._parse_int(self._insp_y_var.get())
        if y_val is not None:
            step.y = y_val

        hold_val = self._parse_int(self._insp_hold_ms_var.get(), minimum=0)
        if hold_val is not None:
            step.hold_ms = hold_val

        pos_jitter_val = self._parse_int(self._insp_pos_jitter_var.get(), minimum=0)
        if pos_jitter_val is not None:
            step.pos_jitter_px = pos_jitter_val

        delay_val = self._parse_delay_to_ms(self._insp_delay_var.get())
        if delay_val is not None:
            step.delay_ms = delay_val

        jitter_val = self._parse_int(self._insp_jitter_var.get(), minimum=0)
        if jitter_val is not None:
            step.jitter_ms = jitter_val

        repeat_val = self._parse_int(self._insp_repeat_var.get(), minimum=1)
        if repeat_val is not None:
            step.repeat_count = repeat_val

        self._refresh_tree_row(step)
        self._refresh_pins_if_visible()
        self._safe_save_profile()

    def _normalize_inspector_inputs(self) -> None:
        """Normalize any empty or malformed numeric entries in the inspector back to valid step values."""
        step = self._get_step_by_id(self._selected_step_id)
        if step is None:
            return
        self._populate_inspector(step)

    def _on_loop_changed(self, *_args: object) -> None:
        """Apply live Loop Settings edits to the active profile."""
        if self._syncing_loop:
            return
        lc = self.profile.loop_config

        if self._loop_infinite_var.get():
            lc.loop_count = 0
        else:
            count_val = self._parse_int(self._loop_count_var.get(), minimum=1)
            if count_val is not None:
                lc.loop_count = count_val
                self._last_positive_loop_count = count_val

        loop_delay = self._parse_int(self._loop_delay_var.get(), minimum=0)
        if loop_delay is not None:
            lc.loop_delay_ms = loop_delay

        loop_jitter = self._parse_int(self._loop_jitter_var.get(), minimum=0)
        if loop_jitter is not None:
            lc.loop_jitter_ms = loop_jitter

        start_delay = self._parse_float(self._start_delay_var.get(), minimum=0.0)
        if start_delay is not None:
            lc.start_delay_s = start_delay

        self._update_idle_progress_label()
        self._safe_save_profile()

    def _normalize_loop_inputs(self) -> None:
        """Normalize empty or malformed Loop Settings entries back to valid values."""
        self._populate_loop_settings(self.profile.loop_config)

    def _on_infinite_toggled(self) -> None:
        """Toggle between finite loop_count and infinite (loop_count == 0)."""
        if self._syncing_loop:
            return
        if self._loop_infinite_var.get():
            if self.profile.loop_config.loop_count > 0:
                self._last_positive_loop_count = self.profile.loop_config.loop_count
            self.profile.loop_config.loop_count = 0
            self._syncing_loop = True
            try:
                self._loop_count_var.set("0")
                self._loop_count_entry.configure(state="disabled")
            finally:
                self._syncing_loop = False
        else:
            restored = max(1, self._last_positive_loop_count)
            self.profile.loop_config.loop_count = restored
            self._syncing_loop = True
            try:
                self._loop_count_entry.configure(state="normal")
                self._loop_count_var.set(str(restored))
            finally:
                self._syncing_loop = False

        self._update_idle_progress_label()
        self._safe_save_profile()

    # ==================================================================
    # Numeric Formatting / Parsing Helpers
    # ==================================================================
    @staticmethod
    def _parse_int(raw: str, minimum: int | None = None) -> int | None:
        """Parse an integer string, optionally enforcing a lower bound."""
        text = raw.strip()
        if not text or text == "-":
            return None
        try:
            val = int(text)
        except ValueError:
            return None
        if minimum is not None and val < minimum:
            return minimum
        return val

    @staticmethod
    def _parse_float(raw: str, minimum: float | None = None) -> float | None:
        """Parse a float string, optionally enforcing a lower bound."""
        text = raw.strip()
        if not text or text in ("-", "."):
            return None
        try:
            val = float(text)
        except ValueError:
            return None
        if minimum is not None and val < minimum:
            return minimum
        return val

    def _parse_delay_to_ms(self, raw: str) -> int | None:
        """Convert inspector delay text (ms or s based on current unit) into integer ms."""
        if self._delay_unit_var.get() == "s":
            sec = self._parse_float(raw, minimum=0.0)
            if sec is None:
                return None
            return max(0, int(round(sec * 1000.0)))
        return self._parse_int(raw, minimum=0)

    def _format_delay_for_inspector(self, delay_ms: int) -> str:
        """Format delay_ms for the inspector entry according to the active unit."""
        if self._delay_unit_var.get() == "s":
            sec = delay_ms / 1000.0
            return f"{sec:.3f}".rstrip("0").rstrip(".") or "0"
        return str(delay_ms)

    def _format_delay_for_tree(self, delay_ms: int) -> str:
        """Format delay_ms for the Treeview delay column."""
        if self._delay_unit_var.get() == "s":
            return f"{delay_ms / 1000.0:.2f} s"
        return f"{delay_ms} ms"

    def _toggle_delay_unit(self) -> None:
        """Switch delay display unit between 'ms' and 's' and persist the preference."""
        new_unit = "s" if self._delay_unit_var.get() == "ms" else "ms"
        self._delay_unit_var.set(new_unit)
        self.config.delay_unit = new_unit
        self._unit_toggle_btn.configure(text=f"หน่วย: {new_unit}")
        self._safe_save_config()

        step = self._get_step_by_id(self._selected_step_id)
        if step is not None:
            self._syncing_inspector = True
            try:
                self._insp_delay_var.set(self._format_delay_for_inspector(step.delay_ms))
            finally:
                self._syncing_inspector = False
        self._refresh_tree(preserve_selection=True)

    # ==================================================================
    # Treeview & Inspector Rendering
    # ==================================================================
    def _step_row_values(self, idx: int, step: ClickStep) -> tuple[str, ...]:
        """Build display values for a single row in the steps Treeview."""
        enabled_mark = "✓" if step.enabled else "✗"
        action_label = ActionType.label_th(step.action)
        if step.action.is_mouse:
            target = f"({step.x}, {step.y})"
            if step.action == ActionType.HOLD_LEFT:
                target += f" [{step.hold_ms}ms]"
            if step.pos_jitter_px > 0:
                target += f" ±{step.pos_jitter_px}px"
        elif step.action in (ActionType.KEY_PRESS, ActionType.TYPE_TEXT):
            val = step.key_value or "-"
            if len(val) > 22:
                val = val[:19] + "..."
            target = val
        else:
            target = "รอเวลา"

        delay_str = self._format_delay_for_tree(step.delay_ms)
        jitter_str = f"±{step.jitter_ms} ms" if step.jitter_ms > 0 else "-"
        repeat_str = f"{step.repeat_count}x"
        return (
            str(idx + 1),
            enabled_mark,
            step.name or "-",
            action_label,
            target,
            delay_str,
            jitter_str,
            repeat_str,
        )

    def _row_tags_for_step(self, step: ClickStep) -> tuple[str, ...]:
        """Compute Treeview tags for a step based on active execution and enabled state."""
        tags: list[str] = []
        if step.id == self._active_step_id:
            tags.append("active")
        if not step.enabled:
            tags.append("disabled")
        return tuple(tags)

    def _refresh_tree(self, preserve_selection: bool = True) -> None:
        """Rebuild the steps Treeview from self.profile.steps."""
        selected_ids = list(self.step_tree.selection()) if preserve_selection else []
        for iid in self.step_tree.get_children():
            self.step_tree.delete(iid)

        for idx, step in enumerate(self.profile.steps):
            self.step_tree.insert(
                "",
                "end",
                iid=step.id,
                values=self._step_row_values(idx, step),
                tags=self._row_tags_for_step(step),
            )

        existing_ids = [sid for sid in selected_ids if self.step_tree.exists(sid)]
        if existing_ids:
            self.step_tree.selection_set(existing_ids)
            self._selected_step_id = existing_ids[0]
        elif self.profile.steps:
            first_id = self.profile.steps[0].id
            self.step_tree.selection_set([first_id])
            self._selected_step_id = first_id
        else:
            self._selected_step_id = None

        self._sync_inspector_to_selection()
        self._refresh_pins_if_visible()

    def _refresh_tree_row(self, step: ClickStep) -> None:
        """Update a single Treeview row in place without resetting scroll or selection."""
        if not self.step_tree.exists(step.id):
            return
        try:
            idx = self.profile.steps.index(step)
        except ValueError:
            return
        self.step_tree.item(
            step.id,
            values=self._step_row_values(idx, step),
            tags=self._row_tags_for_step(step),
        )

    def _sync_inspector_to_selection(self) -> None:
        """Populate or disable the Step Inspector based on current Treeview selection."""
        selected = self.step_tree.selection()
        target_id = selected[0] if selected else None
        self._selected_step_id = target_id
        step = self._get_step_by_id(target_id)
        if step is None:
            self._set_inspector_visible(False)
            return
        self._set_inspector_visible(True)
        self._populate_inspector(step)

    def _set_inspector_visible(self, has_selection: bool) -> None:
        """Toggle between the empty-selection prompt and the live inspector form."""
        if has_selection:
            self._inspector_empty_label.pack_forget()
            if not self._inspector_body.winfo_ismapped():
                self._inspector_body.pack(fill="both", expand=True, padx=8, pady=6)
        else:
            self._inspector_body.pack_forget()
            if not self._inspector_empty_label.winfo_ismapped():
                self._inspector_empty_label.pack(padx=12, pady=24)

    def _populate_inspector(self, step: ClickStep) -> None:
        """Load a ClickStep's fields into the Step Inspector widgets."""
        self._syncing_inspector = True
        try:
            self._insp_name_var.set(step.name)
            self._insp_enabled_var.set(bool(step.enabled))
            self._insp_action_var.set(ActionType.label_th(step.action))
            self._insp_x_var.set(str(step.x))
            self._insp_y_var.set(str(step.y))
            self._insp_hold_ms_var.set(str(step.hold_ms))
            self._insp_pos_jitter_var.set(str(step.pos_jitter_px))
            self._insp_key_value_var.set(step.key_value)
            self._insp_delay_var.set(self._format_delay_for_inspector(step.delay_ms))
            self._insp_jitter_var.set(str(step.jitter_ms))
            self._insp_repeat_var.set(str(step.repeat_count))
            self._unit_toggle_btn.configure(text=f"หน่วย: {self._delay_unit_var.get()}")
            self._rebuild_dynamic_inspector_fields(step.action)
        finally:
            self._syncing_inspector = False

    def _populate_loop_settings(self, lc: LoopConfig) -> None:
        """Load a LoopConfig into the Loop Settings widgets."""
        self._syncing_loop = True
        try:
            is_inf = lc.loop_count == 0
            self._loop_infinite_var.set(is_inf)
            if not is_inf:
                self._last_positive_loop_count = lc.loop_count
            self._loop_count_var.set(str(lc.loop_count))
            self._loop_count_entry.configure(state="disabled" if is_inf else "normal")
            self._loop_delay_var.set(str(lc.loop_delay_ms))
            self._loop_jitter_var.set(str(lc.loop_jitter_ms))
            self._start_delay_var.set(str(lc.start_delay_s))
        finally:
            self._syncing_loop = False
        self._update_idle_progress_label()

    def _on_tree_select(self, _event: tk.Event) -> None:
        """Update the Step Inspector whenever Treeview selection changes."""
        self._sync_inspector_to_selection()

    def _on_tree_double_click(self, event: tk.Event) -> None:
        """Toggle enabled state when double-clicking a row in the Treeview."""
        iid = self.step_tree.identify_row(event.y)
        if not iid:
            return
        step = self._get_step_by_id(iid)
        if step is None:
            return
        step.enabled = not step.enabled
        self._refresh_tree_row(step)
        if step.id == self._selected_step_id:
            self._populate_inspector(step)
        self._refresh_pins_if_visible()
        self._safe_save_profile()

    # ==================================================================
    # Step Actions (Add, Pick, Bulk Edit, Reorder, Delete, Test)
    # ==================================================================
    def _selected_steps_in_order(self) -> list[ClickStep]:
        """Return currently selected ClickStep objects ordered by their position in the profile."""
        selected_set = set(self.step_tree.selection())
        return [s for s in self.profile.steps if s.id in selected_set]

    def _add_blank_step(self) -> None:
        """Append a new default ClickStep and select it."""
        new_step = ClickStep(
            name=f"ขั้นที่ {len(self.profile.steps) + 1}",
            action=ActionType.LEFT_CLICK,
            delay_ms=500,
        )
        self.profile.steps.append(new_step)
        self._refresh_tree(preserve_selection=False)
        self.step_tree.selection_set([new_step.id])
        self.step_tree.see(new_step.id)
        self._sync_inspector_to_selection()
        self._safe_save_profile()
        self._append_log("เพิ่มขั้นตอนใหม่")

    def _duplicate_selected_steps(self) -> None:
        """Clone selected steps right after the last selected item."""
        selected = self._selected_steps_in_order()
        if not selected:
            return
        last_idx = max(self.profile.steps.index(s) for s in selected)
        clones = [s.clone() for s in selected]
        for clone in clones:
            if clone.name:
                clone.name = f"{clone.name} (คัดลอก)"
        for offset, clone in enumerate(clones, start=1):
            self.profile.steps.insert(last_idx + offset, clone)

        self._refresh_tree(preserve_selection=False)
        clone_ids = [c.id for c in clones]
        self.step_tree.selection_set(clone_ids)
        self.step_tree.see(clone_ids[-1])
        self._sync_inspector_to_selection()
        self._safe_save_profile()
        self._append_log(f"คัดลอก {len(clones)} ขั้นตอน")

    def _move_selected_steps(self, direction: int) -> None:
        """Move selected steps up (-1) or down (+1) while preserving relative order."""
        selected_set = set(self.step_tree.selection())
        if not selected_set:
            return
        steps = self.profile.steps
        if direction < 0:
            for idx in range(1, len(steps)):
                if steps[idx].id in selected_set and steps[idx - 1].id not in selected_set:
                    steps[idx - 1], steps[idx] = steps[idx], steps[idx - 1]
        elif direction > 0:
            for idx in range(len(steps) - 2, -1, -1):
                if steps[idx].id in selected_set and steps[idx + 1].id not in selected_set:
                    steps[idx + 1], steps[idx] = steps[idx], steps[idx + 1]

        self._refresh_tree(preserve_selection=True)
        self._safe_save_profile()

    def _toggle_selected_enabled(self) -> None:
        """Toggle enabled state for all selected steps."""
        selected = self._selected_steps_in_order()
        if not selected:
            return
        target_state = not all(s.enabled for s in selected)
        for step in selected:
            step.enabled = target_state
            self._refresh_tree_row(step)
        self._sync_inspector_to_selection()
        self._refresh_pins_if_visible()
        self._safe_save_profile()

    def _delete_selected_steps(self) -> None:
        """Remove all selected steps from the active profile."""
        selected_ids = set(self.step_tree.selection())
        if not selected_ids:
            return
        indices = [i for i, s in enumerate(self.profile.steps) if s.id in selected_ids]
        first_removed_idx = min(indices) if indices else 0
        self.profile.steps = [s for s in self.profile.steps if s.id not in selected_ids]

        self._refresh_tree(preserve_selection=False)
        if self.profile.steps:
            next_idx = min(first_removed_idx, len(self.profile.steps) - 1)
            next_id = self.profile.steps[next_idx].id
            self.step_tree.selection_set([next_id])
            self._sync_inspector_to_selection()
        self._safe_save_profile()
        self._append_log(f"ลบ {len(selected_ids)} ขั้นตอน")

    def _bulk_edit_steps(self) -> None:
        """Open BulkEditDialog for selected steps (or all steps when 0 or 1 selected)."""
        if not self.profile.steps:
            messagebox.showinfo("แจ้งเตือน", "ยังไม่มีขั้นตอนให้แก้ไข", parent=self.root)
            return

        selected = self._selected_steps_in_order()
        if len(selected) >= 2:
            targets = selected
            scope_desc = f"{len(targets)} ขั้นตอนที่เลือก"
        else:
            targets = list(self.profile.steps)
            scope_desc = f"ทั้งหมด {len(targets)} ขั้นตอน"

        dlg = BulkEditDialog(
            self.root,
            step_count=len(targets),
            delay_unit=self._delay_unit_var.get(),
        )
        if not dlg.result:
            return

        changes = dlg.result
        for step in targets:
            if "delay_ms" in changes:
                step.delay_ms = max(0, int(changes["delay_ms"]))
            if "jitter_ms" in changes:
                step.jitter_ms = max(0, int(changes["jitter_ms"]))
            if "pos_jitter_px" in changes:
                step.pos_jitter_px = max(0, int(changes["pos_jitter_px"]))
            if "repeat_count" in changes:
                step.repeat_count = max(1, int(changes["repeat_count"]))
            if "enabled" in changes:
                step.enabled = bool(changes["enabled"])

        self._refresh_tree(preserve_selection=True)
        self._safe_save_profile()
        self._append_log(f"แก้ไขหลายขั้น ({scope_desc}) สำเร็จ")

    def _test_selected_step(self) -> None:
        """Run only the currently selected step once via ExecutionEngine."""
        if self.engine.is_running:
            self._append_log("[เตือน] กรุณาหยุดการทำงานหลักก่อนทดสอบรายขั้น")
            return
        if not self._ensure_active_backend():
            return
        step = self._get_step_by_id(self._selected_step_id)
        if step is None:
            return
        self._normalize_inspector_inputs()
        self._append_log(f"ทดสอบขั้นตอน: {step.summary_th()}")
        self.engine.run_single_step(step)

    # ==================================================================
    # Target Mode & Chrome/Edge CDP Management
    # ==================================================================
    def _normalize_cdp_port(self) -> int:
        """Parse, clamp, and persist the CDP port entry."""
        port = self._parse_int(self._cdp_port_var.get(), minimum=1)
        if port is None:
            port = self.config.cdp_port or 9222
        port = max(1, min(65535, port))
        self._cdp_port_var.set(str(port))
        if self.config.cdp_port != port:
            self.config.cdp_port = port
            self._safe_save_config()
        return port

    def _apply_target_mode_ui(self) -> None:
        """Sync mode strip visibility, button labels, and CDP connection badge."""
        mode = self._target_mode_var.get()
        if mode == "web_cdp":
            if not self._web_cdp_row.winfo_ismapped():
                self._web_cdp_row.pack(side="top", fill="x", pady=(6, 0))
            self._pick_single_btn.configure(text="+ เลือก 1 จุดบนเว็บ")
            self._pick_multi_btn.configure(text="+ เลือกหลายจุดบนเว็บ")
            self._show_pins_chk.configure(text="แสดงหมุดบนเว็บ")
            self._mode_hint_label.configure(
                text="คลิกเบื้องหลังในแท็บ Chrome/Edge โดยไม่ขยับเมาส์จริง"
            )
        else:
            self._web_cdp_row.pack_forget()
            self._pick_single_btn.configure(text="+ เลือก 1 จุด")
            self._pick_multi_btn.configure(text="+ เลือกหลายจุด")
            self._show_pins_chk.configure(text="แสดงหมุดบนจอ")
            self._mode_hint_label.configure(
                text="คลิกผ่านเมาส์/คีย์บอร์ดจริงบนหน้าจอ Windows"
            )
        self._update_cdp_connection_ui()

    def _update_cdp_connection_ui(self) -> None:
        """Refresh the CDP Connect/Disconnect button and status label."""
        if self._cdp_backend.is_connected:
            title = self._cdp_backend.target_title.strip() or self._cdp_backend.target_url.strip() or "แท็บเว็บ"
            if len(title) > 28:
                title = f"{title[:25]}..."
            self._cdp_status_var.set(f"เชื่อมต่อแล้ว: {title}")
            self._cdp_status_label.configure(fg=COLORS.get("success", "#10B981"))
            self._cdp_connect_btn.configure(text="ตัดการเชื่อมต่อ", style="Danger.TButton")
        else:
            self._cdp_status_var.set("ยังไม่เชื่อมต่อ")
            self._cdp_status_label.configure(fg=COLORS.get("text_muted", "#64748B"))
            self._cdp_connect_btn.configure(text="เชื่อมต่อ", style="Accent.TButton")

    def _on_target_mode_changed(self) -> None:
        """Handle switching between Desktop mode and Background Web (Chrome CDP) mode."""
        chosen = self._target_mode_var.get()
        if chosen not in ("desktop", "web_cdp"):
            chosen = "desktop"

        if self.engine.is_running:
            self._target_mode_var.set(self.config.target_mode)
            messagebox.showwarning(
                "กำลังทำงาน",
                "กรุณาหยุดการทำงานก่อนสลับโหมดเป้าหมาย",
                parent=self.root,
            )
            return

        if chosen != self.config.target_mode:
            self._cdp_viewport = None
            if self._pin_overlay.is_visible:
                self._pin_overlay.hide()
            self._clear_web_pins_async()

        self.config.target_mode = chosen
        self._safe_save_config()

        try:
            self.engine.set_backend(self._cdp_backend if chosen == "web_cdp" else None)
        except RuntimeError as exc:
            self._append_log(f"[เตือน] {exc}")

        self._apply_target_mode_ui()
        self._refresh_pins_if_visible()

        if chosen == "web_cdp":
            self._append_log("สลับเป็นโหมดหน้าเว็บพื้นหลัง (Chrome/Edge CDP)")
            if self._cdp_backend.is_connected:
                self._fetch_cdp_viewport_async()
            elif not self._cdp_targets:
                self._refresh_cdp_tabs(silent=True)
        else:
            self._append_log("สลับเป็นโหมดหน้าจอ Windows (Desktop)")

    def _on_cdp_input_mode_changed(self, _event: tk.Event | None = None) -> None:
        """Apply the selected Web CDP input dispatch mode ('auto', 'cdp', or 'dom')."""
        if self.engine.is_running:
            self._cdp_input_mode_var.set(
                _WEB_INPUT_MODE_TO_LABEL.get(
                    self._cdp_backend.input_mode, _WEB_INPUT_MODE_OPTIONS[0][0]
                )
            )
            return
        label = self._cdp_input_mode_var.get()
        mode_code = _WEB_INPUT_LABEL_TO_MODE.get(label, "auto")
        self._cdp_backend.set_input_mode(mode_code)
        self._append_log(f"ตั้งค่าวิธีคลิกบนเว็บ: {label}")

    def _launch_cdp_browser(self) -> None:
        """Launch Chrome or Edge with remote debugging enabled on the configured port."""
        port = self._normalize_cdp_port()
        ok, msg = launch_debug_browser(port=port)
        if ok:
            self._append_log(msg)
            self.root.after(1500, lambda: self._refresh_cdp_tabs(silent=True))
        else:
            self._append_log(f"[เตือน] {msg}")
            messagebox.showwarning("เปิดเบราว์เซอร์ไม่สำเร็จ", msg, parent=self.root)

    def _refresh_cdp_tabs(self, silent: bool = False) -> None:
        """Fetch open Chrome/Edge page targets asynchronously without blocking Tk."""
        port = self._normalize_cdp_port()

        def _worker() -> None:
            try:
                targets = list_cdp_targets(port=port, timeout=2.0)
                self._post_to_ui(lambda t=targets: self._apply_cdp_targets(t, None, silent))
            except Exception as exc:
                self._post_to_ui(lambda e=str(exc): self._apply_cdp_targets([], e, silent))

        threading.Thread(target=_worker, name="CDPRefreshTabs", daemon=True).start()

    def _apply_cdp_targets(
        self,
        targets: list[CDPTarget],
        error: str | None,
        silent: bool,
    ) -> None:
        """Populate the tab Combobox from fetched CDPTarget objects."""
        if self._is_closing:
            return
        if error is not None:
            self._cdp_targets = []
            self._cdp_tab_combo.configure(values=[])
            self._cdp_tab_var.set("")
            if not silent:
                self._append_log(
                    f"[เตือน] ดึงรายการแท็บพอร์ต {self._normalize_cdp_port()} ไม่สำเร็จ: {error}"
                )
            return

        self._cdp_targets = targets
        labels = [t.display_label() for t in targets]
        self._cdp_tab_combo.configure(values=labels)

        if labels:
            connected_ws = self._cdp_backend.ws_url
            selected_label = labels[0]
            for target, label in zip(targets, labels):
                if connected_ws and target.ws_url == connected_ws:
                    selected_label = label
                    break
            self._cdp_tab_var.set(selected_label)
            if not silent:
                self._append_log(f"พบ {len(targets)} แท็บที่พร้อมเชื่อมต่อ")
        else:
            self._cdp_tab_var.set("")
            if not silent:
                self._append_log("ไม่พบแท็บเว็บที่เปิดอยู่ (ลองเปิดหน้าเว็บใน Chrome/Edge ก่อน)")

    def _toggle_cdp_connection(self) -> None:
        """Connect to the selected Chrome/Edge tab or disconnect the active CDP session."""
        if self._cdp_backend.is_connected:
            if self.engine.is_running:
                messagebox.showwarning(
                    "กำลังทำงาน",
                    "กรุณาหยุดการทำงานก่อนตัดการเชื่อมต่อแท็บ",
                    parent=self.root,
                )
                return
            self._web_picker_stop_event.set()
            self._clear_web_pins_async(disconnect_after=True)
            return

        target: CDPTarget | None = None
        selected_idx = self._cdp_tab_combo.current()
        if 0 <= selected_idx < len(self._cdp_targets):
            target = self._cdp_targets[selected_idx]
        elif self._cdp_targets:
            target = self._cdp_targets[0]

        if target is None:
            port = self._normalize_cdp_port()

            def _fetch_and_connect() -> None:
                try:
                    targets = list_cdp_targets(port=port, timeout=2.0)
                except Exception as exc:
                    self._post_to_ui(
                        lambda e=str(exc): self._on_cdp_connect_failed(
                            f"ไม่พบ Chrome/Edge บนพอร์ต {port}: {e}"
                        )
                    )
                    return
                if not targets:
                    self._post_to_ui(
                        lambda: self._on_cdp_connect_failed(
                            f"ไม่พบแท็บเว็บที่เปิดอยู่บนพอร์ต {port}"
                        )
                    )
                    return
                chosen = targets[0]
                self._post_to_ui(lambda t=targets: self._apply_cdp_targets(t, None, True))
                self._post_to_ui(lambda c=chosen: self.connect_cdp_target(c))

            threading.Thread(target=_fetch_and_connect, name="CDPAutoConnect", daemon=True).start()
            return

        self.connect_cdp_target(target)

    def connect_cdp_target(self, target: CDPTarget) -> None:
        """Connect CDPInputBackend to the specified CDPTarget asynchronously."""
        self._cdp_viewport = None
        self._cdp_status_var.set("กำลังเชื่อมต่อ...")
        self._cdp_status_label.configure(fg=COLORS.get("warning", "#F59E0B"))

        def _worker() -> None:
            try:
                self._cdp_backend.connect(target.ws_url, title=target.title, url=target.url)
                self._post_to_ui(lambda t=target: self._on_cdp_connected(t))
            except Exception as exc:
                self._post_to_ui(lambda e=str(exc): self._on_cdp_connect_failed(e))

        threading.Thread(target=_worker, name="CDPConnectThread", daemon=True).start()

    def _on_cdp_connected(self, target: CDPTarget) -> None:
        """Finalize UI state after CDP connection succeeds."""
        if self._is_closing:
            return
        if self._target_mode_var.get() == "web_cdp" and not self.engine.is_running:
            self.engine.set_backend(self._cdp_backend)
        self._update_cdp_connection_ui()
        self._refresh_pins_if_visible()
        self._append_log(f"เชื่อมต่อแท็บเว็บสำเร็จ: {target.display_label(50)}")
        self._fetch_cdp_viewport_async()

    def _fetch_cdp_viewport_async(self) -> None:
        """Query the connected tab's viewport size in a background thread."""
        if not self._cdp_backend.is_connected:
            return

        def _worker() -> None:
            try:
                info = self._cdp_backend.get_viewport_info()
            except Exception:
                return
            self._post_to_ui(lambda d=info: self._on_cdp_viewport_fetched(d))

        threading.Thread(target=_worker, name="CDPViewportInfo", daemon=True).start()

    def _find_out_of_viewport_steps(
        self, width: int, height: int
    ) -> list[tuple[int, ClickStep]]:
        """Return 1-based step indices and steps whose mouse coords fall outside viewport."""
        out: list[tuple[int, ClickStep]] = []
        for idx, step in enumerate(self.profile.steps, start=1):
            if not step.enabled or not step.action.is_mouse:
                continue
            if step.x < 0 or step.y < 0 or step.x >= width or step.y >= height:
                out.append((idx, step))
        return out

    def _on_cdp_viewport_fetched(self, info: dict[str, Any]) -> None:
        """Cache web viewport dimensions and warn if existing steps fall outside bounds."""
        if self._is_closing or not self._cdp_backend.is_connected:
            return
        try:
            width = int(info.get("width", 0))
            height = int(info.get("height", 0))
        except (TypeError, ValueError):
            return
        if width <= 0 or height <= 0:
            return

        self._cdp_viewport = (width, height)
        self._append_log(f"ขนาดหน้าเว็บ: {width}x{height} px")

        out = self._find_out_of_viewport_steps(width, height)
        if out:
            sample = ", ".join(f"#{idx} ({s.x}, {s.y})" for idx, s in out[:3])
            if len(out) > 3:
                sample += f" และอีก {len(out) - 3} จุด"
            self._append_log(
                f"[เตือน] พบ {len(out)} ขั้นตอนที่มีพิกัดอยู่นอกหน้าเว็บ ({width}x{height} px): "
                f"{sample} — แนะนำให้เลือกใหม่ด้วย '+ เลือกหลายจุดบนเว็บ'"
            )

    def _on_cdp_connect_failed(self, reason: str) -> None:
        """Update status and log when CDP connection fails."""
        if self._is_closing:
            return
        self._update_cdp_connection_ui()
        self._append_log(f"[เตือน] เชื่อมต่อ Chrome/Edge ไม่สำเร็จ: {reason}")
        messagebox.showwarning(
            "เชื่อมต่อไม่สำเร็จ",
            f"{reason}\n\nคำแนะนำ: กดปุ่ม 'เปิด Chrome/Edge' แล้วเปิดหน้าเว็บที่ต้องการก่อนกด 'รีเฟรชแท็บ'",
            parent=self.root,
        )

    def _ensure_active_backend(self) -> bool:
        """Ensure ExecutionEngine uses the backend matching the active target mode."""
        mode = self._target_mode_var.get()
        if mode == "web_cdp":
            if not self._cdp_backend.is_connected:
                self._update_cdp_connection_ui()
                self._append_log("[เตือน] ยังไม่ได้เชื่อมต่อกับแท็บ Chrome/Edge")
                messagebox.showwarning(
                    "ยังไม่ได้เชื่อมต่อเบราว์เซอร์",
                    "กรุณาเปิด Chrome/Edge เลือกแท็บเป้าหมาย แล้วกด 'เชื่อมต่อ' ก่อนเริ่มทำงาน",
                    parent=self.root,
                )
                return False
            self.engine.set_backend(self._cdp_backend)
            return True

        self.engine.set_backend(None)
        return True

    # ==================================================================
    # Screen Picker & Pin Preview Overlay
    # ==================================================================
    def _apply_picked_points(
        self,
        points: list[tuple[int, int]],
        repick_step_id: str | None = None,
        source_label: str = "หน้าจอ",
    ) -> None:
        """Insert newly picked coordinates or update an existing step's X/Y."""
        if not points:
            return
        if repick_step_id is not None:
            target = self._get_step_by_id(repick_step_id)
            if target is not None:
                target.x, target.y = points[0]
                self._refresh_tree_row(target)
                if self._selected_step_id == target.id:
                    self._populate_inspector(target)
                self._refresh_pins_if_visible()
                self._safe_save_profile()
                self._append_log(f"อัปเดตพิกัดเป็น ({target.x}, {target.y})")
            return

        new_steps: list[ClickStep] = []
        base_num = len(self.profile.steps)
        for idx, (px, py) in enumerate(points, start=1):
            new_steps.append(
                ClickStep(
                    name=f"จุดที่ {base_num + idx}",
                    action=ActionType.LEFT_CLICK,
                    x=px,
                    y=py,
                    delay_ms=500,
                )
            )
        self.profile.steps.extend(new_steps)
        self._refresh_tree(preserve_selection=False)
        new_ids = [s.id for s in new_steps]
        self.step_tree.selection_set(new_ids)
        self.step_tree.see(new_ids[-1])
        self._sync_inspector_to_selection()
        self._safe_save_profile()
        self._append_log(f"เพิ่ม {len(new_steps)} จุดจาก{source_label}")

    def _open_web_picker(self, mode: str, repick_step_id: str | None = None) -> None:
        """Inject and poll the in-page coordinate picker inside the connected browser tab."""
        if not self._cdp_backend.is_connected:
            messagebox.showwarning(
                "ยังไม่ได้เชื่อมต่อเบราว์เซอร์",
                "กรุณาเชื่อมต่อกับแท็บ Chrome/Edge ก่อนเลือกจุดบนเว็บ",
                parent=self.root,
            )
            return
        if self._web_picker_active:
            return

        self._web_picker_active = True
        self._web_picker_stop_event.clear()
        existing_points = [
            (s.x, s.y) for s in self.profile.steps if s.enabled and s.action.is_mouse
        ]
        self._append_log("เปิดตัวเลือกจุดบนหน้าเว็บ (คลิกในแท็บ Chrome/Edge ที่ต้องการ)")

        def _worker() -> None:
            try:
                try:
                    self._cdp_backend.clear_in_page_pins()
                except Exception:
                    pass
                self._cdp_backend.bring_to_front()
                self._cdp_backend.start_in_page_picker(
                    mode=mode, existing_points=existing_points
                )
                while not self._web_picker_stop_event.is_set() and not self._is_closing:
                    state = self._cdp_backend.poll_in_page_picker()
                    if not isinstance(state, dict):
                        break
                    status = state.get("status")
                    if status == "done":
                        raw_pts = state.get("points", [])
                        pts = [
                            (int(p[0]), int(p[1]))
                            for p in raw_pts
                            if isinstance(p, (list, tuple)) and len(p) >= 2
                        ]
                        self._post_to_ui(
                            lambda p=pts: self._finish_web_picker(p, repick_step_id, None)
                        )
                        return
                    if status == "cancelled":
                        self._post_to_ui(
                            lambda: self._finish_web_picker([], repick_step_id, None)
                        )
                        return
                    self._web_picker_stop_event.wait(timeout=0.15)
            except Exception as exc:
                self._post_to_ui(
                    lambda e=str(exc): self._finish_web_picker([], repick_step_id, e)
                )
                return

            self._post_to_ui(lambda: self._finish_web_picker([], repick_step_id, None))

        threading.Thread(target=_worker, name="WebPickerPoller", daemon=True).start()

    def _finish_web_picker(
        self,
        points: list[tuple[int, int]],
        repick_step_id: str | None,
        error: str | None,
    ) -> None:
        """Complete or cancel an active in-page web picker session on the Tk main thread."""
        self._web_picker_active = False
        if self._is_closing:
            return
        if error:
            self._update_cdp_connection_ui()
            self._append_log(f"[เตือน] เลือกจุดบนเว็บไม่สำเร็จ: {error}")
            messagebox.showwarning("เลือกจุดบนเว็บไม่สำเร็จ", error, parent=self.root)
        elif points:
            self._apply_picked_points(
                points, repick_step_id=repick_step_id, source_label="หน้าเว็บ"
            )
            self.root.lift()
        else:
            self._append_log("ยกเลิกการเลือกจุดบนหน้าเว็บ")
        self._refresh_pins_if_visible()

    def _open_screen_picker(self, mode: str, repick_step_id: str | None = None) -> None:
        """Open either the Desktop ScreenPickerOverlay or the Web CDP in-page picker."""
        if self._target_mode_var.get() == "web_cdp":
            self._open_web_picker(mode, repick_step_id=repick_step_id)
            return

        if self._picker_overlay is not None:
            return

        was_pins_visible = self._pin_overlay.is_visible
        if was_pins_visible:
            self._pin_overlay.hide()

        existing_points = [
            (s.x, s.y) for s in self.profile.steps if s.action.is_mouse
        ]

        def restore_window() -> None:
            self._picker_overlay = None
            if not self._is_closing:
                self.root.deiconify()
                self.root.lift()
                self.root.focus_force()
                if was_pins_visible and self._show_pins_var.get():
                    self._refresh_pins_if_visible()

        def handle_complete(points: list[tuple[int, int]]) -> None:
            restore_window()
            self._apply_picked_points(
                points, repick_step_id=repick_step_id, source_label="หน้าจอ"
            )

        def handle_cancel() -> None:
            restore_window()

        self.root.withdraw()
        self.root.update_idletasks()
        self._picker_overlay = ScreenPickerOverlay(
            self.root,
            mode=mode,
            existing_points=existing_points,
            on_complete=handle_complete,
            on_cancel=handle_cancel,
        )

    def _repick_selected_step(self) -> None:
        """Open single-point picker to update the X/Y coordinates of the selected step."""
        if self._selected_step_id is None:
            return
        self._open_screen_picker("single", repick_step_id=self._selected_step_id)

    def _clear_web_pins_async(self, disconnect_after: bool = False) -> None:
        """Clear in-page web pins (and optionally disconnect CDP) off the Tk thread."""
        def _worker() -> None:
            try:
                if self._cdp_backend.is_connected:
                    self._cdp_backend.clear_in_page_pins()
            except Exception:
                pass
            if disconnect_after:
                try:
                    self._cdp_backend.disconnect()
                except Exception:
                    pass
                self._post_to_ui(self._on_cdp_disconnected)

        threading.Thread(target=_worker, name="CDPClearPins", daemon=True).start()

    def _on_cdp_disconnected(self) -> None:
        """Update UI state after disconnecting from the CDP tab."""
        if self._is_closing:
            return
        self._cdp_viewport = None
        if self._target_mode_var.get() == "web_cdp" and not self.engine.is_running:
            self.engine.set_backend(None)
        self._update_cdp_connection_ui()
        self._append_log("ตัดการเชื่อมต่อแท็บเว็บแล้ว")

    def _update_web_pins_async(self, active_index: int) -> None:
        """Sync in-page web pin markers off the Tk thread."""
        if not self._cdp_backend.is_connected:
            return
        snap_steps = [ClickStep.from_dict(s.to_dict()) for s in self.profile.steps]

        def _worker() -> None:
            try:
                if self._cdp_backend.is_connected:
                    self._cdp_backend.update_in_page_pins(
                        snap_steps, active_index=active_index
                    )
            except Exception:
                self._post_to_ui(self._update_cdp_connection_ui)

        threading.Thread(target=_worker, name="CDPUpdatePins", daemon=True).start()

    def _toggle_pins(self) -> None:
        """Show or hide Desktop PinPreviewOverlay or Web in-page pin markers."""
        if self._target_mode_var.get() == "web_cdp":
            self._pin_overlay.hide()
            if self._show_pins_var.get():
                if not self._cdp_backend.is_connected:
                    self._show_pins_var.set(False)
                    messagebox.showwarning(
                        "ยังไม่ได้เชื่อมต่อเบราว์เซอร์",
                        "กรุณาเชื่อมต่อกับแท็บ Chrome/Edge ก่อนแสดงหมุดบนเว็บ",
                        parent=self.root,
                    )
                    return
                self._update_web_pins_async(self._active_step_index)
            else:
                self._clear_web_pins_async()
            return

        if self._show_pins_var.get():
            self._pin_overlay.show(self.profile.steps, active_index=self._active_step_index)
        else:
            self._pin_overlay.hide()

    def _refresh_pins_if_visible(self) -> None:
        """Sync Desktop or Web pin markers when pin preview is turned on."""
        if not self._show_pins_var.get():
            return
        if self._target_mode_var.get() == "web_cdp":
            self._pin_overlay.hide()
            self._update_web_pins_async(self._active_step_index)
            return

        if self._pin_overlay.is_visible:
            self._pin_overlay.update_pins(
                self.profile.steps, active_index=self._active_step_index
            )
        else:
            self._pin_overlay.show(
                self.profile.steps, active_index=self._active_step_index
            )

    # ==================================================================
    # Profiles Management
    # ==================================================================
    def _refresh_profile_combo(self) -> None:
        """Reload available profile names into the top Combobox."""
        names = self.profile_manager.list_profiles()
        self.profile_combo.configure(values=names)
        self._profile_var.set(self.profile.name)

    def _load_profile_into_ui(self, profile: Profile) -> None:
        """Switch UI state to the supplied Profile."""
        self.profile = profile
        self._active_step_id = None
        self._active_step_index = -1
        self._profile_var.set(profile.name)
        self.config.active_profile = profile.name
        self._safe_save_config()
        self._populate_loop_settings(profile.loop_config)
        self._refresh_tree(preserve_selection=False)

    def _switch_profile(self, name: str) -> None:
        """Save current profile and load a different profile by name."""
        if self.engine.is_running:
            messagebox.showwarning(
                "กำลังทำงาน",
                "กรุณาหยุดการทำงานก่อนสลับโปรไฟล์",
                parent=self.root,
            )
            self._profile_var.set(self.profile.name)
            return

        self._safe_save_profile()
        try:
            loaded = self.profile_manager.load_profile(name)
        except Exception as exc:
            messagebox.showerror("โหลดโปรไฟล์ไม่สำเร็จ", str(exc), parent=self.root)
            self._profile_var.set(self.profile.name)
            return
        self._load_profile_into_ui(loaded)
        self._refresh_profile_combo()
        self._append_log(f"สลับเป็นโปรไฟล์ '{loaded.name}'")

    def _on_profile_selected(self, _event: tk.Event) -> None:
        """Handle Combobox selection to switch profiles."""
        chosen = self._profile_var.get()
        if chosen and chosen != self.profile.name:
            self._switch_profile(chosen)

    def _new_profile(self) -> None:
        """Prompt for a name and create a new empty profile."""
        if self.engine.is_running:
            return
        dlg = PromptNameDialog(self.root, title="สร้างโปรไฟล์ใหม่", prompt="ชื่อโปรไฟล์:")
        if not dlg.result:
            return
        self._safe_save_profile()
        try:
            created = self.profile_manager.create_profile(dlg.result)
        except Exception as exc:
            messagebox.showerror("สร้างโปรไฟล์ไม่สำเร็จ", str(exc), parent=self.root)
            return
        self._load_profile_into_ui(created)
        self._refresh_profile_combo()
        self._append_log(f"สร้างโปรไฟล์ใหม่ '{created.name}'")

    def _rename_profile(self) -> None:
        """Prompt for a new name and rename the active profile."""
        if self.engine.is_running:
            return
        old_name = self.profile.name
        dlg = PromptNameDialog(
            self.root,
            title="เปลี่ยนชื่อโปรไฟล์",
            prompt="ชื่อโปรไฟล์ใหม่:",
            initial_value=old_name,
        )
        if not dlg.result or dlg.result == old_name:
            return
        self._safe_save_profile()
        try:
            renamed = self.profile_manager.rename_profile(old_name, dlg.result)
        except Exception as exc:
            messagebox.showerror("เปลี่ยนชื่อไม่สำเร็จ", str(exc), parent=self.root)
            return
        self._load_profile_into_ui(renamed)
        self._refresh_profile_combo()
        self._append_log(f"เปลี่ยนชื่อโปรไฟล์ '{old_name}' -> '{renamed.name}'")

    def _duplicate_profile(self) -> None:
        """Prompt for a copy name and duplicate the active profile."""
        if self.engine.is_running:
            return
        dlg = PromptNameDialog(
            self.root,
            title="คัดลอกโปรไฟล์",
            prompt="ชื่อโปรไฟล์สำเนา:",
            initial_value=f"{self.profile.name} (คัดลอก)",
        )
        if not dlg.result:
            return
        self._safe_save_profile()
        try:
            dup = self.profile_manager.duplicate_profile(self.profile.name, dlg.result)
        except Exception as exc:
            messagebox.showerror("คัดลอกไม่สำเร็จ", str(exc), parent=self.root)
            return
        self._load_profile_into_ui(dup)
        self._refresh_profile_combo()
        self._append_log(f"คัดลอกโปรไฟล์เป็น '{dup.name}'")

    def _delete_profile(self) -> None:
        """Delete the active profile after confirmation and switch to another profile."""
        if self.engine.is_running:
            return
        target = self.profile.name
        if not messagebox.askyesno(
            "ยืนยันการลบโปรไฟล์",
            f"ต้องการลบโปรไฟล์ '{target}' หรือไม่?",
            parent=self.root,
        ):
            return
        try:
            self.profile_manager.delete_profile(target)
        except Exception as exc:
            messagebox.showerror("ลบไม่สำเร็จ", str(exc), parent=self.root)
            return

        remaining = self.profile_manager.list_profiles()
        next_name = "Default" if "Default" in remaining else remaining[0]
        next_profile = self.profile_manager.load_profile(next_name)
        self._load_profile_into_ui(next_profile)
        self._refresh_profile_combo()
        self._append_log(f"ลบโปรไฟล์ '{target}' แล้ว")

    def _import_profile(self) -> None:
        """Import a profile from a JSON file and activate it."""
        if self.engine.is_running:
            return
        path = filedialog.askopenfilename(
            parent=self.root,
            title="นำเข้าโปรไฟล์ (JSON)",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        self._safe_save_profile()
        try:
            imported = self.profile_manager.import_profile(Path(path))
        except Exception as exc:
            messagebox.showerror("นำเข้าไม่สำเร็จ", str(exc), parent=self.root)
            return
        self._load_profile_into_ui(imported)
        self._refresh_profile_combo()
        self._append_log(f"นำเข้าโปรไฟล์ '{imported.name}' สำเร็จ")

    def _export_profile(self) -> None:
        """Export the active profile to a user-chosen JSON file."""
        self._safe_save_profile()
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="ส่งออกโปรไฟล์ (JSON)",
            defaultextension=".json",
            initialfile=f"{self.profile.name}.json",
            filetypes=[("JSON files", "*.json"), ("All files", "*.*")],
        )
        if not path:
            return
        try:
            self.profile_manager.export_profile(self.profile, Path(path))
        except Exception as exc:
            messagebox.showerror("ส่งออกไม่สำเร็จ", str(exc), parent=self.root)
            return
        self._append_log(f"ส่งออกโปรไฟล์ '{self.profile.name}' ไปยัง {path}")

    # ==================================================================
    # Hotkeys & Always-on-Top
    # ==================================================================
    def _toggle_always_on_top(self) -> None:
        """Apply and persist window topmost state."""
        topmost = bool(self._always_on_top_var.get())
        self.root.attributes("-topmost", topmost)
        self.config.always_on_top = topmost
        self._safe_save_config()

    def _register_idle_hotkeys(self) -> None:
        """Register start/stop, pause/resume, and capture_point hotkeys (emergency stays off while idle)."""
        callbacks: dict[str, Callable[[], None]] = {
            "start_stop": lambda: self._post_to_ui(self._hotkey_start_stop),
            "pause_resume": lambda: self._post_to_ui(self._hotkey_pause_resume),
            "capture_point": lambda: self._post_to_ui(self._hotkey_capture_point),
        }
        errors = self.hotkey_manager.apply_config(
            self.config.hotkeys, callbacks, include_emergency=False
        )
        self._update_control_hotkey_labels()
        for name, err in errors.items():
            self._append_log(f"[เตือน] ลงทะเบียนปุ่มลัด '{name}' ไม่สำเร็จ: {err}")

    def _update_control_hotkey_labels(self) -> None:
        """Update bottom control button text to reflect configured hotkeys."""
        hk = self.config.hotkeys
        self._start_btn.configure(text=f"▶ เริ่มทำงาน ({hk.start_stop})")
        self._pause_btn.configure(text=f"⏸ พัก/ทำต่อ ({hk.pause_resume})")
        self._emergency_btn.configure(text=f"■ หยุดฉุกเฉิน ({hk.emergency_stop})")

    def _open_hotkey_settings(self) -> None:
        """Open HotkeySettingsDialog and re-register global hotkeys if updated."""
        if self.engine.is_running:
            messagebox.showwarning(
                "กำลังทำงาน",
                "กรุณาหยุดการทำงานก่อนเปลี่ยนปุ่มลัด",
                parent=self.root,
            )
            return
        dlg = HotkeySettingsDialog(self.root, current=self.config.hotkeys)
        if not dlg.result:
            return
        self.config.hotkeys = dlg.result
        self._safe_save_config()
        self._register_idle_hotkeys()
        self._append_log(
            "อัปเดตปุ่มลัด: "
            f"Start/Stop={dlg.result.start_stop}, "
            f"Pause={dlg.result.pause_resume}, "
            f"Capture={dlg.result.capture_point}, "
            f"Emergency={dlg.result.emergency_stop}"
        )

    def _hotkey_start_stop(self) -> None:
        """Handle Start/Stop hotkey on the Tk main thread."""
        if self.engine.is_running:
            self._stop_execution(emergency=False)
        else:
            self._start_execution()

    def _hotkey_pause_resume(self) -> None:
        """Handle Pause/Resume hotkey on the Tk main thread."""
        if self.engine.is_running:
            self._toggle_pause()

    def _hotkey_emergency_stop(self) -> None:
        """Handle Emergency Stop hotkey while running."""
        if self.engine.is_running:
            self._stop_execution(emergency=True)

    def _hotkey_capture_point(self) -> None:
        """Capture current cursor coordinates and append a new LEFT_CLICK step."""
        if self.engine.is_running:
            return
        if self._target_mode_var.get() == "web_cdp":
            self._append_log(
                "[แจ้งเตือน] โหมดหน้าเว็บพื้นหลัง กรุณาใช้ปุ่ม '+ เลือก 1 จุดบนเว็บ' เพื่อจับพิกัดภายในหน้าเว็บ"
            )
            return
        x, y = get_cursor_pos()
        new_step = ClickStep(
            name=f"จุดด่วน {len(self.profile.steps) + 1}",
            action=ActionType.LEFT_CLICK,
            x=x,
            y=y,
            delay_ms=500,
        )
        self.profile.steps.append(new_step)
        self._refresh_tree(preserve_selection=False)
        self.step_tree.selection_set([new_step.id])
        self.step_tree.see(new_step.id)
        self._sync_inspector_to_selection()
        self._safe_save_profile()
        self._append_log(f"จับพิกัดด่วน ({x}, {y}) เพิ่มเป็นขั้นที่ {len(self.profile.steps)}")

    # ==================================================================
    # Execution Control & Engine Callbacks
    # ==================================================================
    def _start_execution(self) -> None:
        """Start automation execution for the active profile."""
        if self.engine.is_running:
            return
        self._normalize_inspector_inputs()
        self._normalize_loop_inputs()
        self._safe_save_profile()

        if not self._ensure_active_backend():
            return

        if not any(step.enabled for step in self.profile.steps):
            self._append_log("[เตือน] ไม่มีขั้นตอนที่เปิดใช้งานอยู่")
            messagebox.showwarning(
                "ไม่สามารถเริ่มทำงาน",
                "กรุณาเพิ่มหรือเปิดใช้งานอย่างน้อย 1 ขั้นตอนก่อนเริ่มทำงาน",
                parent=self.root,
            )
            return

        if self._target_mode_var.get() == "web_cdp" and self._cdp_viewport is not None:
            vp_w, vp_h = self._cdp_viewport
            out = self._find_out_of_viewport_steps(vp_w, vp_h)
            if out:
                sample = ", ".join(f"#{idx} ({s.x}, {s.y})" for idx, s in out[:3])
                if len(out) > 3:
                    sample += f" และอีก {len(out) - 3} จุด"
                proceed = messagebox.askyesno(
                    "พิกัดอยู่นอกหน้าเว็บ",
                    f"พบ {len(out)} ขั้นตอนที่เปิดใช้งานมีพิกัดอยู่นอกขนาดหน้าเว็บ ({vp_w}x{vp_h} px):\n"
                    f"{sample}\n\n"
                    "พิกัดจากโหมด Desktop จะไม่ตรงกับหน้าเว็บ แนะนำให้กด 'No' เพื่อยกเลิก "
                    "แล้วเลือกจุดใหม่ด้วยปุ่ม '+ เลือกหลายจุดบนเว็บ'\n\n"
                    "ต้องการดำเนินการต่อหรือไม่?",
                    parent=self.root,
                )
                if not proceed:
                    return

        started = self.engine.start(self.profile.steps, self.profile.loop_config)
        if not started:
            return

        self.hotkey_manager.set_emergency_active(
            True,
            self.config.hotkeys.emergency_stop,
            lambda: self._post_to_ui(self._hotkey_emergency_stop),
        )
        self._set_running_ui_state(EngineState.COUNTDOWN)

    def _toggle_pause(self) -> None:
        """Pause or resume the running engine."""
        if not self.engine.is_running:
            return
        self.engine.toggle_pause()

    def _stop_execution(self, emergency: bool = False) -> None:
        """Stop engine execution (normal or emergency)."""
        if not self.engine.is_running:
            return
        self.engine.stop(emergency=emergency)
        self._set_running_ui_state(EngineState.STOPPING)

    def _set_running_ui_state(self, state: EngineState) -> None:
        """Update control buttons and status badge for the given EngineState."""
        label_th, color = _STATE_LABELS_TH.get(state, ("พร้อมทำงาน", COLORS["text_secondary"]))
        self._status_text_var.set(label_th)
        self._status_badge.configure(fg=color)

        is_active = state != EngineState.IDLE
        self._start_btn.configure(state="disabled" if is_active else "normal")
        self._pause_btn.configure(state="normal" if state in (EngineState.RUNNING, EngineState.PAUSED) else "disabled")
        self._emergency_btn.configure(state="normal" if is_active else "disabled")
        self._cdp_input_mode_combo.configure(state="disabled" if is_active else "readonly")

    def _update_idle_progress_label(self) -> None:
        """Update progress label summary when idle."""
        if self.engine.is_running:
            return
        total = self.profile.loop_config.loop_count
        total_str = "∞" if total == 0 else str(total)
        self._progress_var.set(f"รอบ 0/{total_str} | ขั้น - | เวลา 0.0s")

    def _on_engine_progress_thread(self, progress: EngineProgress) -> None:
        """Worker-thread callback: marshal EngineProgress updates onto the Tk main thread."""
        self._post_to_ui(lambda p=progress: self._handle_engine_progress(p))

    def _on_engine_log_thread(self, message: str) -> None:
        """Worker-thread callback: marshal engine log lines onto the Tk main thread."""
        self._post_to_ui(lambda m=message: self._append_log(m))

    def _on_engine_finished_thread(self, completed_loops: int, reason_th: str) -> None:
        """Worker-thread callback: marshal engine completion onto the Tk main thread."""
        self._post_to_ui(lambda c=completed_loops, r=reason_th: self._handle_engine_finished(c, r))

    def _handle_engine_progress(self, progress: EngineProgress) -> None:
        """Apply EngineProgress to the status badge, Treeview highlight, and PinPreviewOverlay."""
        if self._is_closing:
            return

        self._set_running_ui_state(progress.state)

        prev_active_id = self._active_step_id
        self._active_step_id = progress.step_id or None
        self._active_step_index = progress.step_index

        if prev_active_id != self._active_step_id:
            if prev_active_id:
                prev_step = self._get_step_by_id(prev_active_id)
                if prev_step is not None:
                    self._refresh_tree_row(prev_step)
            if self._active_step_id:
                curr_step = self._get_step_by_id(self._active_step_id)
                if curr_step is not None:
                    self._refresh_tree_row(curr_step)
                    if self.step_tree.exists(curr_step.id):
                        self.step_tree.see(curr_step.id)

            if self._show_pins_var.get():
                self._refresh_pins_if_visible()

        total_str = "∞" if progress.total_loops == 0 else str(progress.total_loops)
        step_str = str(progress.step_index + 1) if progress.step_index >= 0 else "-"
        if progress.state == EngineState.COUNTDOWN:
            self._progress_var.set(
                f"นับถอยหลัง {progress.countdown_remaining:.1f}s | รอบ 0/{total_str}"
            )
        else:
            repeat_part = (
                f" ({progress.step_repeat}/{progress.step_repeat_total})"
                if progress.step_repeat_total > 1 and progress.step_index >= 0
                else ""
            )
            self._progress_var.set(
                f"รอบ {progress.current_loop}/{total_str} | "
                f"ขั้น {step_str}{repeat_part} | "
                f"เวลา {progress.elapsed_s:.1f}s"
            )

    def _handle_engine_finished(self, completed_loops: int, reason_th: str) -> None:
        """Reset emergency hotkey, active row highlight, and UI controls when execution ends."""
        if self._is_closing:
            return

        self.hotkey_manager.set_emergency_active(
            False,
            self.config.hotkeys.emergency_stop,
            lambda: self._post_to_ui(self._hotkey_emergency_stop),
        )

        prev_active_id = self._active_step_id
        self._active_step_id = None
        self._active_step_index = -1
        if prev_active_id:
            prev_step = self._get_step_by_id(prev_active_id)
            if prev_step is not None:
                self._refresh_tree_row(prev_step)

        if self._show_pins_var.get():
            self._refresh_pins_if_visible()

        if not self._cdp_backend.is_connected:
            self._cdp_viewport = None
        self._update_cdp_connection_ui()
        self._set_running_ui_state(EngineState.IDLE)

    # ==================================================================
    # Logging & Safe Shutdown
    # ==================================================================
    def _post_to_ui(self, fn: Callable[[], None]) -> None:
        """Enqueue a callable safely to run on the Tkinter main thread."""
        if self._is_closing:
            return
        self._ui_queue.put(fn)

    def _drain_ui_queue(self) -> None:
        """Flush queued UI callbacks on the Tk main thread and reschedule the pump."""
        if self._is_closing:
            return
        while True:
            try:
                fn = self._ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except tk.TclError:
                pass
        if not self._is_closing:
            try:
                self._ui_pump_id = self.root.after(15, self._drain_ui_queue)
            except (tk.TclError, RuntimeError):
                self._ui_pump_id = None

    def _append_log(self, message: str) -> None:
        """Append a timestamped entry to the scrollable activity log."""
        if self._is_closing:
            return
        timestamp = datetime.now().strftime("%H:%M:%S")
        line = f"[{timestamp}] {message}\n"
        self._log_text.configure(state="normal")
        self._log_text.insert("end", line)
        self._log_line_count += 1
        if self._log_line_count > 400:
            self._log_text.delete("1.0", "100.0")
            self._log_line_count -= 100
        self._log_text.see("end")
        self._log_text.configure(state="disabled")

    def _clear_log(self) -> None:
        """Clear all entries from the activity log."""
        self._log_text.configure(state="normal")
        self._log_text.delete("1.0", "end")
        self._log_text.configure(state="disabled")
        self._log_line_count = 0

    def _on_close(self) -> None:
        """Persist state, stop engine/hotkeys, close overlays, and destroy the Tk root."""
        if self._is_closing:
            return
        self._is_closing = True

        if self._ui_pump_id is not None:
            try:
                self.root.after_cancel(self._ui_pump_id)
            except tk.TclError:
                pass
            self._ui_pump_id = None

        try:
            if self.root.state() == "normal":
                self.config.window_geometry = self.root.geometry()
        except tk.TclError:
            pass

        self._safe_save_profile()
        self._safe_save_config()

        try:
            self.engine.stop(emergency=True)
        except Exception:
            pass

        try:
            self.hotkey_manager.stop()
        except Exception:
            pass

        try:
            self._pin_overlay.hide()
        except Exception:
            pass

        try:
            if self._picker_overlay is not None:
                self._picker_overlay.destroy()
        except Exception:
            pass

        try:
            self._web_picker_stop_event.set()
            if self._cdp_backend.is_connected:
                try:
                    self._cdp_backend.cancel_in_page_picker()
                except Exception:
                    pass
                try:
                    self._cdp_backend.clear_in_page_pins()
                except Exception:
                    pass
            self._cdp_backend.disconnect()
        except Exception:
            pass

        try:
            self.root.destroy()
        except tk.TclError:
            pass
