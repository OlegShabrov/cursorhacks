#!/usr/bin/env python3
"""Topmost overlay: red border, ripple, hotkey countdown, Escape hook."""

from __future__ import annotations

import json
import sys
import tkinter as tk
from pathlib import Path

import ctypes
from ctypes import wintypes

SCRIPT_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPT_DIR))

from abort_user import signal_escape_abort, signal_hotkey_cancel  # noqa: E402
from paths import (  # noqa: E402
    OVERLAY_ACK_FILE,
    OVERLAY_CMD_FILE,
    OVERLAY_PID_FILE,
    ensure_state_dir,
)

BORDER_COLOR = "#FF2D2D"
BORDER_WIDTH = 6
RIPPLE_COLOR = "#FF5533"
PANEL_BG = "#1A1A1A"
KEY_BG = "#2E2E2E"
KEY_BORDER = "#888888"
ACCENT = "#FF5533"
POLL_MS = 30

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
VK_ESCAPE = 0x1B

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong

APP: "OverlayApp | None" = None


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)


@HOOKPROC
def _keyboard_hook_proc(n_code: int, w_param: wintypes.WPARAM, l_param: wintypes.LPARAM) -> int:
    if n_code >= 0 and w_param == WM_KEYDOWN:
        kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        if kb.vkCode == VK_ESCAPE and APP is not None:
            APP.on_escape_pressed()
    return user32.CallNextHookEx(None, n_code, w_param, l_param)


def _screen_bounds() -> tuple[int, int, int, int]:
    left = user32.GetSystemMetrics(76)
    top = user32.GetSystemMetrics(77)
    width = user32.GetSystemMetrics(78)
    height = user32.GetSystemMetrics(79)
    if width <= 0 or height <= 0:
        width = user32.GetSystemMetrics(0)
        height = user32.GetSystemMetrics(1)
        left, top = 0, 0
    return left, top, width, height


def _write_ack(cmd: str) -> None:
    ensure_state_dir()
    OVERLAY_ACK_FILE.write_text(json.dumps({"cmd": cmd, "ts": __import__("time").time()}), encoding="utf-8")


class OverlayApp:
    def __init__(self) -> None:
        global APP
        APP = self

        self.last_cmd_ts = 0.0
        self.visible = True
        self.border_enabled = False
        self.clickthrough_enabled = True
        self.hwnd = 0
        self.ripple_items: list[int] = []
        self.ripple_job: str | None = None
        self.hotkey_keys: list[str] = []
        self.hotkey_remaining = 0
        self.hotkey_job: str | None = None
        self.analyze_progress_active = False
        self.analyze_progress_current = 0.0
        self.analyze_progress_target = 0.0
        self.analyze_progress_job: str | None = None
        self.hook_handle = None

        self.root = tk.Tk()
        self.root.title("sniper_overlay")
        self.root.overrideredirect(True)
        self.root.attributes("-topmost", True)
        self.root.configure(bg="black")
        self.root.wm_attributes("-transparentcolor", "black")

        left, top, width, height = _screen_bounds()
        self.screen_left = left
        self.screen_top = top
        self.screen_width = width
        self.screen_height = height
        self.root.geometry(f"{width}x{height}+{left}+{top}")

        self.canvas = tk.Canvas(
            self.root,
            width=width,
            height=height,
            bg="black",
            highlightthickness=0,
            bd=0,
        )
        self.canvas.pack(fill="both", expand=True)

        inset = BORDER_WIDTH // 2
        self.border_items = [
            self.canvas.create_rectangle(
                inset,
                inset,
                width - inset,
                height - inset,
                outline=BORDER_COLOR,
                width=BORDER_WIDTH,
                state="hidden",
            )
        ]

        self.hwnd = self.root.winfo_id()
        self.root.update_idletasks()
        self._apply_clickthrough(True)
        self._install_keyboard_hook()
        self.root.after(POLL_MS, self._poll_commands)

    def _install_keyboard_hook(self) -> None:
        self.hook_handle = user32.SetWindowsHookExW(WH_KEYBOARD_LL, _keyboard_hook_proc, kernel32.GetModuleHandleW(None), 0)

    def _apply_clickthrough(self, enabled: bool) -> None:
        self.clickthrough_enabled = enabled
        gwl_exstyle = -20
        ws_ex_layered = 0x00080000
        ws_ex_transparent = 0x00000020
        ws_ex_toolwindow = 0x00000080
        lwa_colorkey = 0x00000001
        styles = user32.GetWindowLongW(self.hwnd, gwl_exstyle)
        if enabled:
            styles |= ws_ex_layered | ws_ex_transparent | ws_ex_toolwindow
        else:
            styles = (styles | ws_ex_layered | ws_ex_toolwindow) & ~ws_ex_transparent
        user32.SetWindowLongW(self.hwnd, gwl_exstyle, styles)
        user32.SetLayeredWindowAttributes(self.hwnd, 0x000000, 0, lwa_colorkey)

    def _teardown(self) -> None:
        self._clear_ripple()
        self._clear_hotkey_ui()
        self._clear_analyze_progress()
        self._set_border(False)
        self.visible = False
        try:
            self.root.withdraw()
        except Exception:
            pass
        if self.hook_handle:
            user32.UnhookWindowsHookEx(self.hook_handle)
            self.hook_handle = None
        if OVERLAY_PID_FILE.is_file():
            OVERLAY_PID_FILE.unlink(missing_ok=True)

    def on_escape_pressed(self) -> None:
        signal_escape_abort("escape")
        if self.hotkey_remaining > 0:
            self._finish_hotkey_countdown(cancelled=True, source="escape")
        self._teardown()
        self.root.after(10, self.root.destroy)

    def _set_border(self, enabled: bool) -> None:
        self.border_enabled = enabled
        state = "normal" if enabled and self.visible else "hidden"
        for item in self.border_items:
            self.canvas.itemconfigure(item, state=state)

    def _hide_for_capture(self) -> None:
        self.visible = False
        self.root.withdraw()

    def _show_after_capture(self) -> None:
        self.visible = True
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self._set_border(self.border_enabled)
        if self.hotkey_remaining > 0:
            self._draw_hotkey_ui()

    def _clear_ripple(self) -> None:
        for item in self.ripple_items:
            self.canvas.delete(item)
        self.ripple_items.clear()
        if self.ripple_job is not None:
            self.root.after_cancel(self.ripple_job)
            self.ripple_job = None

    def _finish_ripple(self) -> None:
        self._clear_ripple()
        _write_ack("ripple_done")

    def _animate_ripple(self, x: int, y: int, step: int = 0) -> None:
        if step == 0:
            self._clear_ripple()
        if step > 10:
            self.ripple_job = self.root.after(60, self._finish_ripple)
            return
        radius = 8 + step * 11
        width = max(1, 10 - step)
        item = self.canvas.create_oval(
            x - radius,
            y - radius,
            x + radius,
            y + radius,
            outline=RIPPLE_COLOR,
            width=width,
        )
        self.ripple_items.append(item)
        self.ripple_job = self.root.after(35, lambda: self._animate_ripple(x, y, step + 1))

    def _clear_hotkey_ui(self) -> None:
        self.canvas.delete("hotkey_ui")
        if self.hotkey_job is not None:
            self.root.after_cancel(self.hotkey_job)
            self.hotkey_job = None
        self.hotkey_remaining = 0
        self.hotkey_keys = []
        self._apply_clickthrough(True)

    def _clear_analyze_progress(self) -> None:
        self.canvas.delete("analyze_progress")
        if self.analyze_progress_job is not None:
            self.root.after_cancel(self.analyze_progress_job)
            self.analyze_progress_job = None
        self.analyze_progress_active = False
        self.analyze_progress_current = 0.0
        self.analyze_progress_target = 0.0

    def _draw_analyze_progress_line(self) -> None:
        self.canvas.delete("analyze_progress")
        x = int(self.analyze_progress_current * self.screen_width)
        self.canvas.create_line(
            x,
            0,
            x,
            self.screen_height,
            fill=ACCENT,
            width=4,
            tags="analyze_progress",
        )

    def _start_analyze_progress(self) -> None:
        self._clear_analyze_progress()
        self.analyze_progress_active = True
        self.analyze_progress_current = 0.0
        self.analyze_progress_target = 0.0
        self.visible = True
        self.root.deiconify()
        self.root.attributes("-topmost", True)
        self._apply_clickthrough(True)
        self._draw_analyze_progress_line()
        self._tick_analyze_progress()

    def _set_analyze_progress(self, fraction: float) -> None:
        self.analyze_progress_target = max(0.0, min(1.0, float(fraction)))
        if not self.analyze_progress_active:
            self._start_analyze_progress()

    def _tick_analyze_progress(self) -> None:
        if not self.analyze_progress_active:
            return
        delta = self.analyze_progress_target - self.analyze_progress_current
        if abs(delta) > 0.002:
            self.analyze_progress_current += delta * 0.22
        else:
            self.analyze_progress_current = self.analyze_progress_target
        self._draw_analyze_progress_line()
        self.analyze_progress_job = self.root.after(16, self._tick_analyze_progress)

    def _stop_analyze_progress(self) -> None:
        if not self.analyze_progress_active:
            self._clear_analyze_progress()
            return
        self.analyze_progress_target = 1.0
        self.analyze_progress_current = 1.0
        self._draw_analyze_progress_line()
        self.root.after(120, self._clear_analyze_progress)

    def _draw_hotkey_ui(self) -> None:
        self.canvas.delete("hotkey_ui")
        cx = self.screen_width // 2
        cy = self.screen_height // 2
        panel_w = min(760, self.screen_width - 80)
        panel_h = 220
        x0 = cx - panel_w // 2
        y0 = cy - panel_h // 2
        x1 = cx + panel_w // 2
        y1 = cy + panel_h // 2
        self.canvas.create_rectangle(
            x0, y0, x1, y1, fill=PANEL_BG, outline=ACCENT, width=3, tags="hotkey_ui"
        )
        self.canvas.create_text(
            cx,
            y0 + 28,
            text="Hotkey",
            fill="white",
            font=("Segoe UI", 18, "bold"),
            tags="hotkey_ui",
        )

        labels = self.hotkey_keys
        box_w, box_h, gap = 96, 54, 18
        plus_w = 24
        total_w = len(labels) * box_w + max(0, len(labels) - 1) * (gap + plus_w)
        start_x = cx - total_w // 2
        y_box = cy - 24
        x_cursor = start_x
        for index, label in enumerate(labels):
            if index > 0:
                self.canvas.create_text(
                    x_cursor + plus_w // 2,
                    y_box + box_h // 2,
                    text="+",
                    fill="#DDDDDD",
                    font=("Segoe UI", 24, "bold"),
                    tags="hotkey_ui",
                )
                x_cursor += plus_w
            self.canvas.create_rectangle(
                x_cursor,
                y_box,
                x_cursor + box_w,
                y_box + box_h,
                fill=KEY_BG,
                outline=KEY_BORDER,
                width=2,
                tags="hotkey_ui",
            )
            self.canvas.create_text(
                x_cursor + box_w // 2,
                y_box + box_h // 2,
                text=label,
                fill="white",
                font=("Segoe UI", 16, "bold"),
                tags="hotkey_ui",
            )
            x_cursor += box_w + gap

        self.canvas.create_text(
            cx,
            y1 - 78,
            text=str(self.hotkey_remaining),
            fill=ACCENT,
            font=("Segoe UI", 42, "bold"),
            tags="hotkey_ui",
        )
        self.canvas.create_text(
            cx,
            y1 - 38,
            text="Esc — cancel",
            fill="#BBBBBB",
            font=("Segoe UI", 11),
            tags="hotkey_ui",
        )
        btn_w, btn_h = 140, 40
        bx0 = cx - btn_w // 2
        by0 = y1 - 30
        bx1 = bx0 + btn_w
        by1 = by0 + btn_h
        self.canvas.create_rectangle(
            bx0, by0, bx1, by1, fill="#3A1010", outline="#FF6666", width=2, tags=("hotkey_ui", "hotkey_cancel")
        )
        self.canvas.create_text(
            cx,
            by0 + btn_h // 2,
            text="Cancel",
            fill="white",
            font=("Segoe UI", 13, "bold"),
            tags=("hotkey_ui", "hotkey_cancel"),
        )
        self.canvas.tag_bind("hotkey_cancel", "<Button-1>", lambda _event: self._on_cancel_button())

    def _on_cancel_button(self) -> None:
        signal_hotkey_cancel()
        self._finish_hotkey_countdown(cancelled=True, source="button")

    def _start_hotkey_countdown(self, keys: list[str], seconds: int) -> None:
        self._clear_hotkey_ui()
        self.hotkey_keys = keys
        self.hotkey_remaining = seconds
        self._apply_clickthrough(False)
        self._draw_hotkey_ui()
        self._tick_hotkey_countdown()

    def _tick_hotkey_countdown(self) -> None:
        if self.hotkey_remaining <= 0:
            self._finish_hotkey_countdown(cancelled=False)
            return
        self._draw_hotkey_ui()
        self.hotkey_remaining -= 1
        if self.hotkey_remaining <= 0:
            self.hotkey_job = self.root.after(900, self._tick_hotkey_countdown)
        else:
            self.hotkey_job = self.root.after(1000, self._tick_hotkey_countdown)

    def _finish_hotkey_countdown(self, *, cancelled: bool, source: str = "button") -> None:
        if self.hotkey_job is not None:
            self.root.after_cancel(self.hotkey_job)
            self.hotkey_job = None
        self._clear_hotkey_ui()
        if cancelled:
            if source == "button":
                _write_ack("countdown_cancelled")
            else:
                _write_ack("countdown_aborted")
        else:
            _write_ack("countdown_done")

    def _handle_command(self, payload: dict) -> None:
        cmd = str(payload.get("cmd", ""))
        if cmd == "show_border":
            self._set_border(True)
            _write_ack("show_border")
        elif cmd == "hide_border":
            self._set_border(False)
            _write_ack("hide_border")
        elif cmd == "hide_all":
            self._clear_ripple()
            self._clear_hotkey_ui()
            self._clear_analyze_progress()
            self._set_border(False)
            _write_ack("hide_all")
        elif cmd == "capture_hide":
            self._hide_for_capture()
            _write_ack("capture_hidden")
        elif cmd == "capture_show":
            self._show_after_capture()
            _write_ack("capture_shown")
        elif cmd == "ripple":
            x = int(payload.get("x", 0))
            y = int(payload.get("y", 0))
            self._animate_ripple(x, y)
        elif cmd == "hotkey_countdown":
            keys = [str(key) for key in payload.get("keys", [])]
            seconds = int(payload.get("seconds", 5))
            self._start_hotkey_countdown(keys, seconds)
            _write_ack("countdown_started")
        elif cmd == "analyze_progress_start":
            self._start_analyze_progress()
            _write_ack("analyze_progress_started")
        elif cmd == "analyze_progress":
            self._set_analyze_progress(float(payload.get("progress", 0.0)))
            _write_ack("analyze_progress_updated")
        elif cmd == "analyze_progress_stop":
            self._stop_analyze_progress()
            _write_ack("analyze_progress_stopped")
        elif cmd == "shutdown":
            _write_ack("shutdown")
            self._teardown()
            self.root.after(10, self.root.destroy)

    def _poll_commands(self) -> None:
        if OVERLAY_CMD_FILE.is_file():
            try:
                payload = json.loads(OVERLAY_CMD_FILE.read_text(encoding="utf-8"))
                ts = float(payload.get("ts", 0))
                if ts > self.last_cmd_ts:
                    self.last_cmd_ts = ts
                    self._handle_command(payload)
            except (json.JSONDecodeError, ValueError, TypeError):
                pass
        self.root.after(POLL_MS, self._poll_commands)

    def run(self) -> None:
        _write_ack("ready")
        self.root.mainloop()
        if self.hook_handle:
            user32.UnhookWindowsHookEx(self.hook_handle)


def main() -> int:
    ensure_state_dir()
    OVERLAY_PID_FILE.write_text(str(__import__("os").getpid()), encoding="utf-8")
    app = OverlayApp()
    app.run()
    OVERLAY_PID_FILE.unlink(missing_ok=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
