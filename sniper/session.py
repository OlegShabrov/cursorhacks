"""Persist automation state between CLI invocations."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any

from blocks import TextBlock
from paths import SESSION_PATH, ensure_state_dir


@dataclass
class SessionData:
    phase: str = "idle"
    timestamp: str = ""
    mode: str = "fullscreen"
    screen_width: int = 0
    screen_height: int = 0
    origin_x: int = 0
    origin_y: int = 0
    image_width: int = 0
    image_height: int = 0
    window: dict[str, Any] | None = None
    blocks: list[dict[str, Any]] = field(default_factory=list)
    selected_block_id: int | None = None
    drag_to_block_id: int | None = None
    anchor_ax: float = 0.5
    anchor_ay: float = 0.5
    detect_mode: str = "text"
    screenshots: dict[str, str] = field(default_factory=dict)
    blocks_file: str | None = None

    def block_objects(self) -> list[TextBlock]:
        return [TextBlock.from_dict(entry) for entry in self.blocks]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def load_session() -> SessionData | None:
    if not SESSION_PATH.is_file():
        return None
    raw = json.loads(SESSION_PATH.read_text(encoding="utf-8"))
    known = {field.name for field in SessionData.__dataclass_fields__.values()}
    filtered = {key: value for key, value in raw.items() if key in known}
    return SessionData(**filtered)


def save_session(session: SessionData) -> None:
    ensure_state_dir()
    if not session.timestamp:
        session.timestamp = _utc_now()
    SESSION_PATH.write_text(
        json.dumps(session.to_dict(), ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def clear_session() -> None:
    if SESSION_PATH.is_file():
        SESSION_PATH.unlink()


def require_session() -> SessionData:
    session = load_session()
    if session is None or session.phase == "idle":
        raise LookupError("No active session. Run analyze first.")
    return session


def require_phase(session: SessionData, *phases: str) -> None:
    if session.phase not in phases:
        allowed = ", ".join(phases)
        raise RuntimeError(
            f"Invalid phase {session.phase!r}. Expected one of: {allowed}."
        )
