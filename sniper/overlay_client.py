"""Fullscreen agent overlay: red border, click ripple, hotkey countdown (hidden during capture)."""

from __future__ import annotations

import json
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

from paths import (
    ANALYZE_TIMING_FILE,
    OVERLAY_ACK_FILE,
    OVERLAY_CMD_FILE,
    OVERLAY_PID_FILE,
    SCRIPT_DIR,
    ensure_state_dir,
)

SERVER_SCRIPT = SCRIPT_DIR / "overlay_server.py"

MOVE_DURATION_SECONDS = 3.0
HOTKEY_COUNTDOWN_SECONDS = 5


def _read_pid() -> int | None:
    if not OVERLAY_PID_FILE.is_file():
        return None
    try:
        pid = int(OVERLAY_PID_FILE.read_text(encoding="utf-8").strip())
    except ValueError:
        return None
    return pid if _process_alive(pid) else None


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        import ctypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        handle = ctypes.windll.kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return False
        exit_code = ctypes.c_ulong()
        ctypes.windll.kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
        ctypes.windll.kernel32.CloseHandle(handle)
        return exit_code.value == 259  # STILL_ACTIVE
    except Exception:
        return False


def ensure_overlay_running() -> None:
    if _read_pid() is not None:
        return
    ensure_state_dir()
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    proc = subprocess.Popen(
        [sys.executable, str(SERVER_SCRIPT)],
        cwd=str(SCRIPT_DIR),
        creationflags=creationflags,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    OVERLAY_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    for _ in range(40):
        if OVERLAY_ACK_FILE.is_file():
            return
        time.sleep(0.05)


def _send_command(command: str, **params: object) -> None:
    ensure_overlay_running()
    payload = {"cmd": command, "ts": time.time(), **params}
    OVERLAY_CMD_FILE.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")


def _wait_ack(expected_cmd: str, timeout: float = 2.0) -> bool:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if OVERLAY_ACK_FILE.is_file():
            try:
                ack = json.loads(OVERLAY_ACK_FILE.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                ack = {}
            if ack.get("cmd") == expected_cmd:
                return True
        time.sleep(0.01)
    return False


def show_agent_border() -> None:
    _send_command("show_border")
    _wait_ack("show_border", timeout=1.5)


def hide_agent_border() -> None:
    pid = _read_pid()
    if pid is None:
        return
    _send_command("hide_border")
    _wait_ack("hide_border", timeout=1.5)


def clear_overlay_chrome() -> None:
    pid = _read_pid()
    if pid is None:
        return
    _send_command("hide_all")
    _wait_ack("hide_all", timeout=1.5)


def stop_overlay() -> None:
    """Hide all chrome, shutdown overlay window, force-kill overlay process."""
    pid = _read_pid()
    if pid is not None:
        try:
            _send_command("hide_all")
            _wait_ack("hide_all", timeout=0.8)
        except Exception:
            pass
        try:
            _send_command("shutdown")
            _wait_ack("shutdown", timeout=1.5)
        except Exception:
            pass
    from cleanup import kill_overlay_process

    kill_overlay_process()


def reclaim_stale_overlay() -> None:
    """Kill leftover overlay from a previous crashed or interrupted run."""
    from cleanup import kill_overlay_process

    if OVERLAY_PID_FILE.is_file() or _read_pid() is not None:
        kill_overlay_process()
        return
    if sys.platform == "win32":
        try:
            result = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "(Get-CimInstance Win32_Process "
                    "| Where-Object { $_.CommandLine -like '*overlay_server.py*' }).Count",
                ],
                capture_output=True,
                text=True,
                timeout=5,
            )
            if result.stdout.strip().isdigit() and int(result.stdout.strip()) > 0:
                kill_overlay_process()
        except Exception:
            pass


def play_click_ripple(x: int, y: int) -> None:
    _send_command("ripple", x=x, y=y)
    _wait_ack("ripple_done", timeout=1.5)


def run_hotkey_countdown(keys: list[str], *, seconds: int = HOTKEY_COUNTDOWN_SECONDS) -> str:
    """Return countdown_done, countdown_cancelled, countdown_aborted, or timeout."""
    from abort_user import read_abort_reason

    _send_command("hotkey_countdown", keys=keys, seconds=seconds)
    _wait_ack("countdown_started", timeout=1.5)
    deadline = time.time() + seconds + 3.0
    while time.time() < deadline:
        reason = read_abort_reason()
        if reason and "Escape" in str(reason.get("message", "")):
            return "countdown_aborted"
        if OVERLAY_ACK_FILE.is_file():
            try:
                ack = json.loads(OVERLAY_ACK_FILE.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                ack = {}
            cmd = str(ack.get("cmd", ""))
            if cmd == "countdown_done":
                return "countdown_done"
            if cmd == "countdown_cancelled":
                return "countdown_cancelled"
            if cmd == "countdown_aborted":
                return "countdown_aborted"
        time.sleep(0.05)
    return "timeout"


@contextmanager
def hidden_for_capture():
    pid = _read_pid()
    if pid is None:
        yield
        return
    _send_command("capture_hide")
    _wait_ack("capture_hidden", timeout=1.5)
    try:
        yield
    finally:
        _send_command("capture_show")
        _wait_ack("capture_shown", timeout=1.5)


def sync_agent_chrome(active: bool) -> None:
    if active:
        show_agent_border()
    else:
        hide_agent_border()


def _send_analyze_progress(progress: float) -> None:
    _send_command("analyze_progress", progress=progress)


DEFAULT_ANALYZE_SECONDS = 8.0
MIN_ANALYZE_SECONDS = 1.5


def _load_expected_seconds() -> float:
    try:
        data = json.loads(ANALYZE_TIMING_FILE.read_text(encoding="utf-8"))
        return max(MIN_ANALYZE_SECONDS, float(data["expected_seconds"]))
    except (OSError, ValueError, KeyError, json.JSONDecodeError):
        return DEFAULT_ANALYZE_SECONDS


def _store_expected_seconds(actual: float) -> None:
    # Exponential moving average keeps the pace estimate close to reality
    # without jumping wildly between cached and uncached runs.
    previous = _load_expected_seconds()
    blended = previous * 0.5 + actual * 0.5
    try:
        ensure_state_dir()
        ANALYZE_TIMING_FILE.write_text(
            json.dumps({"expected_seconds": round(max(MIN_ANALYZE_SECONDS, blended), 3)}),
            encoding="utf-8",
        )
    except OSError:
        pass


@contextmanager
def analyze_progress():
    """Show a full-height vertical scan line while OCR/analysis runs.

    The line is paced by the expected duration (EMA of previous runs), so it
    moves evenly instead of racing to 80% and stalling. Real checkpoints from
    the pipeline can only push it forward.
    """
    ensure_overlay_running()
    _send_command("analyze_progress_start")
    _wait_ack("analyze_progress_started", timeout=1.5)
    expected = _load_expected_seconds()
    started = time.monotonic()
    state = {"value": 0.0, "stop": False}

    def _pace_value(elapsed: float) -> float:
        # Reach 0.90 at the expected finish time (slight ease-out), then crawl
        # slowly towards 0.97 while the run overshoots the estimate.
        fraction = elapsed / expected
        if fraction <= 1.0:
            return 0.90 * (1.0 - (1.0 - fraction) ** 1.5)
        return min(0.97, 0.90 + (elapsed - expected) * 0.01)

    def _creep() -> None:
        while not state["stop"]:
            paced = _pace_value(time.monotonic() - started)
            if paced > state["value"]:
                state["value"] = paced
                _send_analyze_progress(state["value"])
            time.sleep(0.05)

    thread = threading.Thread(target=_creep, daemon=True)
    thread.start()

    def set_progress(fraction: float) -> None:
        state["value"] = max(state["value"], min(1.0, float(fraction)))
        _send_analyze_progress(state["value"])

    try:
        yield set_progress
    finally:
        state["stop"] = True
        thread.join(timeout=0.2)
        _store_expected_seconds(time.monotonic() - started)
        set_progress(1.0)
        _send_command("analyze_progress_stop")
        _wait_ack("analyze_progress_stopped", timeout=1.5)
