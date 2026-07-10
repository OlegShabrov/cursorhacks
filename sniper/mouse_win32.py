"""Mouse control through Win32 API.

Cursor movement is always smooth — teleportation is forbidden.
"""

from __future__ import annotations

import ctypes
import time

user32 = ctypes.windll.user32

MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_WHEEL = 0x0800
VK_SHIFT = 0x10
KEYEVENTF_KEYUP = 0x0002
WHEEL_DELTA = 120
MOVE_DURATION_SECONDS = 3.0


class POINT(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


def cursor_position() -> tuple[int, int]:
    point = POINT()
    user32.GetCursorPos(ctypes.byref(point))
    return int(point.x), int(point.y)


def _set_cursor(x: int, y: int) -> None:
    user32.SetCursorPos(int(x), int(y))


def _ease_in_out(t: float) -> float:
    if t < 0.5:
        return 2 * t * t
    return 1 - pow(-2 * t + 2, 2) / 2


def move_to_smooth(
    x: int,
    y: int,
    *,
    duration: float = MOVE_DURATION_SECONDS,
    steps_per_second: int = 60,
) -> None:
    start_x, start_y = cursor_position()
    if start_x == x and start_y == y:
        return
    steps = max(20, int(duration * steps_per_second))
    for step in range(1, steps + 1):
        from abort_user import raise_if_aborted

        raise_if_aborted()
        t = _ease_in_out(step / steps)
        xi = int(start_x + (x - start_x) * t)
        yi = int(start_y + (y - start_y) * t)
        _set_cursor(xi, yi)
        time.sleep(duration / steps)


def _left_click() -> None:
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)


def _wheel_data(delta: int) -> int:
    return ctypes.c_uint32(delta).value


def _shift_down() -> None:
    user32.keybd_event(VK_SHIFT, 0, 0, 0)


def _shift_up() -> None:
    user32.keybd_event(VK_SHIFT, 0, KEYEVENTF_KEYUP, 0)


def scroll_wheel(
    direction: str,
    *,
    steps: int = 3,
    pause_ms: int = 50,
) -> None:
    """Scroll vertically (up/down) or horizontally via Shift+wheel (left/right)."""
    from abort_user import raise_if_aborted

    normalized = direction.strip().lower()
    if steps < 1:
        raise ValueError("steps must be at least 1")

    if normalized in {"up", "down"}:
        delta = WHEEL_DELTA if normalized == "up" else -WHEEL_DELTA
        for _ in range(steps):
            raise_if_aborted()
            user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, _wheel_data(delta), 0)
            time.sleep(pause_ms / 1000.0)
        return

    if normalized in {"left", "right"}:
        # Physical Shift+wheel: up -> left, down -> right in most Windows apps.
        delta = WHEEL_DELTA if normalized == "left" else -WHEEL_DELTA
        _shift_down()
        try:
            for _ in range(steps):
                raise_if_aborted()
                user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, _wheel_data(delta), 0)
                time.sleep(pause_ms / 1000.0)
        finally:
            _shift_up()
        return

    raise ValueError(f"Unsupported scroll direction: {direction!r}. Use up, down, left, or right.")


def scroll_at(
    x: int,
    y: int,
    direction: str,
    *,
    steps: int = 3,
    pause_ms: int = 50,
    move_pause_ms: int = 50,
    move_duration: float = MOVE_DURATION_SECONDS,
) -> tuple[int, int]:
    move_to_smooth(x, y, duration=move_duration)
    time.sleep(move_pause_ms / 1000.0)
    scroll_wheel(direction, steps=steps, pause_ms=pause_ms)
    return cursor_position()


def click_at(
    x: int,
    y: int,
    *,
    pause_ms: int = 50,
    move_duration: float = MOVE_DURATION_SECONDS,
) -> tuple[int, int]:
    move_to_smooth(x, y, duration=move_duration)
    time.sleep(pause_ms / 1000.0)
    _left_click()
    try:
        from overlay_client import play_click_ripple

        play_click_ripple(x, y)
    except Exception:
        pass
    return cursor_position()


def double_click_at(
    x: int,
    y: int,
    *,
    pause_ms: int = 50,
    between_clicks_ms: int | None = None,
    move_duration: float = MOVE_DURATION_SECONDS,
) -> tuple[int, int]:
    move_to_smooth(x, y, duration=move_duration)
    time.sleep(pause_ms / 1000.0)
    interval_ms = between_clicks_ms
    if interval_ms is None:
        interval_ms = max(30, int(user32.GetDoubleClickTime()) // 4)
    _left_click()
    time.sleep(interval_ms / 1000.0)
    _left_click()
    try:
        from overlay_client import play_click_ripple

        play_click_ripple(x, y)
    except Exception:
        pass
    return cursor_position()


def drag_from_to(
    x1: int,
    y1: int,
    x2: int,
    y2: int,
    *,
    steps: int = 24,
    step_pause_ms: int = 12,
    hold_ms: int = 80,
    move_duration: float = MOVE_DURATION_SECONDS,
) -> tuple[int, int]:
    move_to_smooth(x1, y1, duration=move_duration)
    time.sleep(hold_ms / 1000.0)
    user32.mouse_event(MOUSEEVENTF_LEFTDOWN, 0, 0, 0, 0)
    time.sleep(hold_ms / 1000.0)
    for step in range(1, steps + 1):
        from abort_user import raise_if_aborted

        raise_if_aborted()
        t = step / steps
        xi = int(x1 + (x2 - x1) * t)
        yi = int(y1 + (y2 - y1) * t)
        _set_cursor(xi, yi)
        time.sleep(step_pause_ms / 1000.0)
    user32.mouse_event(MOUSEEVENTF_LEFTUP, 0, 0, 0, 0)
    try:
        from overlay_client import play_click_ripple

        play_click_ripple(x2, y2)
    except Exception:
        pass
    return cursor_position()
