"""Keyboard input through Win32 SendInput."""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from abort_user import raise_if_aborted

user32 = ctypes.windll.user32

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
KEYEVENTF_EXTENDEDKEY = 0x0001

TYPE_DURATION_SECONDS = 3.0

ULONG_PTR = ctypes.c_ulonglong if ctypes.sizeof(ctypes.c_void_p) == 8 else ctypes.c_ulong


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class INPUT(ctypes.Structure):
    class _INPUT_UNION(ctypes.Union):
        _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]

    _anonymous_ = ("event",)
    _fields_ = [("type", wintypes.DWORD), ("event", _INPUT_UNION)]


VK_MAP: dict[str, int] = {
    "ctrl": 0x11,
    "control": 0x11,
    "shift": 0x10,
    "alt": 0x12,
    "menu": 0x12,
    "win": 0x5B,
    "windows": 0x5B,
    "enter": 0x0D,
    "return": 0x0D,
    "esc": 0x1B,
    "escape": 0x1B,
    "tab": 0x09,
    "space": 0x20,
    "backspace": 0x08,
    "delete": 0x2E,
    "del": 0x2E,
    "up": 0x26,
    "down": 0x28,
    "left": 0x25,
    "right": 0x27,
    "home": 0x24,
    "end": 0x23,
    "pageup": 0x21,
    "pagedown": 0x22,
    "insert": 0x2D,
    "capslock": 0x14,
    "f1": 0x70,
    "f2": 0x71,
    "f3": 0x72,
    "f4": 0x73,
    "f5": 0x74,
    "f6": 0x75,
    "f7": 0x76,
    "f8": 0x77,
    "f9": 0x78,
    "f10": 0x79,
    "f11": 0x7A,
    "f12": 0x7B,
}

DISPLAY_NAMES: dict[str, str] = {
    "ctrl": "Ctrl",
    "control": "Ctrl",
    "shift": "Shift",
    "alt": "Alt",
    "menu": "Alt",
    "win": "Win",
    "windows": "Win",
    "enter": "Enter",
    "return": "Enter",
    "esc": "Esc",
    "escape": "Esc",
    "tab": "Tab",
    "space": "Space",
    "backspace": "Backspace",
    "delete": "Del",
    "del": "Del",
    "up": "Up",
    "down": "Down",
    "left": "Left",
    "right": "Right",
    "home": "Home",
    "end": "End",
    "pageup": "PgUp",
    "pagedown": "PgDn",
    "insert": "Ins",
    "capslock": "Caps",
}


def _send_input(*events: INPUT) -> None:
    if not events:
        return
    array = (INPUT * len(events))(*events)
    sent = user32.SendInput(len(events), ctypes.byref(array), ctypes.sizeof(INPUT))
    if sent != len(events):
        raise RuntimeError(f"SendInput sent {sent} of {len(events)} events")


def _key_event(vk: int, *, key_up: bool = False, scan: int | None = None) -> INPUT:
    flags = KEYEVENTF_KEYUP if key_up else 0
    if vk in {0x25, 0x26, 0x27, 0x28, 0x21, 0x22, 0x23, 0x24, 0x2D, 0x2E}:
        flags |= KEYEVENTF_EXTENDEDKEY
    if scan is None:
        scan = int(user32.MapVirtualKeyW(vk, 0))
    event = INPUT()
    event.type = INPUT_KEYBOARD
    event.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return event


def _unicode_event(char: str, *, key_up: bool = False) -> INPUT:
    flags = KEYEVENTF_UNICODE | (KEYEVENTF_KEYUP if key_up else 0)
    event = INPUT()
    event.type = INPUT_KEYBOARD
    event.ki = KEYBDINPUT(0, ord(char), flags, 0, 0)
    return event


def _type_char(char: str) -> None:
    packed = user32.VkKeyScanW(ord(char))
    if packed != -1:
        vk = packed & 0xFF
        if vk != 0:
            shift_state = (packed >> 8) & 0xFF
            events: list[INPUT] = []
            if shift_state & 1:
                events.append(_key_event(0x10, key_up=False))
            if shift_state & 2:
                events.append(_key_event(0x11, key_up=False))
            if shift_state & 4:
                events.append(_key_event(0x12, key_up=False))
            events.append(_key_event(vk, key_up=False))
            events.append(_key_event(vk, key_up=True))
            if shift_state & 4:
                events.append(_key_event(0x12, key_up=True))
            if shift_state & 2:
                events.append(_key_event(0x11, key_up=True))
            if shift_state & 1:
                events.append(_key_event(0x10, key_up=True))
            _send_input(*events)
            return
    _send_input(_unicode_event(char, key_up=False), _unicode_event(char, key_up=True))


def _token_to_vk(token: str) -> int:
    cleaned = token.strip().lower()
    if not cleaned:
        raise ValueError("empty hotkey token")
    if cleaned in VK_MAP:
        return VK_MAP[cleaned]
    if len(cleaned) == 1:
        return user32.VkKeyScanW(ord(cleaned.upper())) & 0xFF
    raise ValueError(f"Unknown key: {token!r}")


def display_name_for_token(token: str) -> str:
    cleaned = token.strip().lower()
    if cleaned in DISPLAY_NAMES:
        return DISPLAY_NAMES[cleaned]
    if len(cleaned) == 1:
        return cleaned.upper()
    return token.strip()


def parse_hotkey(spec: str) -> list[tuple[str, int]]:
    tokens = [part.strip() for part in spec.replace("-", "+").split("+") if part.strip()]
    if not tokens:
        raise ValueError("hotkey must contain at least one key")
    parsed: list[tuple[str, int]] = []
    for token in tokens:
        parsed.append((display_name_for_token(token), _token_to_vk(token)))
    return parsed


def press_hotkey(spec: str) -> list[str]:
    parsed = parse_hotkey(spec)
    labels = [label for label, _vk in parsed]
    vks = [_vk for _label, _vk in parsed]
    raise_if_aborted()
    events: list[INPUT] = []
    for vk in vks:
        events.append(_key_event(vk, key_up=False))
    for vk in reversed(vks):
        events.append(_key_event(vk, key_up=True))
    _send_input(*events)
    return labels


def type_text(text: str, *, duration: float = TYPE_DURATION_SECONDS, press_enter: bool = False) -> None:
    if not text:
        return
    per_char = max(0.02, duration / len(text))
    for char in text:
        raise_if_aborted()
        _type_char(char)
        time.sleep(per_char)
    if press_enter:
        raise_if_aborted()
        _send_input(_key_event(0x0D, key_up=False), _key_event(0x0D, key_up=True))
