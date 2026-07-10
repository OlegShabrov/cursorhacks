"""Group OCR words into numbered text blocks for click targeting."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Literal

import numpy as np
from PIL import Image

from ocr_engine import OcrWord

BlockKind = Literal["text", "icon"]

# 0.8 = 20% less merging (menu items stay separate more often).
CONNECTIVITY = 0.8

MERGE_GAP_FACTOR = 0.45 * CONNECTIVITY
MERGE_GAP_ABSOLUTE = max(4, int(8 * CONNECTIVITY))
MERGE_MIN_OVERLAP = 0.22 / CONNECTIVITY
COLOR_SPLIT_THRESHOLD = 30.0
COLOR_MERGE_THRESHOLD = 26.0 * CONNECTIVITY
MAX_BLOCK_HEIGHT_FACTOR = 3.2 * CONNECTIVITY
LINE_WORD_GAP_FACTOR = 1.5 * CONNECTIVITY
SAME_LINE_TOLERANCE = 0.6 * CONNECTIVITY
VERTICAL_SPLIT_GAP_FACTOR = 0.75 * CONNECTIVITY


@dataclass(frozen=True)
class TextBlock:
    id: int
    kind: BlockKind
    text: str
    x: int
    y: int
    left: int
    top: int
    right: int
    bottom: int

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> TextBlock:
        return cls(
            id=int(data["id"]),
            kind=str(data.get("kind", "text")),  # type: ignore[arg-type]
            text=str(data.get("text", "")),
            x=int(data["x"]),
            y=int(data["y"]),
            left=int(data["left"]),
            top=int(data["top"]),
            right=int(data["right"]),
            bottom=int(data["bottom"]),
        )


def block_point(block: TextBlock, ax: float, ay: float) -> tuple[int, int]:
    ax_clamped = max(0.0, min(1.0, ax))
    ay_clamped = max(0.0, min(1.0, ay))
    width = max(1, block.right - block.left)
    height = max(1, block.bottom - block.top)
    x = int(block.left + ax_clamped * width)
    y = int(block.top + ay_clamped * height)
    return x, y


def renumber_blocks(blocks: list[TextBlock]) -> list[TextBlock]:
    ordered = sorted(blocks, key=lambda block: (block.top // 8, block.left))
    renumbered: list[TextBlock] = []
    for index, block in enumerate(ordered):
        renumbered.append(
            TextBlock(
                id=index + 1,
                kind=block.kind,
                text=block.text,
                x=block.x,
                y=block.y,
                left=block.left,
                top=block.top,
                right=block.right,
                bottom=block.bottom,
            )
        )
    return renumbered


@dataclass
class _Line:
    words: list[OcrWord]
    left: int
    top: int
    right: int
    bottom: int
    color: tuple[float, float, float]

    @property
    def height(self) -> int:
        return max(1, self.bottom - self.top)

    @property
    def text(self) -> str:
        return " ".join(word.text for word in self.words)


def _word_height(word: OcrWord) -> int:
    return max(1, word.bottom - word.top)


def _horizontal_overlap_ratio(a_left: int, a_right: int, b_left: int, b_right: int) -> float:
    overlap = min(a_right, b_right) - max(a_left, b_left)
    if overlap <= 0:
        return 0.0
    span = min(a_right - a_left, b_right - b_left)
    if span <= 0:
        return 0.0
    return overlap / span


def _color_distance(a: tuple[float, float, float], b: tuple[float, float, float]) -> float:
    return float(np.linalg.norm(np.array(a) - np.array(b)))


def _word_color(
    image_rgb: np.ndarray,
    word: OcrWord,
    origin_x: int,
    origin_y: int,
) -> tuple[float, float, float]:
    height, width = image_rgb.shape[:2]
    left = max(0, word.left - origin_x)
    top = max(0, word.top - origin_y)
    right = min(width, word.right - origin_x)
    bottom = min(height, word.bottom - origin_y)
    if right <= left or bottom <= top:
        return (128.0, 128.0, 128.0)
    patch = image_rgb[top:bottom, left:right]
    if patch.size == 0:
        return (128.0, 128.0, 128.0)
    mean = patch.reshape(-1, 3).mean(axis=0)
    return float(mean[0]), float(mean[1]), float(mean[2])


def _line_color(
    image_rgb: np.ndarray,
    words: list[OcrWord],
    origin_x: int,
    origin_y: int,
) -> tuple[float, float, float]:
    if not words:
        return (128.0, 128.0, 128.0)
    colors = [_word_color(image_rgb, word, origin_x, origin_y) for word in words]
    return (
        float(np.median([color[0] for color in colors])),
        float(np.median([color[1] for color in colors])),
        float(np.median([color[2] for color in colors])),
    )


def _same_line(word: OcrWord, line: _Line) -> bool:
    tolerance = max(_word_height(word), line.height) * SAME_LINE_TOLERANCE
    return abs(word.y - (line.top + line.bottom) // 2) <= tolerance


def _line_from_words(
    words: list[OcrWord],
    image_rgb: np.ndarray,
    origin_x: int,
    origin_y: int,
) -> _Line:
    left = min(word.left for word in words)
    top = min(word.top for word in words)
    right = max(word.right for word in words)
    bottom = max(word.bottom for word in words)
    color = _line_color(image_rgb, words, origin_x, origin_y)
    return _Line(words=words, left=left, top=top, right=right, bottom=bottom, color=color)


def _split_line_segments(
    words: list[OcrWord],
    image_rgb: np.ndarray,
    origin_x: int,
    origin_y: int,
) -> list[_Line]:
    ordered = sorted(words, key=lambda word: word.left)
    segments: list[list[OcrWord]] = [[ordered[0]]]
    for word in ordered[1:]:
        prev = segments[-1][-1]
        gap = word.left - prev.right
        char_width = max(4, (prev.right - prev.left) // max(1, len(prev.text)))
        prev_color = _word_color(image_rgb, prev, origin_x, origin_y)
        word_color = _word_color(image_rgb, word, origin_x, origin_y)
        color_break = _color_distance(prev_color, word_color) > COLOR_SPLIT_THRESHOLD
        if gap <= char_width * LINE_WORD_GAP_FACTOR and not color_break:
            segments[-1].append(word)
        else:
            segments.append([word])
    return [_line_from_words(segment, image_rgb, origin_x, origin_y) for segment in segments]


def _words_to_lines(
    words: list[OcrWord],
    image_rgb: np.ndarray,
    origin_x: int,
    origin_y: int,
) -> list[_Line]:
    if not words:
        return []
    ordered = sorted(words, key=lambda word: (word.top, word.left))
    raw_lines: list[list[OcrWord]] = [[ordered[0]]]
    current_line = _line_from_words(raw_lines[0], image_rgb, origin_x, origin_y)

    for word in ordered[1:]:
        if _same_line(word, current_line):
            raw_lines[-1].append(word)
            current_line = _line_from_words(raw_lines[-1], image_rgb, origin_x, origin_y)
        else:
            raw_lines.append([word])
            current_line = _line_from_words(raw_lines[-1], image_rgb, origin_x, origin_y)

    lines: list[_Line] = []
    for group in raw_lines:
        lines.extend(_split_line_segments(group, image_rgb, origin_x, origin_y))
    return lines


def _should_merge_lines(prev: _Line, line: _Line) -> bool:
    gap = line.top - prev.bottom
    line_height = max(prev.height, line.height)
    max_gap = min(MERGE_GAP_ABSOLUTE + line_height * MERGE_GAP_FACTOR, line_height * 0.95)
    if gap > max_gap:
        return False
    overlap = _horizontal_overlap_ratio(prev.left, prev.right, line.left, line.right)
    if overlap < MERGE_MIN_OVERLAP:
        return False
    if _color_distance(prev.color, line.color) > COLOR_MERGE_THRESHOLD:
        return False
    return True


def _lines_to_blocks(lines: list[_Line]) -> list[_Line]:
    if not lines:
        return []
    median_height = float(np.median([line.height for line in lines]))
    max_block_height = max(48.0, median_height * MAX_BLOCK_HEIGHT_FACTOR)

    blocks: list[_Line] = [lines[0]]
    for line in lines[1:]:
        prev = blocks[-1]
        merged_height = line.bottom - prev.top
        if merged_height > max_block_height or not _should_merge_lines(prev, line):
            blocks.append(line)
            continue
        merged_words = prev.words + line.words
        blocks[-1] = _Line(
            words=merged_words,
            left=min(prev.left, line.left),
            top=min(prev.top, line.top),
            right=max(prev.right, line.right),
            bottom=max(prev.bottom, line.bottom),
            color=(
                (prev.color[0] + line.color[0]) / 2,
                (prev.color[1] + line.color[1]) / 2,
                (prev.color[2] + line.color[2]) / 2,
            ),
        )
    return blocks


def _split_block_by_line_gaps(
    lines: list[_Line],
    block: _Line,
    image_rgb: np.ndarray,
    origin_x: int,
    origin_y: int,
) -> list[_Line]:
    """Split an over-merged block back into line clusters by vertical gaps."""
    block_lines = [
        line
        for line in lines
        if line.top >= block.top - 2
        and line.bottom <= block.bottom + 2
        and _horizontal_overlap_ratio(block.left, block.right, line.left, line.right) > 0.1
    ]
    if len(block_lines) <= 1:
        return [block]

    clusters: list[list[_Line]] = [[block_lines[0]]]
    for line in block_lines[1:]:
        prev = clusters[-1][-1]
        gap = line.top - prev.bottom
        line_height = max(prev.height, line.height)
        if gap > line_height * VERTICAL_SPLIT_GAP_FACTOR or _color_distance(prev.color, line.color) > COLOR_MERGE_THRESHOLD:
            clusters.append([line])
        else:
            clusters[-1].append(line)

    if len(clusters) <= 1:
        return [block]

    split: list[_Line] = []
    for cluster in clusters:
        words: list[OcrWord] = []
        for line in cluster:
            words.extend(line.words)
        if not words:
            continue
        split.append(_line_from_words(words, image_rgb, origin_x, origin_y))
    return split if split else [block]


def _line_to_block(line: _Line, block_id: int) -> TextBlock:
    center_x = (line.left + line.right) // 2
    center_y = (line.top + line.bottom) // 2
    return TextBlock(
        id=block_id,
        kind="text",
        text=line.text,
        x=center_x,
        y=center_y,
        left=line.left,
        top=line.top,
        right=line.right,
        bottom=line.bottom,
    )


def group_words_into_blocks(
    words: list[OcrWord],
    image: Image.Image | None = None,
    *,
    origin_x: int = 0,
    origin_y: int = 0,
) -> list[TextBlock]:
    image_rgb = np.asarray(image.convert("RGB")) if image is not None else np.zeros((1, 1, 3), dtype=np.uint8)
    lines = _words_to_lines(words, image_rgb, origin_x, origin_y)
    merged = _lines_to_blocks(lines)

    median_height = float(np.median([line.height for line in lines])) if lines else 20.0
    max_block_height = max(56.0, median_height * MAX_BLOCK_HEIGHT_FACTOR)
    final_lines: list[_Line] = []
    for block in merged:
        if (block.bottom - block.top) > max_block_height:
            final_lines.extend(_split_block_by_line_gaps(lines, block, image_rgb, origin_x, origin_y))
        else:
            final_lines.append(block)

    ordered = sorted(final_lines, key=lambda line: (line.top // 8, line.left))
    return [_line_to_block(line, index + 1) for index, line in enumerate(ordered)]


def find_block(blocks: list[TextBlock], block_id: int) -> TextBlock:
    for block in blocks:
        if block.id == block_id:
            return block
    raise LookupError(f"Block id {block_id} not found")


def blocks_overlap(a: TextBlock, b: TextBlock, padding: int = 0) -> float:
    overlap_left = max(a.left - padding, b.left - padding)
    overlap_top = max(a.top - padding, b.top - padding)
    overlap_right = min(a.right + padding, b.right + padding)
    overlap_bottom = min(a.bottom + padding, b.bottom + padding)
    if overlap_right <= overlap_left or overlap_bottom <= overlap_top:
        return 0.0
    overlap_area = (overlap_right - overlap_left) * (overlap_bottom - overlap_top)
    smaller = min(
        max(1, (a.right - a.left) * (a.bottom - a.top)),
        max(1, (b.right - b.left) * (b.bottom - b.top)),
    )
    return overlap_area / smaller
