"""Screen capture in screen (world) coordinates."""

from __future__ import annotations

from io import BytesIO

import mss
from mss.tools import to_png
from PIL import Image

from window_win32 import WindowInfo


def grab_fullscreen_rgb() -> tuple[Image.Image, int, int]:
    try:
        from overlay_client import hidden_for_capture
    except ImportError:
        hidden_for_capture = None

    if hidden_for_capture is None:
        return _grab_fullscreen_rgb_raw()
    with hidden_for_capture():
        return _grab_fullscreen_rgb_raw()


def _grab_fullscreen_rgb_raw() -> tuple[Image.Image, int, int]:
    with mss.MSS() as sct:
        monitor = sct.monitors[0]
        shot = sct.grab(monitor)
        png_bytes = to_png(shot.rgb, shot.size)
        buffer = BytesIO(png_bytes)
        image = Image.open(buffer)
        image.load()
        rgb = image.convert("RGB")
        return rgb, int(monitor["width"]), int(monitor["height"])


def capture_fullscreen() -> tuple[Image.Image, int, int]:
    return grab_fullscreen_rgb()


def capture_window_region(window: WindowInfo) -> tuple[Image.Image, int, int, int, int]:
    fullscreen, screen_w, screen_h = grab_fullscreen_rgb()
    crop_left = max(0, window.left)
    crop_top = max(0, window.top)
    crop_right = min(screen_w, window.right)
    crop_bottom = min(screen_h, window.bottom)
    if crop_right <= crop_left or crop_bottom <= crop_top:
        raise ValueError(
            f"Window {window.title!r} is outside the captured screen ({window.left},{window.top})"
        )
    crop = fullscreen.crop((crop_left, crop_top, crop_right, crop_bottom))
    return crop, screen_w, screen_h, crop_left, crop_top
