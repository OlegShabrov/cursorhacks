"""Win32 helpers: enumerate windows, focus, and read screen-space bounds."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

SW_RESTORE = 9
SW_MINIMIZE = 6
SW_SHOWMAXIMIZED = 3
WM_CLOSE = 0x0010


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    title: str
    left: int
    top: int
    width: int
    height: int

    @property
    def right(self) -> int:
        return self.left + self.width

    @property
    def bottom(self) -> int:
        return self.top + self.height


GW_OWNER = 4
GWL_STYLE = -16
GWL_EXSTYLE = -20
WS_VISIBLE = 0x10000000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000

_SYSTEM_WINDOW_TITLES = frozenset(
    {
        "Microsoft Text Input Application",
        "Windows Input Experience",
    }
)


def _root_owner(hwnd: int) -> int:
    current = int(hwnd)
    while True:
        owner = int(user32.GetWindow(current, GW_OWNER))
        if owner == 0:
            return current
        current = owner


def _window_title(hwnd: int) -> str:
    current = int(hwnd)
    seen: set[int] = set()
    while current and current not in seen:
        seen.add(current)
        length = user32.GetWindowTextLengthW(current)
        if length > 0:
            buffer = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(current, buffer, length + 1)
            title = buffer.value.strip()
            if title:
                return title
        current = int(user32.GetWindow(current, GW_OWNER))
    return ""


def _is_task_switcher_window(hwnd: int) -> bool:
    """Match windows that appear in Alt+Tab / Task View, not invisible chrome."""
    if not user32.IsWindowVisible(hwnd):
        return False

    style = user32.GetWindowLongW(hwnd, GWL_STYLE)
    if (style & WS_VISIBLE) == 0:
        return False

    ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
    if (ex_style & WS_EX_TOOLWINDOW) and not (ex_style & WS_EX_APPWINDOW):
        return False

    owner = int(user32.GetWindow(hwnd, GW_OWNER))
    if owner != 0 and not (ex_style & WS_EX_APPWINDOW):
        return False

    rect = wintypes.RECT()
    if not user32.IsIconic(hwnd):
        if not user32.GetWindowRect(hwnd, ctypes.byref(rect)):
            return False
        width = rect.right - rect.left
        height = rect.bottom - rect.top
        if width < 40 or height < 40:
            return False

    title = _window_title(hwnd)
    if not title or title in _SYSTEM_WINDOW_TITLES:
        return False

    return True


def _foreground_hwnd() -> int:
    return int(user32.GetForegroundWindow())


def list_windows() -> list[WindowInfo]:
    items: list[WindowInfo] = []
    seen_hwnds: set[int] = set()

    def callback(hwnd: int, _lparam: int) -> bool:
        if not _is_task_switcher_window(hwnd):
            return True
        hwnd = int(hwnd)
        if hwnd in seen_hwnds:
            return True
        seen_hwnds.add(hwnd)
        rect = wintypes.RECT()
        user32.GetWindowRect(hwnd, ctypes.byref(rect))
        items.append(
            WindowInfo(
                hwnd=hwnd,
                title=_window_title(hwnd),
                left=int(rect.left),
                top=int(rect.top),
                width=int(rect.right - rect.left),
                height=int(rect.bottom - rect.top),
            )
        )
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    focused = _foreground_hwnd()
    items.sort(
        key=lambda entry: (
            entry.hwnd != focused,
            entry.title.casefold(),
            entry.hwnd,
        )
    )
    return items


def get_window_by_uid(uid: int) -> WindowInfo:
    """Resolve a window by its stable uid (HWND)."""
    for entry in list_windows():
        if entry.hwnd == uid:
            return entry
    raise LookupError(f"No visible window with uid={uid}. Run windows for the current list.")


def get_foreground_hwnd() -> int:
    return _foreground_hwnd()


def is_window_valid(hwnd: int) -> bool:
    return hwnd > 0 and bool(user32.IsWindow(hwnd))


def _set_foreground_hwnd(hwnd: int) -> None:
    hwnd = int(hwnd)
    if not is_window_valid(hwnd):
        return
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)

    fg = _foreground_hwnd()
    if fg == hwnd:
        return

    fg_thread = user32.GetWindowThreadProcessId(fg, None)
    target_thread = user32.GetWindowThreadProcessId(hwnd, None)
    current_thread = kernel32.GetCurrentThreadId()
    attached_fg = False
    attached_current = False

    if fg_thread and fg_thread != target_thread:
        attached_fg = bool(user32.AttachThreadInput(fg_thread, target_thread, True))
    if current_thread and current_thread != target_thread:
        attached_current = bool(user32.AttachThreadInput(current_thread, target_thread, True))

    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached_current:
            user32.AttachThreadInput(current_thread, target_thread, False)
        if attached_fg:
            user32.AttachThreadInput(fg_thread, target_thread, False)


def focus_hwnd(hwnd: int) -> None:
    """Bring an arbitrary HWND to the foreground (best effort)."""
    if not is_window_valid(hwnd):
        return
    for entry in list_windows():
        if entry.hwnd == hwnd:
            focus_window(entry)
            return
    _set_foreground_hwnd(hwnd)


def restore_foreground(hwnd: int) -> None:
    """Return focus to the HWND captured at command start (best effort)."""
    focus_hwnd(hwnd)


def focus_window(window: WindowInfo) -> None:
    hwnd = int(window.hwnd)
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, SW_RESTORE)

    fg = _foreground_hwnd()
    if fg == hwnd:
        return

    fg_thread = user32.GetWindowThreadProcessId(fg, None)
    target_thread = user32.GetWindowThreadProcessId(hwnd, None)
    current_thread = kernel32.GetCurrentThreadId()
    attached_fg = False
    attached_current = False

    if fg_thread and fg_thread != target_thread:
        attached_fg = bool(user32.AttachThreadInput(fg_thread, target_thread, True))
    if current_thread and current_thread != target_thread:
        attached_current = bool(user32.AttachThreadInput(current_thread, target_thread, True))

    try:
        user32.BringWindowToTop(hwnd)
        user32.SetForegroundWindow(hwnd)
    finally:
        if attached_current:
            user32.AttachThreadInput(current_thread, target_thread, False)
        if attached_fg:
            user32.AttachThreadInput(fg_thread, target_thread, False)

    if _foreground_hwnd() != hwnd:
        raise RuntimeError(f"Failed to focus window: {window.title!r}")


def minimize_window(window: WindowInfo) -> None:
    user32.ShowWindow(int(window.hwnd), SW_MINIMIZE)


def maximize_window(window: WindowInfo) -> None:
    user32.ShowWindow(int(window.hwnd), SW_SHOWMAXIMIZED)


def close_window(window: WindowInfo) -> None:
    hwnd = int(window.hwnd)
    if not user32.PostMessageW(hwnd, WM_CLOSE, 0, 0):
        raise RuntimeError(f"Failed to close window: {window.title!r}")


def window_entry_for_agent(window: WindowInfo) -> dict[str, object]:
    return {
        "uid": window.hwnd,
        "title": window.title,
        "focused": window.hwnd == _foreground_hwnd(),
    }


def resolve_window(
    *,
    hwnd: int | None,
    title: str | None,
) -> WindowInfo:
    windows = list_windows()
    if hwnd is not None:
        for entry in windows:
            if entry.hwnd == hwnd:
                return entry
        raise LookupError(f"No visible window with uid={hwnd}")

    if title is not None:
        needle = title.casefold()
        matches = [entry for entry in windows if needle in entry.title.casefold()]
        if len(matches) == 1:
            return matches[0]
        if len(matches) > 1:
            names = ", ".join(f'"{entry.title}" (uid {entry.hwnd})' for entry in matches[:8])
            raise LookupError(
                f"Window title {title!r} is ambiguous ({len(matches)} matches): {names}. "
                "Pass a unique uid instead."
            )
        raise LookupError(f"No visible window with title containing {title!r}")

    raise ValueError("resolve_window requires hwnd or title")


def resolve_window_selector(selector: str) -> WindowInfo:
    """Resolve 'uid or title substring' strings from CLI window commands."""
    cleaned = selector.strip()
    if cleaned.isdigit():
        return get_window_by_uid(int(cleaned))
    return resolve_window(hwnd=None, title=cleaned)
