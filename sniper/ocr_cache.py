"""Fragment-level OCR cache: hash a 20x10 grid, re-recognize only changed regions.

The screenshot is split into GRID_COLS x GRID_ROWS fragments. Each fragment
gets a content hash. On the next analyze only fragments whose hash changed are
re-OCR'd (as merged rectangular regions); words from unchanged fragments are
reused from the cache.

There is a single code path: an empty/mismatched cache is just the degenerate
case where every fragment counts as changed, so the one merged region covers
the whole image. Regions are OCR'd through the warm daemon when available.

The cache keeps one entry per capture geometry (size + origin) for 30 days and
survives `reset`.

Tricky cases handled:
- a word spanning several fragments: invalidated if ANY of its fragments changed;
- several words in one fragment: all invalidated together;
- a word lying on both changed and unchanged fragments: invalidated, and the
  re-OCR region is expanded to cover its full previous bbox;
- words re-detected in the safety margin around a changed region that duplicate
  kept cached words: dropped by IoU;
- uniform single-color areas inside regions cannot contain text and are
  cropped away before OCR.
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from typing import Any, Callable

import numpy as np
from PIL import Image

from ocr_engine import OcrWord, recognize_array
from ocr_langs import models_fingerprint
from paths import OCR_CACHE_FILE, ensure_state_dir

GRID_COLS = 20
GRID_ROWS = 10
REGION_PADDING = 16
MAX_REGIONS = 8
DUPLICATE_IOU = 0.5
CACHE_TTL_SECONDS = 30 * 24 * 3600
MAX_CACHE_ENTRIES = 12

UNIFORM_TILE = 32
# Max per-channel spread inside a tile for it to count as "blank background".
UNIFORM_TOLERANCE = 2

Rect = tuple[int, int, int, int]  # left, top, right, bottom (image coords)
Progress = Callable[[float], None]


# --- grid ---------------------------------------------------------------


def _cell_bounds(col: int, row: int, width: int, height: int) -> Rect:
    x0 = col * width // GRID_COLS
    x1 = (col + 1) * width // GRID_COLS
    y0 = row * height // GRID_ROWS
    y1 = (row + 1) * height // GRID_ROWS
    return x0, y0, x1, y1


def _grid_hashes(array: np.ndarray) -> list[str]:
    height, width = array.shape[:2]
    hashes: list[str] = []
    for row in range(GRID_ROWS):
        for col in range(GRID_COLS):
            x0, y0, x1, y1 = _cell_bounds(col, row, width, height)
            digest = hashlib.blake2b(
                np.ascontiguousarray(array[y0:y1, x0:x1]).tobytes(),
                digest_size=8,
            ).hexdigest()
            hashes.append(digest)
    return hashes


# --- cache storage -------------------------------------------------------


def _entry_key(width: int, height: int, origin_x: int, origin_y: int) -> str:
    return f"{models_fingerprint()}|{width}x{height}@{origin_x},{origin_y}"


def _load_entries() -> dict[str, Any]:
    try:
        if not OCR_CACHE_FILE.is_file():
            return {}
        data = json.loads(OCR_CACHE_FILE.read_text(encoding="utf-8"))
        if data.get("models_fingerprint") != models_fingerprint():
            return {}
        entries = data.get("entries", {})
    except (json.JSONDecodeError, OSError):
        return {}
    now = time.time()
    return {
        key: entry
        for key, entry in entries.items()
        if now - float(entry.get("updated_at", 0)) < CACHE_TTL_SECONDS
    }


def _save_entries(entries: dict[str, Any]) -> None:
    ensure_state_dir()
    if len(entries) > MAX_CACHE_ENTRIES:
        ordered = sorted(
            entries.items(),
            key=lambda item: float(item[1].get("updated_at", 0)),
            reverse=True,
        )
        entries = dict(ordered[:MAX_CACHE_ENTRIES])
    tmp_path = OCR_CACHE_FILE.with_suffix(".tmp")
    tmp_path.write_text(
        json.dumps(
            {"models_fingerprint": models_fingerprint(), "entries": entries},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    tmp_path.replace(OCR_CACHE_FILE)


def invalidate_cache() -> None:
    OCR_CACHE_FILE.unlink(missing_ok=True)


# --- geometry ------------------------------------------------------------


def _rects_intersect(a: Rect, b: Rect) -> bool:
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def _iou(a: Rect, b: Rect) -> float:
    left = max(a[0], b[0])
    top = max(a[1], b[1])
    right = min(a[2], b[2])
    bottom = min(a[3], b[3])
    if right <= left or bottom <= top:
        return 0.0
    inter = (right - left) * (bottom - top)
    area_a = max(1, (a[2] - a[0]) * (a[3] - a[1]))
    area_b = max(1, (b[2] - b[0]) * (b[3] - b[1]))
    return inter / (area_a + area_b - inter)


def _word_rect_image(word: OcrWord, origin_x: int, origin_y: int) -> Rect:
    return (
        word.left - origin_x,
        word.top - origin_y,
        word.right - origin_x,
        word.bottom - origin_y,
    )


def _connected_components(changed: set[tuple[int, int]]) -> list[set[tuple[int, int]]]:
    remaining = set(changed)
    components: list[set[tuple[int, int]]] = []
    while remaining:
        seed = remaining.pop()
        component = {seed}
        frontier = [seed]
        while frontier:
            row, col = frontier.pop()
            for dr in (-1, 0, 1):
                for dc in (-1, 0, 1):
                    neighbor = (row + dr, col + dc)
                    if neighbor in remaining:
                        remaining.remove(neighbor)
                        component.add(neighbor)
                        frontier.append(neighbor)
        components.append(component)
    return components


def _component_rect(component: set[tuple[int, int]], width: int, height: int) -> Rect:
    rects = [_cell_bounds(col, row, width, height) for row, col in component]
    return (
        min(rect[0] for rect in rects),
        min(rect[1] for rect in rects),
        max(rect[2] for rect in rects),
        max(rect[3] for rect in rects),
    )


def _expand_rect(rect: Rect, other: Rect) -> Rect:
    return (
        min(rect[0], other[0]),
        min(rect[1], other[1]),
        max(rect[2], other[2]),
        max(rect[3], other[3]),
    )


def _pad_clamp(rect: Rect, width: int, height: int, padding: int = REGION_PADDING) -> Rect:
    return (
        max(0, rect[0] - padding),
        max(0, rect[1] - padding),
        min(width, rect[2] + padding),
        min(height, rect[3] + padding),
    )


def _merge_overlapping(rects: list[Rect]) -> list[Rect]:
    merged = list(rects)
    changed_flag = True
    while changed_flag:
        changed_flag = False
        result: list[Rect] = []
        for rect in merged:
            for index, existing in enumerate(result):
                if _rects_intersect(rect, existing):
                    result[index] = _expand_rect(existing, rect)
                    changed_flag = True
                    break
            else:
                result.append(rect)
        merged = result
    return merged


def _rect_center(rect: Rect) -> tuple[float, float]:
    return (rect[0] + rect[2]) / 2.0, (rect[1] + rect[3]) / 2.0


def _cap_region_count(rects: list[Rect], limit: int = MAX_REGIONS) -> list[Rect]:
    """Merge the two closest rects until at most `limit` remain."""
    rects = list(rects)
    while len(rects) > limit:
        best_pair = (0, 1)
        best_distance = float("inf")
        for i in range(len(rects)):
            cx_i, cy_i = _rect_center(rects[i])
            for j in range(i + 1, len(rects)):
                cx_j, cy_j = _rect_center(rects[j])
                distance = (cx_i - cx_j) ** 2 + (cy_i - cy_j) ** 2
                if distance < best_distance:
                    best_distance = distance
                    best_pair = (i, j)
        i, j = best_pair
        merged = _expand_rect(rects[i], rects[j])
        rects = [rect for index, rect in enumerate(rects) if index not in (i, j)]
        rects.append(merged)
        rects = _merge_overlapping(rects)
    return rects


# --- uniform (blank) area skipping ---------------------------------------


def _shrink_to_content(array: np.ndarray, rect: Rect) -> Rect | None:
    """Crop a region to the bounding box of non-uniform tiles.

    Uniform single-color tiles cannot contain text. Returns None when the
    whole region is blank.
    """
    left, top, right, bottom = rect
    patch = array[top:bottom, left:right]
    height, width = patch.shape[:2]
    if height <= 0 or width <= 0:
        return None

    rows = range(0, height, UNIFORM_TILE)
    cols = range(0, width, UNIFORM_TILE)
    content_rows: list[int] = []
    content_cols: list[int] = []
    for y0 in rows:
        y1 = min(height, y0 + UNIFORM_TILE)
        for x0 in cols:
            x1 = min(width, x0 + UNIFORM_TILE)
            tile = patch[y0:y1, x0:x1]
            spread = int(tile.max()) - int(tile.min())
            if spread > UNIFORM_TOLERANCE:
                content_rows.append(y0)
                content_cols.append(x0)

    if not content_rows:
        return None

    new_top = top + min(content_rows)
    new_bottom = top + min(height, max(content_rows) + UNIFORM_TILE)
    new_left = left + min(content_cols)
    new_right = left + min(width, max(content_cols) + UNIFORM_TILE)
    # Keep a margin so glyphs touching the tile border are not cut and the
    # text detector has breathing room around strokes.
    return _pad_clamp(
        (new_left, new_top, new_right, new_bottom),
        array.shape[1],
        array.shape[0],
        padding=8,
    )


# --- OCR dispatch ---------------------------------------------------------


def _recognize_region(array: np.ndarray, origin_x: int, origin_y: int) -> list[OcrWord]:
    from ocr_daemon import daemon_recognize

    raw = daemon_recognize(array, origin_x, origin_y)
    if raw is not None:
        return [OcrWord(**entry) for entry in raw]
    return recognize_array(array, origin_x, origin_y)


def _report(stats: dict[str, Any]) -> None:
    print(
        "[ocr-cache] reused={reused_fragments}/{total_fragments} regions={regions} "
        "area={ocr_area_ratio} blank_skipped={blank_skipped} kept={kept_words} "
        "new={new_words} elapsed={elapsed_seconds}s".format(**stats),
        file=sys.stderr,
    )


# --- main entry ------------------------------------------------------------


def recognize_words_cached(
    image: Image.Image,
    origin_x: int,
    origin_y: int,
    progress: Progress | None = None,
) -> tuple[list[OcrWord], dict[str, Any]]:
    started = time.monotonic()
    array = np.asarray(image.convert("RGB"))
    height, width = array.shape[:2]
    hashes = _grid_hashes(array)
    total = GRID_COLS * GRID_ROWS

    entries = _load_entries()
    key = _entry_key(width, height, origin_x, origin_y)
    entry = entries.get(key)

    cached_words: list[OcrWord] = []
    changed: set[tuple[int, int]]
    if entry is None or len(entry.get("grid", [])) != total:
        changed = {(row, col) for row in range(GRID_ROWS) for col in range(GRID_COLS)}
    else:
        cached_words = [OcrWord(**item) for item in entry.get("words", [])]
        changed = set()
        for index, (new_hash, old_hash) in enumerate(zip(hashes, entry["grid"])):
            if new_hash != old_hash:
                changed.add((index // GRID_COLS, index % GRID_COLS))

    changed_cell_rects = [_cell_bounds(col, row, width, height) for row, col in changed]

    kept: list[OcrWord] = []
    invalidated: list[OcrWord] = []
    for word in cached_words:
        rect = _word_rect_image(word, origin_x, origin_y)
        if any(_rects_intersect(rect, cell) for cell in changed_cell_rects):
            invalidated.append(word)
        else:
            kept.append(word)

    new_words: list[OcrWord] = []
    region_rects: list[Rect] = []
    blank_skipped = 0
    if changed:
        invalidated_rects = [_word_rect_image(word, origin_x, origin_y) for word in invalidated]

        raw_rects: list[Rect] = []
        for component in _connected_components(changed):
            rect = _component_rect(component, width, height)
            for word_rect in invalidated_rects:
                if _rects_intersect(rect, word_rect):
                    rect = _expand_rect(rect, word_rect)
            raw_rects.append(_pad_clamp(rect, width, height))
        raw_rects = _cap_region_count(_merge_overlapping(raw_rects))

        for rect in raw_rects:
            shrunk = _shrink_to_content(array, rect)
            if shrunk is None:
                blank_skipped += 1
                continue
            region_rects.append(shrunk)

        total_area = max(1, sum((r[2] - r[0]) * (r[3] - r[1]) for r in region_rects))
        done_area = 0
        for rect in region_rects:
            crop = np.ascontiguousarray(array[rect[1] : rect[3], rect[0] : rect[2]])
            crop_words = _recognize_region(crop, origin_x + rect[0], origin_y + rect[1])
            done_area += (rect[2] - rect[0]) * (rect[3] - rect[1])
            if progress is not None:
                progress(done_area / total_area)
            for word in crop_words:
                word_rect = _word_rect_image(word, origin_x, origin_y)
                touches_change = any(
                    _rects_intersect(word_rect, cell) for cell in changed_cell_rects
                ) or any(_rects_intersect(word_rect, old) for old in invalidated_rects)
                if not touches_change:
                    # Word sits entirely in the unchanged safety margin: the
                    # cached copy is already in `kept`.
                    continue
                new_words.append(word)

        kept_rects = [_word_rect_image(word, origin_x, origin_y) for word in kept]
        new_words = [
            word
            for word in new_words
            if not any(
                _iou(_word_rect_image(word, origin_x, origin_y), kept_rect) > DUPLICATE_IOU
                for kept_rect in kept_rects
            )
        ]

    words = kept + new_words
    entries[key] = {
        "grid": hashes,
        "words": [word.to_dict() for word in words],
        "updated_at": time.time(),
    }
    _save_entries(entries)
    if progress is not None:
        progress(1.0)

    ocr_area = sum((r[2] - r[0]) * (r[3] - r[1]) for r in region_rects)
    stats = {
        "reused_fragments": total - len(changed),
        "total_fragments": total,
        "regions": len(region_rects),
        "ocr_area_ratio": round(ocr_area / float(width * height), 3),
        "blank_skipped": blank_skipped,
        "kept_words": len(kept),
        "new_words": len(new_words),
        "elapsed_seconds": round(time.monotonic() - started, 3),
    }
    _report(stats)
    return words, stats
