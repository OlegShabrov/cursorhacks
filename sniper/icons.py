"""Detect icon-like regions on uniform backgrounds (no OCR text)."""

from __future__ import annotations

import cv2
import numpy as np
from PIL import Image

from blocks import TextBlock, blocks_overlap

MIN_ICON_SIZE = 14
MAX_ICON_SIZE = 120
TEXT_MASK_PAD = 5
BORDER_RING = 5
MAX_BORDER_STD = 24.0
SIDEBAR_MAX_BORDER_STD = 32.0
SIDEBAR_X_MAX = 90
MIN_INTERIOR_STD = 4.5
MIN_EDGE_DENSITY = 0.02
MIN_MEAN_CONTRAST = 10.0
MIN_ASPECT = 0.35
MAX_ASPECT = 2.8
MIN_FILL_RATIO = 0.07
MAX_FILL_RATIO = 0.95


def _screen_rect_to_image(
    left: int,
    top: int,
    right: int,
    bottom: int,
    origin_x: int,
    origin_y: int,
    img_w: int,
    img_h: int,
) -> tuple[int, int, int, int] | None:
    il = max(0, left - origin_x)
    it = max(0, top - origin_y)
    ir = min(img_w, right - origin_x)
    ib = min(img_h, bottom - origin_y)
    if ir <= il or ib <= it:
        return None
    return il, it, ir, ib


def _build_text_mask(
    shape: tuple[int, int],
    text_blocks: list[TextBlock],
    origin_x: int,
    origin_y: int,
) -> np.ndarray:
    mask = np.ones(shape, dtype=np.uint8) * 255
    height, width = shape
    for block in text_blocks:
        rect = _screen_rect_to_image(
            block.left - TEXT_MASK_PAD,
            block.top - TEXT_MASK_PAD,
            block.right + TEXT_MASK_PAD,
            block.bottom + TEXT_MASK_PAD,
            origin_x,
            origin_y,
            width,
            height,
        )
        if rect is None:
            continue
        il, it, ir, ib = rect
        mask[it:ib, il:ir] = 0
    return mask


def _outer_ring_stats(gray: np.ndarray, x: int, y: int, w: int, h: int) -> tuple[float, float] | None:
    height, width = gray.shape
    x0 = max(0, x - BORDER_RING)
    y0 = max(0, y - BORDER_RING)
    x1 = min(width, x + w + BORDER_RING)
    y1 = min(height, y + h + BORDER_RING)
    if x1 - x0 < w + 2 or y1 - y0 < h + 2:
        return None

    region = gray[y0:y1, x0:x1]
    ring_mask = np.ones(region.shape, dtype=bool)
    inner_x = x - x0
    inner_y = y - y0
    ring_mask[inner_y : inner_y + h, inner_x : inner_x + w] = False
    ring_pixels = region[ring_mask]
    if ring_pixels.size < 12:
        return None
    return float(np.std(ring_pixels)), float(np.mean(ring_pixels))


def _bbox_valid(x: int, y: int, cw: int, ch: int) -> bool:
    if cw < MIN_ICON_SIZE or ch < MIN_ICON_SIZE or cw > MAX_ICON_SIZE or ch > MAX_ICON_SIZE:
        return False
    aspect = cw / max(1, ch)
    return MIN_ASPECT <= aspect <= MAX_ASPECT


def _border_std_limit(x: int, y: int, w: int, h: int, origin_x: int) -> float:
    screen_x = x + origin_x
    if screen_x <= SIDEBAR_X_MAX:
        return SIDEBAR_MAX_BORDER_STD
    return MAX_BORDER_STD


def _has_icon_signal(
    interior: np.ndarray,
    edge_patch: np.ndarray,
    border_mean: float,
) -> bool:
    if interior.size == 0:
        return False
    interior_std = float(interior.std())
    edge_density = float(edge_patch.mean()) / 255.0
    contrast = abs(float(interior.mean()) - border_mean)
    return (
        interior_std >= MIN_INTERIOR_STD
        or edge_density >= MIN_EDGE_DENSITY
        or contrast >= MIN_MEAN_CONTRAST
    )


def _to_icon_block(
    x: int,
    y: int,
    cw: int,
    ch: int,
    origin_x: int,
    origin_y: int,
) -> TextBlock:
    left = x + origin_x
    top = y + origin_y
    right = left + cw
    bottom = top + ch
    return TextBlock(
        id=0,
        kind="icon",
        text="",
        x=(left + right) // 2,
        y=(top + bottom) // 2,
        left=left,
        top=top,
        right=right,
        bottom=bottom,
    )


def _overlaps_text(icon: TextBlock, text_blocks: list[TextBlock]) -> bool:
    return any(blocks_overlap(icon, text_block, padding=3) > 0.2 for text_block in text_blocks)


def _accept_candidate(
    gray: np.ndarray,
    edge_map: np.ndarray,
    x: int,
    y: int,
    cw: int,
    ch: int,
    origin_x: int,
    origin_y: int,
    text_blocks: list[TextBlock],
    *,
    area: float | None = None,
    fill_ratio: float | None = None,
    min_size: int = MIN_ICON_SIZE,
    max_size: int = MAX_ICON_SIZE,
) -> TextBlock | None:
    if cw < min_size or ch < min_size or cw > max_size or ch > max_size:
        return None

    aspect = cw / max(1, ch)
    if aspect < MIN_ASPECT or aspect > MAX_ASPECT:
        return None

    if area is None:
        area = cw * ch
    if area < min_size * min_size * 0.12:
        return None

    if fill_ratio is None:
        fill_ratio = area / max(1, cw * ch)
    if fill_ratio < MIN_FILL_RATIO or fill_ratio > MAX_FILL_RATIO:
        return None

    ring_stats = _outer_ring_stats(gray, x, y, cw, ch)
    if ring_stats is None:
        return None
    border_std, border_mean = ring_stats
    if border_std > _border_std_limit(x, y, cw, ch, origin_x):
        return None

    interior = gray[y : y + ch, x : x + cw]
    edge_patch = edge_map[y : y + ch, x : x + cw]
    if not _has_icon_signal(interior, edge_patch, border_mean):
        return None

    icon = _to_icon_block(x, y, cw, ch, origin_x, origin_y)
    if _overlaps_text(icon, text_blocks):
        return None
    return icon


def _detect_edge_icons(
    gray: np.ndarray,
    mask: np.ndarray,
    origin_x: int,
    origin_y: int,
    text_blocks: list[TextBlock],
) -> list[TextBlock]:
    candidates: list[TextBlock] = []
    blurred = cv2.GaussianBlur(gray, (5, 5), 0)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))

    for low, high in ((40, 120), (24, 85)):
        edges = cv2.Canny(blurred, low, high)
        edges = cv2.bitwise_and(edges, edges, mask=mask)
        closed = cv2.morphologyEx(edges, cv2.MORPH_CLOSE, kernel, iterations=2)
        contours, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, cw, ch = cv2.boundingRect(contour)
            area = cv2.contourArea(contour)
            fill_ratio = area / max(1, cw * ch)
            icon = _accept_candidate(
                gray,
                closed,
                x,
                y,
                cw,
                ch,
                origin_x,
                origin_y,
                text_blocks,
                area=area,
                fill_ratio=fill_ratio,
            )
            if icon is not None:
                candidates.append(icon)
    return candidates


def _detect_contrast_icons(
    gray: np.ndarray,
    mask: np.ndarray,
    origin_x: int,
    origin_y: int,
    text_blocks: list[TextBlock],
) -> list[TextBlock]:
    candidates: list[TextBlock] = []
    background = cv2.medianBlur(gray, 13)
    diff = cv2.absdiff(gray, background)
    diff = cv2.bitwise_and(diff, diff, mask=mask)
    _, binary = cv2.threshold(diff, 8, 255, cv2.THRESH_BINARY)
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    merged = cv2.morphologyEx(binary, cv2.MORPH_CLOSE, kernel, iterations=1)
    contours, _ = cv2.findContours(merged, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    for contour in contours:
        x, y, cw, ch = cv2.boundingRect(contour)
        area = cv2.contourArea(contour)
        fill_ratio = area / max(1, cw * ch)
        icon = _accept_candidate(
            gray,
            merged,
            x,
            y,
            cw,
            ch,
            origin_x,
            origin_y,
            text_blocks,
            area=area,
            fill_ratio=fill_ratio,
        )
        if icon is not None:
            candidates.append(icon)
    return candidates


def _detect_sidebar_icons(
    gray: np.ndarray,
    rgb: np.ndarray,
    origin_x: int,
    origin_y: int,
    text_blocks: list[TextBlock],
) -> list[TextBlock]:
    """Relaxed pass for left toolbar icons on gradient sidebars."""
    height, width = gray.shape
    sidebar_w = min(110, width)
    if sidebar_w < MIN_ICON_SIZE:
        return []

    strip_gray = gray[:, :sidebar_w]
    strip_rgb = rgb[:, :sidebar_w]
    candidates: list[TextBlock] = []

    col_bg = np.median(strip_gray, axis=1).astype(np.uint8).reshape(-1, 1)
    col_diff = cv2.absdiff(strip_gray, np.repeat(col_bg, sidebar_w, axis=1))
    _, col_bin = cv2.threshold(col_diff, 16, 255, cv2.THRESH_BINARY)
    edge_maps: list[np.ndarray] = [col_bin]
    blur = cv2.GaussianBlur(strip_gray, (5, 5), 0)
    edge_maps.append(cv2.Canny(blur, 12, 50))
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (3, 3))
    edge_maps.append(cv2.morphologyEx(strip_gray, cv2.MORPH_GRADIENT, kernel))

    hsv = cv2.cvtColor(strip_rgb, cv2.COLOR_RGB2HSV)
    sat = hsv[:, :, 1]
    _, sat_bin = cv2.threshold(sat, 42, 255, cv2.THRESH_BINARY)
    edge_maps.append(sat_bin)

    for edge_map in edge_maps:
        closed = cv2.morphologyEx(edge_map, cv2.MORPH_CLOSE, kernel, iterations=1)
        contours, _ = cv2.findContours(closed, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
        for contour in contours:
            x, y, cw, ch = cv2.boundingRect(contour)
            if cw < 16 or ch < 16 or cw > 76 or ch > 76:
                continue
            aspect = cw / max(1, ch)
            if aspect < 0.35 or aspect > 2.8:
                continue

            interior = strip_gray[y : y + ch, x : x + cw]
            color_patch = strip_rgb[y : y + ch, x : x + cw]
            if interior.size == 0:
                continue
            saturation = cv2.cvtColor(color_patch.reshape(ch, cw, 3), cv2.COLOR_RGB2HSV)[:, :, 1]
            has_color = float(saturation.mean()) > 28
            has_edges = float(edge_map[y : y + ch, x : x + cw].mean()) > 255 * 0.012
            has_texture = float(interior.std()) > 5
            if not (has_color or has_edges or has_texture):
                continue

            icon = _to_icon_block(x, y, cw, ch, origin_x, origin_y)
            if _overlaps_text(icon, text_blocks):
                continue
            if any(blocks_overlap(icon, existing, padding=2) > 0.45 for existing in candidates):
                continue
            candidates.append(icon)

    tile = 34
    step = 17
    for y in range(0, max(1, height - tile), step):
        for x in range(0, max(1, min(58, sidebar_w - tile)), step):
            diff_patch = col_diff[y : y + tile, x : x + tile]
            gray_patch = strip_gray[y : y + tile, x : x + tile]
            if diff_patch.size == 0:
                continue
            if float(diff_patch.mean()) < 14 or float(gray_patch.std()) < 4:
                continue
            icon = _to_icon_block(x, y, tile, tile, origin_x, origin_y)
            if _overlaps_text(icon, text_blocks):
                continue
            if any(blocks_overlap(icon, existing, padding=4) > 0.55 for existing in candidates):
                continue
            candidates.append(icon)
    return candidates


def _detect_small_ui_icons(
    gray: np.ndarray,
    mask: np.ndarray,
    origin_x: int,
    origin_y: int,
    text_blocks: list[TextBlock],
) -> list[TextBlock]:
    """Catch small menu/ellipsis icons missed by main passes."""
    candidates: list[TextBlock] = []
    blurred = cv2.GaussianBlur(gray, (3, 3), 0)
    edges = cv2.Canny(blurred, 35, 100)
    edges = cv2.bitwise_and(edges, edges, mask=mask)
    contours, _ = cv2.findContours(edges, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    for contour in contours:
        x, y, cw, ch = cv2.boundingRect(contour)
        if cw < 10 or ch < 10 or cw > 34 or ch > 34:
            continue
        area = cv2.contourArea(contour)
        if area < 40:
            continue
        icon = _accept_candidate(
            gray,
            edges,
            x,
            y,
            cw,
            ch,
            origin_x,
            origin_y,
            text_blocks,
            area=area,
            fill_ratio=area / max(1, cw * ch),
            min_size=10,
            max_size=34,
        )
        if icon is not None:
            candidates.append(icon)
    return candidates


def _suppress_overlaps(candidates: list[TextBlock]) -> list[TextBlock]:
    if not candidates:
        return []
    ordered = sorted(
        candidates,
        key=lambda block: (block.right - block.left) * (block.bottom - block.top),
        reverse=True,
    )
    kept: list[TextBlock] = []
    for candidate in ordered:
        if any(blocks_overlap(candidate, existing, padding=2) > 0.42 for existing in kept):
            continue
        kept.append(candidate)
    return kept


def detect_icon_blocks(
    image: Image.Image,
    origin_x: int,
    origin_y: int,
    text_blocks: list[TextBlock],
) -> list[TextBlock]:
    rgb = np.asarray(image.convert("RGB"))
    gray = cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)
    height, width = gray.shape
    mask = _build_text_mask((height, width), text_blocks, origin_x, origin_y)

    edge_icons = _detect_edge_icons(gray, mask, origin_x, origin_y, text_blocks)
    contrast_icons = _detect_contrast_icons(gray, mask, origin_x, origin_y, text_blocks)
    sidebar_icons = _detect_sidebar_icons(gray, rgb, origin_x, origin_y, text_blocks)
    small_icons = _detect_small_ui_icons(gray, mask, origin_x, origin_y, text_blocks)
    return _suppress_overlaps(edge_icons + contrast_icons + sidebar_icons + small_icons)
