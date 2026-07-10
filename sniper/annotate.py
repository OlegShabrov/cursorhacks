"""Draw numbered block overlays on screenshots."""

from __future__ import annotations

import math

from PIL import Image, ImageDraw, ImageFont

from blocks import TextBlock

FRAME_COLOR = (0, 0, 0)
HIGHLIGHT_COLOR = (0, 0, 0)
DRAG_TARGET_COLOR = (0, 0, 0)
DRAG_LINE_COLOR = (0, 0, 0)
BADGE_TEXT = (255, 255, 255)
FRAME_WIDTH = 1
BADGE_SIZE = 14
BADGE_FONT_SIZE = 12
BADGE_BLOCK_GAP = 10

Rect = tuple[int, int, int, int]


def _load_badge_font(size: int = BADGE_FONT_SIZE) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    from pathlib import Path

    candidates = [
        Path(r"C:\Windows\Fonts\segoeuib.ttf"),
        Path(r"C:\Windows\Fonts\arialbd.ttf"),
        Path(r"C:\Windows\Fonts\segoeui.ttf"),
        Path(r"C:\Windows\Fonts\arial.ttf"),
    ]
    for path in candidates:
        if path.is_file():
            return ImageFont.truetype(str(path), size)
    return ImageFont.load_default()


def _image_coords(block: TextBlock, origin_x: int, origin_y: int) -> Rect:
    return (
        block.left - origin_x,
        block.top - origin_y,
        block.right - origin_x,
        block.bottom - origin_y,
    )


def _draw_outside_frame(
    draw: ImageDraw.ImageDraw,
    left: int,
    top: int,
    right: int,
    bottom: int,
    *,
    color: tuple[int, int, int] = FRAME_COLOR,
    width: int = FRAME_WIDTH,
) -> None:
    draw.rectangle([left - width, top - width, right + width, top], fill=color)
    draw.rectangle([left - width, bottom, right + width, bottom + width], fill=color)
    draw.rectangle([left - width, top, left, bottom], fill=color)
    draw.rectangle([right, top, right + width, bottom], fill=color)


def _rects_overlap(a: Rect, b: Rect) -> bool:
    ax0, ay0, ax1, ay1 = a
    bx0, by0, bx1, by1 = b
    return ax0 < bx1 and ax1 > bx0 and ay0 < by1 and ay1 > by0


def _inflate_rect(rect: Rect, padding: int) -> Rect:
    x0, y0, x1, y1 = rect
    return x0 - padding, y0 - padding, x1 + padding, y1 + padding


def _fit_rect_in_image(rect: Rect, img_w: int, img_h: int) -> Rect | None:
    x0, y0, x1, y1 = rect
    if x0 < 0 or y0 < 0 or x1 > img_w or y1 > img_h:
        return None
    if x1 - x0 < 4 or y1 - y0 < 4:
        return None
    return x0, y0, x1, y1


def _badge_candidates(left: int, top: int, right: int, bottom: int) -> list[Rect]:
    gap = FRAME_WIDTH
    size = BADGE_SIZE
    return [
        (right + gap, bottom - size, right + gap + size, bottom),
        (right + gap, top, right + gap + size, top + size),
        (left - gap - size, bottom - size, left - gap, bottom),
        (left - gap - size, top, left - gap, top + size),
        (right - size, bottom + gap, right, bottom + gap + size),
        (left, bottom + gap, left + size, bottom + gap + size),
        (right - size, top - gap - size, right, top - gap),
        (left, top - gap - size, left + size, top - gap),
    ]


def _select_badge_rect(
    left: int,
    top: int,
    right: int,
    bottom: int,
    *,
    img_w: int,
    img_h: int,
    obstacle_rects: list[Rect],
) -> Rect | None:
    for candidate in _badge_candidates(left, top, right, bottom):
        fitted = _fit_rect_in_image(candidate, img_w, img_h)
        if fitted is None:
            continue
        collision_rect = _inflate_rect(fitted, BADGE_BLOCK_GAP)
        if any(_rects_overlap(collision_rect, obstacle) for obstacle in obstacle_rects):
            continue
        return fitted
    return None


def _draw_square_badge(
    draw: ImageDraw.ImageDraw,
    block_id: int,
    badge_rect: Rect,
    font: ImageFont.FreeTypeFont | ImageFont.ImageFont,
) -> None:
    x0, y0, x1, y1 = badge_rect
    draw.rectangle([x0, y0, x1, y1], fill=FRAME_COLOR, outline=FRAME_COLOR)
    draw.text(((x0 + x1) // 2, (y0 + y1) // 2), str(block_id), fill=BADGE_TEXT, font=font, anchor="mm")


def draw_blocks(
    image: Image.Image,
    blocks: list[TextBlock],
    *,
    origin_x: int = 0,
    origin_y: int = 0,
) -> Image.Image:
    marked = image.copy()
    draw = ImageDraw.Draw(marked)
    font = _load_badge_font()
    img_w, img_h = marked.size

    block_rects = [_image_coords(block, origin_x, origin_y) for block in blocks]
    placed_badges: list[Rect] = []

    for block, (left, top, right, bottom) in zip(blocks, block_rects):
        _draw_outside_frame(draw, left, top, right, bottom)
        obstacles = [rect for rect, other in zip(block_rects, blocks) if other.id != block.id]
        obstacles.extend(placed_badges)
        badge_rect = _select_badge_rect(
            left,
            top,
            right,
            bottom,
            img_w=img_w,
            img_h=img_h,
            obstacle_rects=obstacles,
        )
        if badge_rect is None:
            continue
        placed_badges.append(badge_rect)
        _draw_square_badge(draw, block.id, badge_rect, font)
    return marked


def draw_highlight(
    image: Image.Image,
    block: TextBlock,
    *,
    origin_x: int = 0,
    origin_y: int = 0,
    thick: bool = True,
    point: tuple[int, int] | None = None,
) -> Image.Image:
    marked = image.copy()
    draw = ImageDraw.Draw(marked)
    left, top, right, bottom = _image_coords(block, origin_x, origin_y)
    width = FRAME_WIDTH + (1 if thick else 0)
    _draw_outside_frame(draw, left, top, right, bottom, color=HIGHLIGHT_COLOR, width=width)
    return marked


def _draw_arrow(
    draw: ImageDraw.ImageDraw,
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    *,
    color: tuple[int, int, int] = DRAG_LINE_COLOR,
    width: int = 2,
    head_length: int = 14,
    head_angle_deg: float = 28.0,
) -> None:
    draw.line([(x0, y0), (x1, y1)], fill=color, width=width)
    angle = math.atan2(y1 - y0, x1 - x0)
    back_angle = math.radians(head_angle_deg)
    left_x = x1 - head_length * math.cos(angle - back_angle)
    left_y = y1 - head_length * math.sin(angle - back_angle)
    right_x = x1 - head_length * math.cos(angle + back_angle)
    right_y = y1 - head_length * math.sin(angle + back_angle)
    draw.polygon([(x1, y1), (left_x, left_y), (right_x, right_y)], fill=color, outline=color)


def draw_drag_preview(
    image: Image.Image,
    from_block: TextBlock,
    to_block: TextBlock,
    *,
    origin_x: int = 0,
    origin_y: int = 0,
    from_point: tuple[int, int],
    to_point: tuple[int, int],
) -> Image.Image:
    marked = draw_highlight(image, from_block, origin_x=origin_x, origin_y=origin_y)
    draw = ImageDraw.Draw(marked)
    left, top, right, bottom = _image_coords(to_block, origin_x, origin_y)
    _draw_outside_frame(draw, left, top, right, bottom, color=DRAG_TARGET_COLOR, width=FRAME_WIDTH + 1)
    fx = from_point[0] - origin_x
    fy = from_point[1] - origin_y
    tx = to_point[0] - origin_x
    ty = to_point[1] - origin_y
    _draw_arrow(draw, fx, fy, tx, ty, color=DRAG_LINE_COLOR, width=2)
    return marked
