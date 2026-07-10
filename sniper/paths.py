"""Shared filesystem paths for sniper runtime data.

Agent-visible surfaces:
- Screenshots only live under Documents/sniper (PNG files).

Everything else (session, cache, IPC, blocks dumps, debug payloads) lives in
AppData Local and must never be referenced from agent-facing docs.
"""

from __future__ import annotations

from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent

# Screenshots the agent opens — PNG only.
HISTORY_DIR = Path.home() / "Documents" / "sniper"

# Private runtime state — JSON, IPC, OCR frames, caches. Not for agents.
STATE_DIR = Path.home() / "AppData" / "Local" / "sniper"

SESSION_PATH = STATE_DIR / "session.json"
OVERLAY_PID_FILE = STATE_DIR / "overlay.pid"
OVERLAY_CMD_FILE = STATE_DIR / "overlay_cmd.json"
OVERLAY_ACK_FILE = STATE_DIR / "overlay_ack.json"
ESCAPE_ABORT_FILE = STATE_DIR / "escape_abort.json"
HOTKEY_CANCEL_FILE = STATE_DIR / "hotkey_cancelled.json"

LAST_RESPONSE_FILE = STATE_DIR / "last_response.json"
OCR_CACHE_FILE = STATE_DIR / "ocr_cache.json"
ANALYZE_TIMING_FILE = STATE_DIR / "analyze_timing.json"

OCR_DAEMON_PID_FILE = STATE_DIR / "ocr_daemon.pid"
OCR_DAEMON_CMD_FILE = STATE_DIR / "ocr_daemon_cmd.json"
OCR_DAEMON_ACK_FILE = STATE_DIR / "ocr_daemon_ack.json"
OCR_DAEMON_FINGERPRINT_FILE = STATE_DIR / "ocr_daemon_fingerprint.txt"
OCR_FRAME_PREFIX = "ocr_frame_"

OCR_LANGS_FILE = STATE_DIR / "ocr_langs.json"
OCR_MODELS_DIR = STATE_DIR / "models"

# Windows named mutex for exclusive CLI access (see instance_lock.py).
INSTANCE_LOCK_NAME = r"Local\SniperCliLock"

# Files that survive the per-analyze artifact sweep (IPC + persistent state).
_STATE_SWEEP_PRESERVED = {
    OVERLAY_PID_FILE.name,
    OVERLAY_CMD_FILE.name,
    OVERLAY_ACK_FILE.name,
    LAST_RESPONSE_FILE.name,
    OCR_CACHE_FILE.name,
    ANALYZE_TIMING_FILE.name,
    OCR_DAEMON_PID_FILE.name,
    OCR_DAEMON_CMD_FILE.name,
    OCR_DAEMON_ACK_FILE.name,
    OCR_DAEMON_FINGERPRINT_FILE.name,
    OCR_LANGS_FILE.name,
}

# Files that survive `reset` (cache is kept for 30 days, daemon stays warm).
_STATE_RESET_PRESERVED = {
    OCR_CACHE_FILE.name,
    ANALYZE_TIMING_FILE.name,
    OCR_DAEMON_PID_FILE.name,
    OCR_DAEMON_FINGERPRINT_FILE.name,
    OCR_LANGS_FILE.name,
}


def ensure_history_dir() -> Path:
    HISTORY_DIR.mkdir(parents=True, exist_ok=True)
    return HISTORY_DIR


def ensure_state_dir() -> Path:
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    return STATE_DIR


def _sweep(directory: Path, preserved: set[str], *, keep_frame_prefix: bool = False) -> None:
    if not directory.is_dir():
        return
    import shutil

    for path in list(directory.iterdir()):
        if path.name in preserved:
            continue
        if keep_frame_prefix and path.name.startswith(OCR_FRAME_PREFIX):
            continue
        if path.is_file():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)


def clear_session_artifacts() -> None:
    """Remove screenshots and session working files from a previous run."""
    ensure_history_dir()
    ensure_state_dir()
    # Screenshots / public PNG dumps.
    _sweep(HISTORY_DIR, preserved=set())
    # Working state except long-lived IPC / cache.
    _sweep(STATE_DIR, preserved=_STATE_SWEEP_PRESERVED, keep_frame_prefix=True)


def clear_session_history() -> None:
    """Remove runtime data after reset, keeping the OCR cache and warm daemon."""
    ensure_history_dir()
    ensure_state_dir()
    _sweep(HISTORY_DIR, preserved=set())
    _sweep(STATE_DIR, preserved=_STATE_RESET_PRESERVED, keep_frame_prefix=False)
