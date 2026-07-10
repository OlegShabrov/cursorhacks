"""Lenient block label verification for agent commands."""

from __future__ import annotations

from difflib import SequenceMatcher

from blocks import TextBlock

MAX_SIMILAR_SUGGESTIONS = 5
SIMILARITY_THRESHOLD = 0.45


def normalize_block_text(text: str) -> str:
    """Compare labels ignoring spaces, punctuation, case, and line breaks."""
    return "".join(ch for ch in text.casefold() if ch.isalnum())


def display_block_label(block: TextBlock) -> str:
    text = block.text.strip()
    if text:
        return text if len(text) <= 80 else f"{text[:77]}..."
    if block.kind == "icon":
        return "(icon)"
    return "(empty)"


def block_labels_match(expected_label: str, block: TextBlock) -> bool:
    expected = normalize_block_text(expected_label)
    actual = normalize_block_text(block.text)
    if expected == actual:
        return True
    if block.kind == "icon" and not actual and expected in {"", "icon"}:
        return True
    return False


def _similarity(expected_norm: str, actual_norm: str) -> float:
    if not expected_norm or not actual_norm:
        return 0.0
    score = SequenceMatcher(None, expected_norm, actual_norm).ratio()
    # One string containing the other is a strong signal even when lengths differ.
    if expected_norm in actual_norm or actual_norm in expected_norm:
        score = max(score, 0.8)
    return score


def build_block_mismatch_options(
    blocks: list[TextBlock],
    block_id: int,
    expected_label: str,
) -> list[str]:
    options: list[str] = []
    listed_ids: set[int] = set()

    entered = find_block_safe(blocks, block_id)
    if entered is not None:
        options.append(f"entered id {block_id}: {display_block_label(entered)}")
        listed_ids.add(block_id)

    exact_matches = [
        block
        for block in blocks
        if block_labels_match(expected_label, block) and block.id != block_id
    ]
    for block in exact_matches:
        options.append(f"id {block.id}: {expected_label.strip() or display_block_label(block)}")
        listed_ids.add(block.id)

    # Blocks whose text is closest to what the agent typed, so a typo or a
    # misread badge can be corrected in one step.
    expected_norm = normalize_block_text(expected_label)
    scored: list[tuple[float, TextBlock]] = []
    for block in blocks:
        if block.id in listed_ids or block.kind != "text":
            continue
        score = _similarity(expected_norm, normalize_block_text(block.text))
        if score >= SIMILARITY_THRESHOLD:
            scored.append((score, block))
    scored.sort(key=lambda item: (-item[0], item[1].id))
    for _score, block in scored[:MAX_SIMILAR_SUGGESTIONS]:
        options.append(f"similar id {block.id}: {display_block_label(block)}")

    return options


def find_block_safe(blocks: list[TextBlock], block_id: int) -> TextBlock | None:
    if block_id < 1 or block_id > len(blocks):
        return None
    for block in blocks:
        if block.id == block_id:
            return block
    return None


def block_mismatch_message(options: list[str]) -> str:
    if not options:
        return "No such text at that block number."
    lines = ["No such text at that block number. Options:"]
    lines.extend(f"- {option}" for option in options)
    return "\n".join(lines)
