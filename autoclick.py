#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Auto Click & Auto Keyboard Tool
================================
โปรแกรมคลิกเมาส์อัตโนมัติ + กดคีย์บอร์ดอัตโนมัติ
ตั้งค่าตำแหน่งคลิก, ปุ่มที่จะกด, ความถี่ (interval), และจำนวนรอบได้
มี Hotkey เริ่ม/หยุดการทำงานได้แม้โปรแกรมไม่ได้อยู่หน้าต่างที่โฟกัส

ต้องติดตั้งไลบรารีก่อนใช้งาน (ดูวิธีใน README.txt):
    pip install pyautogui keyboard

รันโปรแกรม:
    python auto_click_key.py

หมายเหตุ: บน Windows ควรรันด้วยสิทธิ์ Administrator เพื่อให้ hotkey
ทำงานได้แน่นอนในทุกสถานการณ์ (เช่น ตอนเกมหรือโปรแกรมอื่นทำงานแบบ elevated)
"""

import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

try:
    import pyautogui
    import keyboard
except ImportError:
    print("กรุณาติดตั้งไลบรารีที่จำเป็นก่อน:")
    print("    pip install pyautogui keyboard")
    raise SystemExit(1)

pyautogui.FAILSAFE = False  # ปิดระบบเลื่อนเมาส์ไปมุมจอเพื่อหยุดฉุกเฉินของ pyautogui (เราทำ hotkey เอง)


class AutoClickKeyApp:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.root.title("Auto Click & Key Tool")
        self.root.geometry("560x640")
        self.root.resizable(False, False)

        # ---------- สถานะการทำงาน ----------
        self.is_running: bool = False
        self.stop_event: threading.Event = threading.Event()
        self.worker_thread: threading.Thread | None = None
        self.captured_pos: tuple[int, int] = (0, 0)

        # ---------- UI Variables ----------
        self.mouse_enabled: tk.BooleanVar
        self.pos_x_var: tk.StringVar
        self.pos_y_var: tk.StringVar
        self.click_type_var: tk.StringVar
        self.mouse_interval_var: tk.StringVar
        self.key_enabled: tk.BooleanVar
        self.key_text_var: tk.StringVar
        self.key_mode_var: tk.StringVar
        self.key_interval_var: tk.StringVar
        self.cycle_count_var: tk.StringVar
        self.start_delay_var: tk.StringVar
        self.status_var: tk.StringVar
        self.cycle_progress_var: tk.StringVar
        self.start_btn: ttk.Button
        self.stop_btn: ttk.Button
        self.log_text: tk.Text

        self.start_hotkey = "f6"
        self.emergency_hotkey = "esc"

        self._build_ui()
        self._register_hotkeys()

        self.root.protocol("WM_DELETE_WINDOW", self._on_close)

    # ==================================================================
    # UI
    # ==================================================================
    def _build_ui(self):
        title = ttk.Label(
            self.root, text="Auto Click & Keyboard Tool",
            font=("Segoe UI", 15, "bold")
        )
        title.pack(pady=(12, 4))

        subtitle = ttk.Label(
            self.root,
            text=f"กด [{self.start_hotkey.upper()}] เพื่อ เริ่ม/หยุด   |   กด [{self.emergency_hotkey.upper()}] เพื่อ หยุดฉุกเฉิน",
            foreground="#555555"
        )
        subtitle.pack(pady=(0, 10))

        # ---------------- Mouse Frame ----------------
        mouse_frame = ttk.LabelFrame(self.root, text=" คลิกเมาส์อัตโนมัติ ")
        mouse_frame.pack(fill="x", padx=10, pady=6)

        self.mouse_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            mouse_frame, text="เปิดใช้งานคลิกเมาส์",
            variable=self.mouse_enabled
        ).grid(row=0, column=0, columnspan=4, sticky="w", padx=8, pady=(6, 2))

        ttk.Label(mouse_frame, text="ตำแหน่ง X:").grid(row=1, column=0, sticky="e", padx=(8, 2))
        self.pos_x_var = tk.StringVar(value="0")
        ttk.Entry(mouse_frame, textvariable=self.pos_x_var, width=8).grid(row=1, column=1, sticky="w")

        ttk.Label(mouse_frame, text="ตำแหน่ง Y:").grid(row=1, column=2, sticky="e", padx=(8, 2))
        self.pos_y_var = tk.StringVar(value="0")
        ttk.Entry(mouse_frame, textvariable=self.pos_y_var, width=8).grid(row=1, column=3, sticky="w")

        ttk.Button(
            mouse_frame, text="จับตำแหน่งเมาส์ (นับถอยหลัง 3 วิ)",
            command=self._capture_position
        ).grid(row=2, column=0, columnspan=4, pady=6, padx=8, sticky="we")

        ttk.Label(mouse_frame, text="ชนิดการคลิก:").grid(row=3, column=0, sticky="e", padx=(8, 2))
        self.click_type_var = tk.StringVar(value="ซ้าย (Left)")
        ttk.Combobox(
            mouse_frame, textvariable=self.click_type_var, state="readonly", width=14,
            values=["ซ้าย (Left)", "ขวา (Right)", "ดับเบิลคลิก (Double)"]
        ).grid(row=3, column=1, columnspan=2, sticky="w")

        ttk.Label(mouse_frame, text="ความถี่คลิก (วินาที):").grid(row=4, column=0, sticky="e", padx=(8, 2), pady=(0, 8))
        self.mouse_interval_var = tk.StringVar(value="1.0")
        ttk.Entry(mouse_frame, textvariable=self.mouse_interval_var, width=8).grid(row=4, column=1, sticky="w", pady=(0, 8))

        # ---------------- Keyboard Frame ----------------
        key_frame = ttk.LabelFrame(self.root, text=" กดคีย์บอร์ดอัตโนมัติ ")
        key_frame.pack(fill="x", padx=10, pady=6)

        self.key_enabled = tk.BooleanVar(value=True)
        ttk.Checkbutton(
            key_frame, text="เปิดใช้งานกดคีย์บอร์ด",
            variable=self.key_enabled
        ).grid(row=0, column=0, columnspan=2, sticky="w", padx=8, pady=(6, 2))

        ttk.Label(key_frame, text="ปุ่ม/ข้อความที่จะกด:").grid(row=1, column=0, sticky="e", padx=(8, 2))
        self.key_text_var = tk.StringVar(value="space")
        ttk.Entry(key_frame, textvariable=self.key_text_var, width=28).grid(row=1, column=1, sticky="w", pady=4)

        hint = ttk.Label(
            key_frame,
            text="ตัวอย่าง: space, enter, a, f1, ctrl+c   หรือพิมพ์ข้อความยาวๆ เพื่อพิมพ์เป็นตัวอักษร",
            foreground="#777777", font=("Segoe UI", 8)
        )
        hint.grid(row=2, column=0, columnspan=2, sticky="w", padx=8)

        self.key_mode_var = tk.StringVar(value="ปุ่มลัด/ปุ่มเดียว (press)")
        ttk.Combobox(
            key_frame, textvariable=self.key_mode_var, state="readonly", width=28,
            values=["ปุ่มลัด/ปุ่มเดียว (press)", "พิมพ์ข้อความ (type text)"]
        ).grid(row=3, column=0, columnspan=2, sticky="w", padx=8, pady=4)

        ttk.Label(key_frame, text="ความถี่กด (วินาที):").grid(row=4, column=0, sticky="e", padx=(8, 2), pady=(0, 8))
        self.key_interval_var = tk.StringVar(value="1.0")
        ttk.Entry(key_frame, textvariable=self.key_interval_var, width=8).grid(row=4, column=1, sticky="w", pady=(0, 8))

        # ---------------- General Settings ----------------
        gen_frame = ttk.LabelFrame(self.root, text=" ตั้งค่าทั่วไป ")
        gen_frame.pack(fill="x", padx=10, pady=6)

        ttk.Label(gen_frame, text="จำนวนรอบทั้งหมด (0 = ไม่จำกัด จนกว่าจะกดหยุด):").grid(
            row=0, column=0, sticky="w", padx=8, pady=(8, 2)
        )
        self.cycle_count_var = tk.StringVar(value="10")
        ttk.Entry(gen_frame, textvariable=self.cycle_count_var, width=10).grid(row=0, column=1, sticky="w")

        ttk.Label(gen_frame, text="หน่วงเวลาก่อนเริ่ม (วินาที):").grid(row=1, column=0, sticky="w", padx=8, pady=6)
        self.start_delay_var = tk.StringVar(value="3")
        ttk.Entry(gen_frame, textvariable=self.start_delay_var, width=10).grid(row=1, column=1, sticky="w")

        # ---------------- Status ----------------
        status_frame = ttk.Frame(self.root)
        status_frame.pack(fill="x", padx=10, pady=6)

        self.status_var = tk.StringVar(value="สถานะ: พร้อมทำงาน")
        ttk.Label(status_frame, textvariable=self.status_var, font=("Segoe UI", 10, "bold")).pack(anchor="w")

        self.cycle_progress_var = tk.StringVar(value="รอบที่ทำไปแล้ว: 0")
        ttk.Label(status_frame, textvariable=self.cycle_progress_var).pack(anchor="w")

        # ---------------- Buttons ----------------
        btn_frame = ttk.Frame(self.root)
        btn_frame.pack(fill="x", padx=10, pady=6)

        self.start_btn = ttk.Button(btn_frame, text=f"▶ เริ่มทำงาน ({self.start_hotkey.upper()})", command=self._toggle_run)
        self.start_btn.pack(side="left", expand=True, fill="x", padx=(0, 5))

        self.stop_btn = ttk.Button(btn_frame, text=f"■ หยุดฉุกเฉิน ({self.emergency_hotkey.upper()})", command=self._emergency_stop)
        self.stop_btn.pack(side="left", expand=True, fill="x", padx=(5, 0))

        # ---------------- Log ----------------
        log_frame = ttk.LabelFrame(self.root, text=" บันทึกการทำงาน ")
        log_frame.pack(fill="both", expand=True, padx=10, pady=6)

        self.log_text = tk.Text(log_frame, height=6, state="disabled", wrap="word")
        self.log_text.pack(fill="both", expand=True, padx=6, pady=6)

    # ==================================================================
    # Logging helper
    # ==================================================================
    def _log(self, msg: str):
        timestamp = time.strftime("%H:%M:%S")
        self.log_text.configure(state="normal")
        self.log_text.insert("end", f"[{timestamp}] {msg}\n")
        self.log_text.see("end")
        self.log_text.configure(state="disabled")

    # ==================================================================
    # Mouse position capture
    # ==================================================================
    def _capture_position(self):
        def countdown():
            for i in range(3, 0, -1):
                self.status_var.set(f"สถานะ: ย้ายเมาส์ไปตำแหน่งที่ต้องการ... เหลือ {i} วิ")
                time.sleep(1)
            x, y = pyautogui.position()
            self.captured_pos = (x, y)
            self.pos_x_var.set(str(x))
            self.pos_y_var.set(str(y))
            self.status_var.set("สถานะ: พร้อมทำงาน")
            self._log(f"จับตำแหน่งเมาส์ได้ที่ ({x}, {y})")

        threading.Thread(target=countdown, daemon=True).start()

    # ==================================================================
    # Hotkeys (global, ทำงานได้แม้โปรแกรมไม่ได้โฟกัส)
    # ==================================================================
    def _register_hotkeys(self):
        try:
            keyboard.add_hotkey(self.start_hotkey, self._hotkey_toggle)
            keyboard.add_hotkey(self.emergency_hotkey, self._hotkey_emergency_stop)
        except Exception as e:
            messagebox.showwarning(
                "คำเตือน",
                f"ไม่สามารถลงทะเบียน hotkey ได้ ({e})\n"
                "ลองรันโปรแกรมด้วยสิทธิ์ Administrator"
            )

    def _hotkey_toggle(self):
        # เรียกจาก thread ของ keyboard library ต้อง schedule กลับเข้า main thread ของ tkinter
        self.root.after(0, lambda: self._toggle_run())

    def _hotkey_emergency_stop(self):
        self.root.after(0, lambda: self._emergency_stop())

    # ==================================================================
    # Start / Stop logic
    # ==================================================================
    def _toggle_run(self):
        if self.is_running:
            self._request_stop()
        else:
            self._start_run()

    def _start_run(self):
        if self.is_running:
            return

        if not self.mouse_enabled.get() and not self.key_enabled.get():
            messagebox.showinfo("แจ้งเตือน", "กรุณาเปิดใช้งานอย่างน้อย 1 อย่าง (คลิกเมาส์ หรือ กดคีย์บอร์ด)")
            return

        try:
            cycle_count = int(self.cycle_count_var.get())
        except ValueError:
            messagebox.showerror("ผิดพลาด", "จำนวนรอบต้องเป็นตัวเลข")
            return

        try:
            start_delay = float(self.start_delay_var.get())
        except ValueError:
            messagebox.showerror("ผิดพลาด", "หน่วงเวลาก่อนเริ่มต้องเป็นตัวเลข")
            return

        try:
            mouse_interval = float(self.mouse_interval_var.get())
            key_interval = float(self.key_interval_var.get())
        except ValueError:
            messagebox.showerror("ผิดพลาด", "ความถี่ (interval) ต้องเป็นตัวเลข")
            return

        try:
            x = int(self.pos_x_var.get())
            y = int(self.pos_y_var.get())
        except ValueError:
            messagebox.showerror("ผิดพลาด", "ตำแหน่ง X, Y ต้องเป็นตัวเลข")
            return

        self.is_running = True
        self.stop_event.clear()
        self.start_btn.configure(text=f"■ หยุดทำงาน ({self.start_hotkey.upper()})")
        self.status_var.set("สถานะ: กำลังทำงาน...")
        self._log("เริ่มการทำงาน")

        self.worker_thread = threading.Thread(
            target=self._worker,
            args=(cycle_count, start_delay, x, y, mouse_interval, key_interval),
            daemon=True
        )
        self.worker_thread.start()

    def _request_stop(self):
        self.stop_event.set()
        self._log("สั่งหยุด... รอรอบปัจจุบันทำเสร็จ")

    def _emergency_stop(self):
        self.stop_event.set()
        self.is_running = False
        self.start_btn.configure(text=f"▶ เริ่มทำงาน ({self.start_hotkey.upper()})")
        self.status_var.set("สถานะ: หยุดฉุกเฉิน")
        self._log("!! หยุดฉุกเฉิน !!")

    def _finish_run(self, completed_cycles: int, reason: str):
        self.is_running = False
        self.start_btn.configure(text=f"▶ เริ่มทำงาน ({self.start_hotkey.upper()})")
        self.status_var.set(f"สถานะ: {reason}")
        self.cycle_progress_var.set(f"รอบที่ทำไปแล้ว: {completed_cycles}")
        self._log(f"จบการทำงาน ({reason}) — ทำไปทั้งหมด {completed_cycles} รอบ")

    # ==================================================================
    # Worker thread: ทำงานจริง
    # ==================================================================
    def _worker(self, cycle_count, start_delay, x, y, mouse_interval, key_interval):
        # หน่วงเวลาก่อนเริ่ม พร้อมนับถอยหลัง
        remaining = start_delay
        while remaining > 0 and not self.stop_event.is_set():
            self.root.after(0, self.status_var.set, f"สถานะ: เริ่มใน {remaining:.0f} วินาที...")
            time.sleep(min(1, remaining))
            remaining -= 1

        if self.stop_event.is_set():
            self.root.after(0, self._finish_run, 0, "ยกเลิกก่อนเริ่ม")
            return

        self.root.after(0, self.status_var.set, "สถานะ: กำลังทำงาน...")

        completed = 0
        infinite = cycle_count <= 0
        click_type_label = self.click_type_var.get()
        key_mode_label = self.key_mode_var.get()

        while infinite or completed < cycle_count:
            if self.stop_event.is_set():
                break

            # --- Mouse action ---
            if self.mouse_enabled.get():
                try:
                    pyautogui.moveTo(x, y, duration=0.1)
                    if "ขวา" in click_type_label:
                        pyautogui.click(button="right")
                    elif "ดับเบิล" in click_type_label:
                        pyautogui.doubleClick()
                    else:
                        pyautogui.click(button="left")
                except Exception as e:
                    self.root.after(0, self._log, f"เกิดข้อผิดพลาดตอนคลิก: {e}")

                if self.stop_event.wait(mouse_interval):
                    break

            # --- Keyboard action ---
            if self.key_enabled.get():
                key_value = self.key_text_var.get()
                try:
                    if "พิมพ์ข้อความ" in key_mode_label:
                        keyboard.write(key_value)
                    else:
                        keyboard.press_and_release(key_value)
                except Exception as e:
                    self.root.after(0, self._log, f"เกิดข้อผิดพลาดตอนกดคีย์: {e}")

                if self.stop_event.wait(key_interval):
                    break

            completed += 1
            self.root.after(0, self.cycle_progress_var.set, f"รอบที่ทำไปแล้ว: {completed}")

        reason = "หยุดโดยผู้ใช้" if self.stop_event.is_set() else "ทำครบตามจำนวนรอบแล้ว"
        self.root.after(0, self._finish_run, completed, reason)

    # ==================================================================
    def _on_close(self):
        self.stop_event.set()
        try:
            keyboard.unhook_all_hotkeys()
        except Exception:
            pass
        self.root.destroy()


def main():
    root = tk.Tk()
    style = ttk.Style()
    try:
        style.theme_use("vista")
    except tk.TclError:
        pass
    app = AutoClickKeyApp(root)
    root.mainloop()


if __name__ == "__main__":
    main()