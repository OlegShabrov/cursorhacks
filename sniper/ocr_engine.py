"""OCR: detect text on screenshots and map boxes to screen coordinates."""

from __future__ import annotations

import contextlib
import io
import sys
from dataclasses import asdict, dataclass
from typing import Any

import numpy as np
from PIL import Image

from deps import import_or_install


@contextlib.contextmanager
def _quiet_stdout():
    """Keep OCR library chatter off stdout so agents can parse JSON."""
    buffer = io.StringIO()
    with contextlib.redirect_stdout(buffer):
        yield buffer.getvalue()


@dataclass(frozen=True)
class OcrWord:
    text: str
    x: int
    y: int
    left: int
    top: int
    right: int
    bottom: int
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


_ocr_engine = None


def _get_engine():
    global _ocr_engine
    if _ocr_engine is None:
        import_or_install("rapidocr_onnxruntime")
        from rapidocr_onnxruntime import RapidOCR

        # Desktop screenshots are always upright, and cache regions are often
        # short/wide strips, so RapidOCR defaults hurt us:
        # - use_angle_cls flips low crops 180° on misfire ("did not do" -> "op dou p!p");
        # - min_height=30 / width_height_ratio=8 silently skip the text detector
        #   for short or wide crops, merging every word into one line.
        _ocr_engine = RapidOCR(
            use_angle_cls=False,
            min_height=0,
            width_height_ratio=-1,
        )
    return _ocr_engine


def _box_bounds(box: list[list[float]], origin_x: int, origin_y: int) -> tuple[int, int, int, int, int, int]:
    xs = [int(round(point[0])) for point in box]
    ys = [int(round(point[1])) for point in box]
    left = min(xs) + origin_x
    right = max(xs) + origin_x
    top = min(ys) + origin_y
    bottom = max(ys) + origin_y
    center_x = (left + right) // 2
    center_y = (top + bottom) // 2
    return left, top, right, bottom, center_x, center_y


def recognize_array(array: np.ndarray, origin_x: int, origin_y: int) -> list[OcrWord]:
    engine = _get_engine()
    with _quiet_stdout() as noise:
        result, _elapsed = engine(array)
    if noise.strip():
        print(noise.strip(), file=sys.stderr)
    words: list[OcrWord] = []
    if not result:
        return words

    for entry in result:
        box, text, score = entry
        cleaned = str(text).strip()
        if not cleaned:
            continue
        left, top, right, bottom, center_x, center_y = _box_bounds(box, origin_x, origin_y)
        words.append(
            OcrWord(
                text=cleaned,
                x=center_x,
                y=center_y,
                left=left,
                top=top,
                right=right,
                bottom=bottom,
                confidence=float(score),
            )
        )
    return words
