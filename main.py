#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Entry point for the Multi-Point Auto Clicker & Keyboard Automation application."""

from __future__ import annotations

import tkinter as tk

from autoclicker.ui.main_window import MainWindow
from autoclicker.win32_input import enable_dpi_awareness


def main() -> None:
    """Initialize DPI awareness, create the Tk root window, and start the UI loop."""
    enable_dpi_awareness()
    root = tk.Tk()
    MainWindow(root)
    root.mainloop()


if __name__ == "__main__":
    main()
