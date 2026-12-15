"""Dark theme palette, typography, ttk styling, and card container helpers."""

from __future__ import annotations

import tkinter as tk
from tkinter import ttk

COLORS: dict[str, str] = {
    "bg_root": "#0f141c",
    "bg_card": "#161d27",
    "bg_surface": "#1d2633",
    "bg_input": "#111720",
    "bg_hover": "#263244",
    "bg_pressed": "#314056",
    "border": "#2a3648",
    "border_light": "#36465d",
    "accent": "#3b82f6",
    "accent_hover": "#2563eb",
    "accent_pressed": "#1d4ed8",
    "success": "#10b981",
    "success_hover": "#059669",
    "warning": "#f59e0b",
    "warning_hover": "#d97706",
    "danger": "#ef4444",
    "danger_hover": "#dc2626",
    "text_primary": "#f1f5f9",
    "text_secondary": "#94a3b8",
    "text_muted": "#64748b",
    "row_active": "#1e3a5f",
    "row_disabled": "#131922",
    "row_alt": "#141b25",
    "selection": "#2563eb",
}

FONTS: dict[str, tuple[str, ...]] = {
    "heading": ("Segoe UI", 13, "bold"),
    "subheading": ("Segoe UI", 10, "bold"),
    "body": ("Segoe UI", 10),
    "body_bold": ("Segoe UI", 10, "bold"),
    "small": ("Segoe UI", 9),
    "small_bold": ("Segoe UI", 9, "bold"),
    "mono": ("Consolas", 10),
    "mono_small": ("Consolas", 9),
    "badge": ("Segoe UI", 9, "bold"),
}


def apply_dark_theme(root: tk.Misc) -> ttk.Style:
    """Apply the sleek dark ttk theme to the given Tk root or Toplevel window."""
    style = ttk.Style(root)
    style.theme_use("clam")

    if isinstance(root, (tk.Tk, tk.Toplevel)):
        root.configure(bg=COLORS["bg_root"])

    # Ensure popup dropdown listboxes for Combobox and Menus use dark colors.
    root.option_add("*TCombobox*Listbox.background", COLORS["bg_input"])
    root.option_add("*TCombobox*Listbox.foreground", COLORS["text_primary"])
    root.option_add("*TCombobox*Listbox.selectBackground", COLORS["selection"])
    root.option_add("*TCombobox*Listbox.selectForeground", "#ffffff")
    root.option_add("*TCombobox*Listbox.font", FONTS["body"])

    style.configure(
        ".",
        background=COLORS["bg_root"],
        foreground=COLORS["text_primary"],
        font=FONTS["body"],
        bordercolor=COLORS["border"],
        darkcolor=COLORS["bg_surface"],
        lightcolor=COLORS["bg_surface"],
        troughcolor=COLORS["bg_root"],
        focuscolor=COLORS["accent"],
        selectbackground=COLORS["selection"],
        selectforeground="#ffffff",
    )

    style.configure("TFrame", background=COLORS["bg_root"])
    style.configure("Surface.TFrame", background=COLORS["bg_surface"])
    style.configure(
        "Card.TFrame",
        background=COLORS["bg_card"],
        bordercolor=COLORS["border"],
        darkcolor=COLORS["border"],
        lightcolor=COLORS["border"],
        borderwidth=1,
        relief="solid",
    )

    for lf_style in ("TLabelframe", "Card.TLabelframe"):
        style.configure(
            lf_style,
            background=COLORS["bg_card"],
            bordercolor=COLORS["border"],
            darkcolor=COLORS["border"],
            lightcolor=COLORS["border"],
            borderwidth=1,
            relief="solid",
        )
        style.configure(
            f"{lf_style}.Label",
            background=COLORS["bg_card"],
            foreground=COLORS["text_primary"],
            font=FONTS["subheading"],
        )

    style.configure(
        "TLabel",
        background=COLORS["bg_root"],
        foreground=COLORS["text_primary"],
        font=FONTS["body"],
    )
    style.configure(
        "Card.TLabel",
        background=COLORS["bg_card"],
        foreground=COLORS["text_primary"],
        font=FONTS["body"],
    )
    style.configure(
        "Title.TLabel",
        background=COLORS["bg_root"],
        foreground=COLORS["text_primary"],
        font=FONTS["heading"],
    )
    style.configure(
        "Secondary.TLabel",
        background=COLORS["bg_root"],
        foreground=COLORS["text_secondary"],
        font=FONTS["small"],
    )
    style.configure(
        "Muted.TLabel",
        background=COLORS["bg_card"],
        foreground=COLORS["text_muted"],
        font=FONTS["small"],
    )
    style.configure(
        "Mono.TLabel",
        background=COLORS["bg_card"],
        foreground=COLORS["text_primary"],
        font=FONTS["mono"],
    )

    style.configure(
        "TButton",
        background=COLORS["bg_surface"],
        foreground=COLORS["text_primary"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["bg_surface"],
        darkcolor=COLORS["bg_surface"],
        relief="flat",
        padding=(10, 5),
        font=FONTS["body"],
    )
    style.map(
        "TButton",
        background=[
            ("disabled", COLORS["bg_input"]),
            ("pressed", COLORS["bg_pressed"]),
            ("active", COLORS["bg_hover"]),
        ],
        foreground=[("disabled", COLORS["text_muted"])],
        bordercolor=[("focus", COLORS["accent"])],
    )

    variant_buttons = (
        ("Accent.TButton", COLORS["accent"], COLORS["accent_hover"], COLORS["accent_pressed"], "#ffffff"),
        ("Success.TButton", COLORS["success"], COLORS["success_hover"], COLORS["success_hover"], "#ffffff"),
        ("Danger.TButton", COLORS["danger"], COLORS["danger_hover"], COLORS["danger_hover"], "#ffffff"),
        ("Warning.TButton", COLORS["warning"], COLORS["warning_hover"], COLORS["warning_hover"], "#0f141c"),
    )
    for btn_style, base_bg, hover_bg, press_bg, fg in variant_buttons:
        style.configure(
            btn_style,
            background=base_bg,
            foreground=fg,
            bordercolor=base_bg,
            lightcolor=base_bg,
            darkcolor=base_bg,
            relief="flat",
            padding=(12, 6),
            font=FONTS["body_bold"],
        )
        style.map(
            btn_style,
            background=[
                ("disabled", COLORS["bg_input"]),
                ("pressed", press_bg),
                ("active", hover_bg),
            ],
            foreground=[("disabled", COLORS["text_muted"])],
            bordercolor=[("disabled", COLORS["border"])],
        )

    style.configure(
        "Small.TButton",
        background=COLORS["bg_surface"],
        foreground=COLORS["text_primary"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["bg_surface"],
        darkcolor=COLORS["bg_surface"],
        relief="flat",
        padding=(7, 3),
        font=FONTS["small"],
    )
    style.map(
        "Small.TButton",
        background=[
            ("disabled", COLORS["bg_input"]),
            ("pressed", COLORS["bg_pressed"]),
            ("active", COLORS["bg_hover"]),
        ],
        foreground=[("disabled", COLORS["text_muted"])],
    )

    for entry_style in ("TEntry", "TSpinbox"):
        style.configure(
            entry_style,
            fieldbackground=COLORS["bg_input"],
            background=COLORS["bg_surface"],
            foreground=COLORS["text_primary"],
            insertcolor=COLORS["text_primary"],
            bordercolor=COLORS["border"],
            lightcolor=COLORS["bg_input"],
            darkcolor=COLORS["bg_input"],
            selectbackground=COLORS["selection"],
            selectforeground="#ffffff",
            padding=(6, 4),
        )
        style.map(
            entry_style,
            bordercolor=[("focus", COLORS["accent"])],
            fieldbackground=[("disabled", COLORS["bg_surface"])],
            foreground=[("disabled", COLORS["text_muted"])],
        )

    style.configure(
        "TCombobox",
        fieldbackground=COLORS["bg_input"],
        background=COLORS["bg_surface"],
        foreground=COLORS["text_primary"],
        arrowcolor=COLORS["text_primary"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["bg_input"],
        darkcolor=COLORS["bg_input"],
        selectbackground=COLORS["selection"],
        selectforeground="#ffffff",
        padding=(6, 4),
    )
    style.map(
        "TCombobox",
        fieldbackground=[
            ("readonly", COLORS["bg_input"]),
            ("disabled", COLORS["bg_surface"]),
        ],
        foreground=[
            ("readonly", COLORS["text_primary"]),
            ("disabled", COLORS["text_muted"]),
        ],
        background=[("active", COLORS["bg_hover"])],
        bordercolor=[("focus", COLORS["accent"])],
    )

    for toggle_style in ("TCheckbutton", "TRadiobutton"):
        style.configure(
            toggle_style,
            background=COLORS["bg_card"],
            foreground=COLORS["text_primary"],
            indicatorbackground=COLORS["bg_input"],
            indicatorcolor=COLORS["accent"],
            indicatormargin=4,
            font=FONTS["body"],
        )
        style.map(
            toggle_style,
            background=[("active", COLORS["bg_card"])],
            foreground=[("disabled", COLORS["text_muted"])],
            indicatorbackground=[
                ("selected", COLORS["accent"]),
                ("active", COLORS["bg_hover"]),
            ],
        )

    style.configure(
        "Root.TCheckbutton",
        background=COLORS["bg_root"],
        foreground=COLORS["text_primary"],
        indicatorbackground=COLORS["bg_input"],
        indicatorcolor=COLORS["accent"],
        indicatormargin=4,
        font=FONTS["body"],
    )
    style.map(
        "Root.TCheckbutton",
        background=[("active", COLORS["bg_root"])],
        indicatorbackground=[("selected", COLORS["accent"])],
    )

    style.configure(
        "Treeview",
        background=COLORS["bg_input"],
        fieldbackground=COLORS["bg_input"],
        foreground=COLORS["text_primary"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["border"],
        darkcolor=COLORS["border"],
        rowheight=28,
        font=FONTS["body"],
    )
    style.map(
        "Treeview",
        background=[("selected", COLORS["selection"])],
        foreground=[("selected", "#ffffff")],
    )
    style.configure(
        "Treeview.Heading",
        background=COLORS["bg_surface"],
        foreground=COLORS["text_secondary"],
        bordercolor=COLORS["border"],
        lightcolor=COLORS["bg_surface"],
        darkcolor=COLORS["bg_surface"],
        relief="flat",
        font=FONTS["small_bold"],
        padding=(6, 5),
    )
    style.map(
        "Treeview.Heading",
        background=[("active", COLORS["bg_hover"])],
        foreground=[("active", COLORS["text_primary"])],
    )

    for sb_style in ("TScrollbar", "Vertical.TScrollbar", "Horizontal.TScrollbar"):
        style.configure(
            sb_style,
            background=COLORS["bg_surface"],
            troughcolor=COLORS["bg_root"],
            bordercolor=COLORS["bg_root"],
            lightcolor=COLORS["bg_surface"],
            darkcolor=COLORS["bg_surface"],
            arrowcolor=COLORS["text_secondary"],
            gripcount=0,
            relief="flat",
        )
        style.map(
            sb_style,
            background=[("active", COLORS["bg_hover"]), ("pressed", COLORS["bg_pressed"])],
        )

    style.configure("TSeparator", background=COLORS["border"])

    return style


def create_card(
    parent: tk.Misc,
    title: str | None = None,
    padding: int = 10,
) -> ttk.Frame | ttk.Labelframe:
    """Create a dark-themed card container safe for .pack() or .grid() inside and out.

    When *title* is provided, returns a ``ttk.Labelframe`` styled as ``Card.TLabelframe``.
    Otherwise returns a ``ttk.Frame`` styled as ``Card.TFrame``. Neither pre-packs or
    pre-grids any child widgets, so callers can freely choose ``.pack()`` or ``.grid()``
    both for placing the card in *parent* and for placing widgets inside the card.
    """
    if title:
        return ttk.Labelframe(
            parent,
            text=f" {title} ",
            style="Card.TLabelframe",
            padding=padding,
        )
    return ttk.Frame(parent, style="Card.TFrame", padding=padding)
