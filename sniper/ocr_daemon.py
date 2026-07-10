"""Persistent OCR daemon: keeps RapidOCR models warm across CLI invocations.

Server: `python ocr_daemon.py --serve` (spawned automatically, detached).
Client: `daemon_recognize(array, origin_x, origin_y)` — returns words or None
on any failure, in which case the caller falls back to in-process OCR.

Protocol (file IPC in STATE_DIR, same style as the overlay):
- request:  ocr_daemon_cmd.json  {"id", "frame", "origin_x", "origin_y"}
            frame is a .npy file with the RGB array to recognize;
- response: ocr_daemon_ack.json  {"id", "ok", "words": [...]}.

The daemon exits by itself after IDLE_SHUTDOWN_SECONDS without requests and
survives `reset` so later sessions start warm.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path

import numpy as np

from paths import (
    OCR_DAEMON_ACK_FILE,
    OCR_DAEMON_CMD_FILE,
    OCR_DAEMON_FINGERPRINT_FILE,
    OCR_DAEMON_PID_FILE,
    OCR_FRAME_PREFIX,
    SCRIPT_DIR,
    STATE_DIR,
    ensure_state_dir,
)

IDLE_SHUTDOWN_SECONDS = 15 * 60
POLL_INTERVAL = 0.01
COLD_RESPONSE_TIMEOUT = 60.0
WARM_RESPONSE_TIMEOUT = 45.0
SPAWN_ACK_TIMEOUT = 15.0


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


def _read_pid() -> int | None:
    if not OCR_DAEMON_PID_FILE.is_file():
        return None
    try:
        pid = int(OCR_DAEMON_PID_FILE.read_text(encoding="utf-8").strip())
    except (ValueError, OSError):
        return None
    return pid if _process_alive(pid) else None


def kill_daemon() -> None:
    pid = _read_pid()
    if pid is not None:
        try:
            import ctypes

            PROCESS_TERMINATE = 0x0001
            handle = ctypes.windll.kernel32.OpenProcess(PROCESS_TERMINATE, False, pid)
            if handle:
                ctypes.windll.kernel32.TerminateProcess(handle, 1)
                ctypes.windll.kernel32.CloseHandle(handle)
        except Exception:
            pass
    OCR_DAEMON_PID_FILE.unlink(missing_ok=True)
    OCR_DAEMON_FINGERPRINT_FILE.unlink(missing_ok=True)


def _write_fingerprint(value: str) -> None:
    OCR_DAEMON_FINGERPRINT_FILE.write_text(value, encoding="utf-8")


def _read_fingerprint() -> str | None:
    if not OCR_DAEMON_FINGERPRINT_FILE.is_file():
        return None
    try:
        return OCR_DAEMON_FINGERPRINT_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _expected_fingerprint() -> str:
    from ocr_langs import load_config

    return str(load_config()["fingerprint"])


def ensure_daemon_running() -> bool:
    expected = _expected_fingerprint()
    if _read_pid() is not None and _read_fingerprint() != expected:
        kill_daemon()
    if _read_pid() is not None:
        return True
    ensure_state_dir()
    OCR_DAEMON_ACK_FILE.unlink(missing_ok=True)
    creationflags = 0
    if sys.platform == "win32":
        creationflags = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    try:
        proc = subprocess.Popen(
            [sys.executable, str(Path(__file__).resolve()), "--serve"],
            cwd=str(SCRIPT_DIR),
            creationflags=creationflags,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
    except OSError:
        return False
    OCR_DAEMON_PID_FILE.write_text(str(proc.pid), encoding="utf-8")
    deadline = time.time() + SPAWN_ACK_TIMEOUT
    while time.time() < deadline:
        if OCR_DAEMON_ACK_FILE.is_file():
            try:
                ack = json.loads(OCR_DAEMON_ACK_FILE.read_text(encoding="utf-8"))
                if ack.get("id") == "startup":
                    return True
            except (json.JSONDecodeError, OSError):
                pass
        if not _process_alive(proc.pid):
            return False
        time.sleep(0.05)
    # Model load may take longer than the ack window; the request wait below
    # has its own generous timeout, so treat a live process as good enough.
    return _process_alive(proc.pid)


def daemon_recognize(array: np.ndarray, origin_x: int, origin_y: int) -> list[dict] | None:
    """Send a frame to the daemon. Returns word dicts or None on failure."""
    was_running = _read_pid() is not None
    if not ensure_daemon_running():
        return None

    request_id = uuid.uuid4().hex
    frame_path = STATE_DIR / f"{OCR_FRAME_PREFIX}{request_id}.npy"
    try:
        np.save(frame_path, np.ascontiguousarray(array))
        OCR_DAEMON_CMD_FILE.write_text(
            json.dumps(
                {
                    "id": request_id,
                    "frame": str(frame_path),
                    "origin_x": int(origin_x),
                    "origin_y": int(origin_y),
                }
            ),
            encoding="utf-8",
        )
        timeout = WARM_RESPONSE_TIMEOUT if was_running else COLD_RESPONSE_TIMEOUT
        deadline = time.time() + timeout
        while time.time() < deadline:
            if OCR_DAEMON_ACK_FILE.is_file():
                try:
                    ack = json.loads(OCR_DAEMON_ACK_FILE.read_text(encoding="utf-8"))
                except (json.JSONDecodeError, OSError):
                    ack = {}
                if ack.get("id") == request_id:
                    if ack.get("ok"):
                        return list(ack.get("words", []))
                    return None
            if _read_pid() is None:
                return None
            time.sleep(POLL_INTERVAL)
        kill_daemon()  # hung daemon: put it down so the next call restarts fresh
        return None
    except OSError:
        return None
    finally:
        frame_path.unlink(missing_ok=True)


def _write_ack(payload: dict) -> None:
    tmp = OCR_DAEMON_ACK_FILE.with_suffix(".tmp")
    tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    tmp.replace(OCR_DAEMON_ACK_FILE)


def _serve() -> None:
    ensure_state_dir()
    OCR_DAEMON_PID_FILE.write_text(str(os.getpid()), encoding="utf-8")

    from ocr_engine import current_fingerprint, recognize_array, reset_pipeline

    reset_pipeline()
    fingerprint = current_fingerprint()
    _write_fingerprint(fingerprint)

    # Warm the models with a tiny frame so the first real request is fast.
    recognize_array(np.full((32, 96, 3), 255, dtype=np.uint8), 0, 0)
    _write_ack({"id": "startup", "ok": True})

    last_activity = time.time()
    last_request_raw = ""
    while True:
        if time.time() - last_activity > IDLE_SHUTDOWN_SECONDS:
            break
        recorded_pid = None
        try:
            recorded_pid = int(OCR_DAEMON_PID_FILE.read_text(encoding="utf-8").strip())
        except (ValueError, OSError):
            pass
        if recorded_pid != os.getpid():
            break  # another daemon took over
        if _read_fingerprint() != fingerprint or _expected_fingerprint() != fingerprint:
            break  # language/model selection changed

        raw = ""
        try:
            if OCR_DAEMON_CMD_FILE.is_file():
                raw = OCR_DAEMON_CMD_FILE.read_text(encoding="utf-8")
        except OSError:
            raw = ""
        if not raw or raw == last_request_raw:
            time.sleep(POLL_INTERVAL)
            continue
        last_request_raw = raw
        last_activity = time.time()

        try:
            request = json.loads(raw)
            request_id = str(request["id"])
        except (json.JSONDecodeError, KeyError):
            continue
        frame_path = Path(str(request.get("frame", "")))
        try:
            array = np.load(frame_path)
            words = recognize_array(
                array,
                int(request.get("origin_x", 0)),
                int(request.get("origin_y", 0)),
            )
            _write_ack(
                {
                    "id": request_id,
                    "ok": True,
                    "words": [word.to_dict() for word in words],
                }
            )
        except Exception as exc:
            _write_ack({"id": request_id, "ok": False, "error": str(exc)})
        finally:
            frame_path.unlink(missing_ok=True)

    OCR_DAEMON_PID_FILE.unlink(missing_ok=True)
    OCR_DAEMON_FINGERPRINT_FILE.unlink(missing_ok=True)


if __name__ == "__main__":
    if "--serve" in sys.argv:
        _serve()
    else:
        print("Usage: python ocr_daemon.py --serve", file=sys.stderr)
        raise SystemExit(2)
