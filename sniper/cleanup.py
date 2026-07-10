"""Emergency cleanup: overlay process, IPC files, session artifacts."""

from __future__ import annotations

import ctypes
import subprocess
import sys
import time

from paths import (
    ESCAPE_ABORT_FILE,
    HOTKEY_CANCEL_FILE,
    OVERLAY_ACK_FILE,
    OVERLAY_CMD_FILE,
    OVERLAY_PID_FILE,
    SESSION_PATH,
    clear_session_history,
    ensure_state_dir,
)

kernel32 = ctypes.windll.kernel32
PROCESS_TERMINATE = 0x0001
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
STILL_ACTIVE = 259


def _process_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return False
    exit_code = ctypes.c_ulong()
    kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
    kernel32.CloseHandle(handle)
    return exit_code.value == STILL_ACTIVE


def _terminate_pid(pid: int) -> bool:
    if pid <= 0:
        return False
    handle = kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
    if not handle:
        return False
    try:
        return bool(kernel32.TerminateProcess(handle, 1))
    finally:
        kernel32.CloseHandle(handle)


def _read_overlay_pid() -> int | None:
    if not OVERLAY_PID_FILE.is_file():
        return None
    try:
        pid = int(OVERLAY_PID_FILE.read_text(encoding="utf-8").strip())
    except ValueError:
        return None
    return pid if _process_alive(pid) else None


def _kill_overlay_by_commandline() -> None:
    if sys.platform != "win32":
        return
    try:
        subprocess.run(
            [
                "powershell",
                "-NoProfile",
                "-Command",
                "Get-CimInstance Win32_Process "
                "| Where-Object { $_.CommandLine -like '*overlay_server.py*' } "
                "| ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }",
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=8,
        )
    except Exception:
        pass


def kill_overlay_process() -> None:
    pid = _read_overlay_pid()
    if pid is not None:
        _terminate_pid(pid)
        for _ in range(20):
            if not _process_alive(pid):
                break
            time.sleep(0.05)
    _kill_overlay_by_commandline()
    for path in (OVERLAY_PID_FILE, OVERLAY_ACK_FILE, OVERLAY_CMD_FILE):
        if path.is_file():
            path.unlink(missing_ok=True)


def emergency_cleanup(*, clear_session: bool = True) -> None:
    try:
        from overlay_client import stop_overlay

        stop_overlay()
    except Exception:
        kill_overlay_process()

    if clear_session:
        for path in (ESCAPE_ABORT_FILE, HOTKEY_CANCEL_FILE, SESSION_PATH):
            if path.is_file():
                path.unlink(missing_ok=True)
        ensure_state_dir()
