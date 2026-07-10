"""User-initiated abort via Escape or hotkey cancel."""

from __future__ import annotations

import json
import time
from pathlib import Path

from paths import ESCAPE_ABORT_FILE, HOTKEY_CANCEL_FILE, ensure_state_dir


class UserAbortedError(RuntimeError):
    def __init__(self, message: str = "Operation interrupted by user (Escape).") -> None:
        super().__init__(message)
        self.message = message


def clear_abort_state() -> None:
    ensure_state_dir()
    for path in (ESCAPE_ABORT_FILE, HOTKEY_CANCEL_FILE):
        if path.is_file():
            path.unlink()


def signal_escape_abort(source: str = "keyboard") -> None:
    ensure_state_dir()
    ESCAPE_ABORT_FILE.write_text(
        json.dumps(
            {
                "aborted": True,
                "source": source,
                "message": "Operation interrupted by user (Escape).",
                "timestamp": time.time(),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def signal_hotkey_cancel() -> None:
    ensure_state_dir()
    HOTKEY_CANCEL_FILE.write_text(
        json.dumps(
            {
                "cancelled": True,
                "message": "Hotkey countdown cancelled by user.",
                "timestamp": time.time(),
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )


def read_abort_reason() -> dict | None:
    if ESCAPE_ABORT_FILE.is_file():
        try:
            return json.loads(ESCAPE_ABORT_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"message": "Operation interrupted by user (Escape)."}
    if HOTKEY_CANCEL_FILE.is_file():
        try:
            return json.loads(HOTKEY_CANCEL_FILE.read_text(encoding="utf-8"))
        except json.JSONDecodeError:
            return {"message": "Hotkey countdown cancelled by user."}
    return None


def check_user_abort() -> dict | None:
    return read_abort_reason()


def raise_if_aborted() -> None:
    reason = read_abort_reason()
    if reason is not None:
        from cleanup import emergency_cleanup

        emergency_cleanup(clear_session=False)
        message = str(reason.get("message", "Operation interrupted by user."))
        raise UserAbortedError(message)
