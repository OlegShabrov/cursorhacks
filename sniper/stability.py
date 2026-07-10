"""Pixel-diff based screen stability detection."""

from __future__ import annotations

import time
from dataclasses import dataclass
from typing import Callable

import numpy as np
from PIL import Image

POLL_INTERVAL = 0.5
CHANGE_THRESHOLD = 0.01
# Green: the screen must stay quiet for this long after the last change.
STABLE_QUIET_SECONDS = 3.0
# Red: give up waiting after this long.
MAX_WAIT = 10.0
PIXEL_TOLERANCE = 2


@dataclass(frozen=True)
class StabilityResult:
    status: str
    elapsed_seconds: float
    last_change_ratio: float
    image: Image.Image | None


def pixel_diff_ratio(image_a: Image.Image, image_b: Image.Image) -> float:
    array_a = np.asarray(image_a.convert("RGB"), dtype=np.int16)
    array_b = np.asarray(image_b.convert("RGB"), dtype=np.int16)
    if array_a.shape != array_b.shape:
        return 1.0
    diff = np.abs(array_a - array_b)
    changed = np.any(diff > PIXEL_TOLERANCE, axis=2)
    return float(np.count_nonzero(changed)) / changed.size


def wait_for_stable(
    before_click_image: Image.Image,
    capture_fn: Callable[[], Image.Image],
    *,
    poll_interval: float = POLL_INTERVAL,
    change_threshold: float = CHANGE_THRESHOLD,
    stable_quiet_seconds: float = STABLE_QUIET_SECONDS,
    max_wait: float = MAX_WAIT,
) -> StabilityResult:
    """Wait until the screen has changed at least once, then stayed quiet."""
    start = time.monotonic()
    deadline = start + max_wait
    prev = before_click_image
    saw_change = False
    last_change_at = start
    last_ratio = 0.0
    latest = before_click_image

    while time.monotonic() < deadline:
        from abort_user import raise_if_aborted

        raise_if_aborted()
        time.sleep(poll_interval)
        latest = capture_fn()
        now = time.monotonic()
        last_ratio = pixel_diff_ratio(prev, latest)
        if last_ratio >= change_threshold:
            saw_change = True
            last_change_at = now
        elif saw_change and now - last_change_at >= stable_quiet_seconds:
            return StabilityResult(
                status="stable",
                elapsed_seconds=now - start,
                last_change_ratio=last_ratio,
                image=latest,
            )
        prev = latest

    elapsed = time.monotonic() - start
    if not saw_change:
        status = "no_change_10s"
    else:
        status = "no_stabilize_10s"
    return StabilityResult(
        status=status,
        elapsed_seconds=elapsed,
        last_change_ratio=last_ratio,
        image=latest,
    )


def wait_until_quiet(
    capture_fn: Callable[[], Image.Image],
    *,
    poll_interval: float = POLL_INTERVAL,
    change_threshold: float = CHANGE_THRESHOLD,
    quiet_seconds: float = STABLE_QUIET_SECONDS,
    max_wait: float = MAX_WAIT,
) -> StabilityResult:
    """Wait until consecutive frames stay quiet for quiet_seconds.

    Unlike wait_for_stable, this does not require an initial change. Used before
    analyze so apps that redraw after focus can settle, and already-quiet
    screens advance once quiet_seconds elapse.
    """
    start = time.monotonic()
    deadline = start + max_wait
    prev = capture_fn()
    last_change_at = start
    last_ratio = 0.0
    latest = prev

    while time.monotonic() < deadline:
        from abort_user import raise_if_aborted

        raise_if_aborted()
        time.sleep(poll_interval)
        latest = capture_fn()
        now = time.monotonic()
        last_ratio = pixel_diff_ratio(prev, latest)
        if last_ratio >= change_threshold:
            last_change_at = now
        elif now - last_change_at >= quiet_seconds:
            return StabilityResult(
                status="stable",
                elapsed_seconds=now - start,
                last_change_ratio=last_ratio,
                image=latest,
            )
        prev = latest

    return StabilityResult(
        status="no_stabilize_10s",
        elapsed_seconds=time.monotonic() - start,
        last_change_ratio=last_ratio,
        image=latest,
    )
