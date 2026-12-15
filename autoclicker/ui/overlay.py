"""Screen coordinate picker overlay and click-through numbered pin preview overlay."""

from __future__ import annotations

import ctypes
from typing import Callable, Literal, Sequence
import tkinter as tk

from autoclicker.models import ClickStep
from autoclicker.ui.theme import COLORS, FONTS
from autoclicker.win32_input import (
    VirtualScreenRect,
    get_virtual_screen_rect,
    set_window_click_through,
)

_TRANSPARENT_KEY = "#010203"


def _apply_click_through(win: tk.Toplevel) -> None:
    """Apply Win32 click-through extended window styles to a Tk Toplevel."""
    win.update_idletasks()
    hwnd = int(win.winfo_id())
    set_window_click_through(hwnd, True)
    try:
        parent_hwnd = int(ctypes.windll.user32.GetParent(hwnd))
        if parent_hwnd and parent_hwnd != hwnd:
            set_window_click_through(parent_hwnd, True)
    except Exception:
        pass


class ScreenPickerOverlay:
    """Full-virtual-screen overlay for picking single or multiple screen coordinates."""

    def __init__(
        self,
        parent: tk.Misc,
        mode: Literal["single", "multi"] = "single",
        existing_points: Sequence[tuple[int, int]] | None = None,
        on_complete: Callable[[list[tuple[int, int]]], None] | None = None,
        on_cancel: Callable[[], None] | None = None,
    ) -> None:
        """Create and display the full-screen coordinate picker overlay."""
        if mode not in ("single", "multi"):
            raise ValueError(f"Unsupported ScreenPickerOverlay mode: {mode!r}")

        self.parent = parent
        self.mode: Literal["single", "multi"] = mode
        self._existing_points: list[tuple[int, int]] = [
            (int(px), int(py)) for px, py in (existing_points or ())
        ]
        self._points: list[tuple[int, int]] = []
        self._on_complete = on_complete
        self._on_cancel = on_cancel
        self._closed = False

        self._rect: VirtualScreenRect = get_virtual_screen_rect()
        width = max(1, self._rect.width)
        height = max(1, self._rect.height)

        self.window = tk.Toplevel(parent)
        self.window.overrideredirect(True)
        self.window.geometry(f"{width}x{height}+{self._rect.left}+{self._rect.top}")
        self.window.attributes("-topmost", True)
        self.window.attributes("-alpha", 0.28)
        self.window.configure(bg="#0b0f17", cursor="crosshair")

        self.canvas = tk.Canvas(
            self.window,
            width=width,
            height=height,
            bg="#0b0f17",
            highlightthickness=0,
            bd=0,
            cursor="crosshair",
        )
        self.canvas.pack(fill="both", expand=True)

        # Initialize crosshair near current pointer position.
        try:
            px, py = self.window.winfo_pointerxy()
            self._cursor_cx = max(0, min(width - 1, px - self._rect.left))
            self._cursor_cy = max(0, min(height - 1, py - self._rect.top))
        except Exception:
            self._cursor_cx = width // 2
            self._cursor_cy = height // 2

        self._bind_events()
        self._redraw()

        self.window.update_idletasks()
        self.window.lift()
        try:
            self.window.focus_force()
            self.canvas.focus_set()
        except Exception:
            pass

    @property
    def points(self) -> list[tuple[int, int]]:
        """Return a copy of the picked physical screen coordinates."""
        return list(self._points)

    def _bind_events(self) -> None:
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Button-1>", self._on_left_click)
        self.canvas.bind("<Button-3>", self._on_right_click)
        for target in (self.window, self.canvas):
            target.bind("<Escape>", self._on_escape)
            target.bind("<Return>", self._on_enter)
            target.bind("<KP_Enter>", self._on_enter)
            target.bind("<BackSpace>", self._on_undo)
            target.bind("<Control-z>", self._on_undo)
            target.bind("<Control-Z>", self._on_undo)

    def _unbind_events(self) -> None:
        for seq in ("<Motion>", "<Button-1>", "<Button-3>"):
            try:
                self.canvas.unbind(seq)
            except Exception:
                pass
        for target in (self.window, self.canvas):
            for seq in ("<Escape>", "<Return>", "<KP_Enter>", "<BackSpace>", "<Control-z>", "<Control-Z>"):
                try:
                    target.unbind(seq)
                except Exception:
                    pass

    def _canvas_to_screen(self, cx: int, cy: int) -> tuple[int, int]:
        return cx + self._rect.left, cy + self._rect.top

    def _screen_to_canvas(self, sx: int, sy: int) -> tuple[int, int]:
        return sx - self._rect.left, sy - self._rect.top

    def _on_motion(self, event: tk.Event) -> None:
        if self._closed:
            return
        self._cursor_cx = int(event.x)
        self._cursor_cy = int(event.y)
        self._redraw_crosshair_and_hud()

    def _on_left_click(self, event: tk.Event) -> None:
        if self._closed:
            return
        sx, sy = self._canvas_to_screen(int(event.x), int(event.y))
        if self.mode == "single":
            self._complete([(sx, sy)])
            return
        self._points.append((sx, sy))
        self._redraw()

    def _on_right_click(self, _event: tk.Event) -> None:
        if self._closed:
            return
        if self.mode == "multi" and self._points:
            self._complete(list(self._points))
        else:
            self._cancel()

    def _on_enter(self, _event: tk.Event) -> None:
        if self._closed:
            return
        if self.mode == "multi" and self._points:
            self._complete(list(self._points))
        else:
            self._cancel()

    def _on_escape(self, _event: tk.Event) -> None:
        if self._closed:
            return
        if self.mode == "multi" and self._points:
            self._complete(list(self._points))
        else:
            self._cancel()

    def _on_undo(self, _event: tk.Event) -> None:
        if self._closed or self.mode != "multi":
            return
        if self._points:
            self._points.pop()
            self._redraw()

    def _redraw(self) -> None:
        if self._closed:
            return
        self.canvas.delete("pins")

        # Draw existing points as subtle numbered ghost pins.
        r_ghost = 11
        for idx, (sx, sy) in enumerate(self._existing_points, start=1):
            cx, cy = self._screen_to_canvas(sx, sy)
            self.canvas.create_oval(
                cx - r_ghost,
                cy - r_ghost,
                cx + r_ghost,
                cy + r_ghost,
                fill="#1e293b",
                outline="#64748b",
                width=1,
                dash=(3, 2),
                tags="pins",
            )
            self.canvas.create_text(
                cx,
                cy,
                text=str(idx),
                fill="#94a3b8",
                font=FONTS["small_bold"],
                tags="pins",
            )

        # Connect newly picked points with dashed guide lines.
        if len(self._points) >= 2:
            coords: list[int] = []
            for sx, sy in self._points:
                cx, cy = self._screen_to_canvas(sx, sy)
                coords.extend((cx, cy))
            self.canvas.create_line(
                *coords,
                fill="#38bdf8",
                width=2,
                dash=(6, 4),
                tags="pins",
            )

        # Draw newly picked points as bright numbered pins.
        r_pin = 13
        for idx, (sx, sy) in enumerate(self._points, start=1):
            cx, cy = self._screen_to_canvas(sx, sy)
            self.canvas.create_oval(
                cx - r_pin - 2,
                cy - r_pin - 2,
                cx + r_pin + 2,
                cy + r_pin + 2,
                outline="#0f172a",
                width=2,
                tags="pins",
            )
            self.canvas.create_oval(
                cx - r_pin,
                cy - r_pin,
                cx + r_pin,
                cy + r_pin,
                fill=COLORS["accent"],
                outline="#ffffff",
                width=2,
                tags="pins",
            )
            self.canvas.create_text(
                cx,
                cy,
                text=str(idx),
                fill="#ffffff",
                font=FONTS["badge"],
                tags="pins",
            )

        self._redraw_crosshair_and_hud()

    def _redraw_crosshair_and_hud(self) -> None:
        if self._closed:
            return
        self.canvas.delete("hud")

        width = max(1, self._rect.width)
        height = max(1, self._rect.height)
        cx = self._cursor_cx
        cy = self._cursor_cy
        sx, sy = self._canvas_to_screen(cx, cy)

        # Crisp crosshair lines spanning full virtual screen.
        self.canvas.create_line(
            0, cy, width, cy,
            fill="#38bdf8",
            width=1,
            tags="hud",
        )
        self.canvas.create_line(
            cx, 0, cx, height,
            fill="#38bdf8",
            width=1,
            tags="hud",
        )
        self.canvas.create_oval(
            cx - 6, cy - 6, cx + 6, cy + 6,
            outline="#f8fafc",
            width=1,
            tags="hud",
        )

        # Small live coordinate readout next to cursor.
        coord_text = f"({sx}, {sy})"
        label_x = cx + 16 if cx + 130 < width else cx - 16
        label_y = cy + 16 if cy + 36 < height else cy - 16
        anchor = "nw" if cx + 130 < width else "ne"
        if cy + 36 >= height:
            anchor = "sw" if cx + 130 < width else "se"
        self.canvas.create_text(
            label_x,
            label_y,
            text=coord_text,
            fill="#f8fafc",
            font=FONTS["mono_small"],
            anchor=anchor,
            tags="hud",
        )

        # Top/bottom HUD instruction pill positioned on primary monitor.
        try:
            screen_w = max(400, self.window.winfo_screenwidth())
            screen_h = max(300, self.window.winfo_screenheight())
        except Exception:
            screen_w, screen_h = width, height

        primary_left = max(0, min(width - 1, -self._rect.left))
        primary_top = max(0, min(height - 1, -self._rect.top))
        pill_cx = max(280, min(width - 280, primary_left + screen_w // 2))

        # Shift HUD to bottom if cursor is near the top HUD zone.
        if cy < primary_top + 115:
            pill_cy = min(height - 44, primary_top + screen_h - 52)
        else:
            pill_cy = max(44, primary_top + 40)

        if self.mode == "single":
            hint = "คลิกซ้ายเพื่อเลือกจุด | Esc เพื่อยกเลิก"
            status = f"พิกัดหน้าจอ: X={sx}, Y={sy}"
        else:
            hint = "คลิกซ้ายเพื่อเพิ่มจุดต่อเนื่อง | Backspace/Ctrl+Z ย้อนกลับ | คลิกขวา / Enter / Esc เพื่อเสร็จสิ้น"
            status = f"พิกัดหน้าจอ: X={sx}, Y={sy}   |   เลือกแล้ว {len(self._points)} จุด"

        hud_text = f"{status}\n{hint}"
        temp_id = self.canvas.create_text(
            pill_cx,
            pill_cy,
            text=hud_text,
            fill="#f8fafc",
            font=FONTS["body_bold"],
            justify="center",
            tags="hud",
        )
        bbox = self.canvas.bbox(temp_id)
        if bbox:
            x1, y1, x2, y2 = bbox
            pad_x, pad_y = 18, 10
            rect_id = self.canvas.create_rectangle(
                x1 - pad_x,
                y1 - pad_y,
                x2 + pad_x,
                y2 + pad_y,
                fill="#0f172a",
                outline=COLORS["accent"],
                width=2,
                tags="hud",
            )
            self.canvas.tag_lower(rect_id, temp_id)

    def _teardown(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._unbind_events()
        try:
            self.window.destroy()
        except Exception:
            pass

    def _complete(self, points: list[tuple[int, int]]) -> None:
        self._teardown()
        if self._on_complete is not None:
            self._on_complete(points)

    def _cancel(self) -> None:
        self._teardown()
        if self._on_cancel is not None:
            self._on_cancel()

    def destroy(self) -> None:
        """Close the overlay without triggering completion callbacks."""
        self._teardown()


class PinPreviewOverlay:
    """Click-through transparent overlay showing numbered step pins on screen."""

    def __init__(self, parent: tk.Misc) -> None:
        """Initialize the pin preview overlay controller."""
        self.parent = parent
        self._window: tk.Toplevel | None = None
        self._canvas: tk.Canvas | None = None
        self._rect: VirtualScreenRect = get_virtual_screen_rect()
        self._visible = False

    @property
    def is_visible(self) -> bool:
        """Return True when the pin preview overlay is currently shown."""
        return self._visible and self._window is not None

    def show(self, steps: Sequence[ClickStep], active_index: int = -1) -> None:
        """Display numbered click-through pins for enabled mouse steps."""
        self._rect = get_virtual_screen_rect()
        width = max(1, self._rect.width)
        height = max(1, self._rect.height)

        if self._window is None or not self._window_exists():
            win = tk.Toplevel(self.parent)
            win.overrideredirect(True)
            win.geometry(f"{width}x{height}+{self._rect.left}+{self._rect.top}")
            win.attributes("-topmost", True)
            win.attributes("-transparentcolor", _TRANSPARENT_KEY)
            win.configure(bg=_TRANSPARENT_KEY)

            canvas = tk.Canvas(
                win,
                width=width,
                height=height,
                bg=_TRANSPARENT_KEY,
                highlightthickness=0,
                bd=0,
            )
            canvas.pack(fill="both", expand=True)

            self._window = win
            self._canvas = canvas
            _apply_click_through(win)
        else:
            self._window.geometry(f"{width}x{height}+{self._rect.left}+{self._rect.top}")
            if self._canvas is not None:
                self._canvas.configure(width=width, height=height)
            self._window.deiconify()
            self._window.attributes("-topmost", True)
            _apply_click_through(self._window)

        self._visible = True
        self.update_pins(steps, active_index=active_index)

    def update_pins(self, steps: Sequence[ClickStep], active_index: int = -1) -> None:
        """Redraw pins when the overlay is visible."""
        if not self.is_visible or self._canvas is None:
            return

        canvas = self._canvas
        canvas.delete("all")

        for idx, step in enumerate(steps):
            if not step.enabled:
                continue
            if not getattr(step.action, "is_mouse", False):
                continue

            cx = int(step.x) - self._rect.left
            cy = int(step.y) - self._rect.top
            is_active = idx == active_index

            radius = 15 if is_active else 12
            fill = COLORS["success"] if is_active else COLORS["accent"]
            ring_color = "#fef08a" if is_active else "#ffffff"

            if is_active:
                canvas.create_oval(
                    cx - radius - 5,
                    cy - radius - 5,
                    cx + radius + 5,
                    cy + radius + 5,
                    outline=COLORS["success"],
                    width=2,
                )

            # Dark outer halo (never _TRANSPARENT_KEY) for contrast over bright windows.
            canvas.create_oval(
                cx - radius - 2,
                cy - radius - 2,
                cx + radius + 2,
                cy + radius + 2,
                outline="#0f141c",
                width=2,
            )
            canvas.create_oval(
                cx - radius,
                cy - radius,
                cx + radius,
                cy + radius,
                fill=fill,
                outline=ring_color,
                width=2,
            )
            canvas.create_text(
                cx,
                cy,
                text=str(idx + 1),
                fill="#ffffff",
                font=FONTS["badge"],
            )

    def hide(self) -> None:
        """Hide and close the pin preview overlay."""
        self._visible = False
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass
            self._window = None
            self._canvas = None

    def destroy(self) -> None:
        """Cleanly destroy the overlay."""
        self.hide()

    def _window_exists(self) -> bool:
        if self._window is None:
            return False
        try:
            return bool(self._window.winfo_exists())
        except Exception:
            return False
