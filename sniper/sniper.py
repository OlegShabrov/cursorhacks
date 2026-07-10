#!/usr/bin/env python3
"""
Image-first desktop automation for AI agents via OCR text blocks and icon detection.

Workflow: analyze -> click N "label" -> fresh screenshot ...
Drag: analyze -> drag A "from" B "to" -> fresh screenshot ...
Type/hotkey/window ops also return fresh screenshot after the action.
"""

from __future__ import annotations

import argparse
import json
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Callable

SCRIPT_DIR = Path(__file__).resolve().parent
DEFAULT_BLOCK_AX = 0.5
DEFAULT_BLOCK_AY = 0.5

# Internal fields never shown to the agent: the tool is a black box,
# the agent sees only screenshots and command results.
INTERNAL_RESPONSE_KEYS = {
    "response_file",
    "history_dir",
    "block_count",
    "detect_mode",
    "text_block_count",
    "icon_block_count",
    "blocks",
    "blocks_file",
    "window",
    "mode",
    "spec",
    "window_count",
}


def bootstrap() -> None:
    try:
        import mss  # noqa: F401
        import numpy  # noqa: F401
        from PIL import Image  # noqa: F401
    except ImportError:
        from deps import ensure_dependencies

        ensure_dependencies()


bootstrap()

from stdio_utf8 import configure_utf8_stdio  # noqa: E402
from annotate import draw_blocks  # noqa: E402
from block_verify import (  # noqa: E402
    block_labels_match,
    block_mismatch_message,
    build_block_mismatch_options,
    find_block_safe,
)
from blocks import TextBlock, block_point, find_block, group_words_into_blocks, renumber_blocks  # noqa: E402
from capture import capture_fullscreen, capture_window_region  # noqa: E402
from deps import ensure_dependencies  # noqa: E402
from icons import detect_icon_blocks  # noqa: E402
from paths import (  # noqa: E402
    HISTORY_DIR,
    LAST_RESPONSE_FILE,
    STATE_DIR,
    clear_session_artifacts,
    clear_session_history,
    ensure_history_dir,
    ensure_state_dir,
)
from abort_user import UserAbortedError, clear_abort_state  # noqa: E402
from cleanup import emergency_cleanup  # noqa: E402
from keyboard_win32 import TYPE_DURATION_SECONDS, parse_hotkey, press_hotkey, type_text  # noqa: E402
from mouse_win32 import click_at, double_click_at, drag_from_to, scroll_at  # noqa: E402
from overlay_client import (  # noqa: E402
    HOTKEY_COUNTDOWN_SECONDS,
    analyze_progress,
    reclaim_stale_overlay,
    run_hotkey_countdown,
    stop_overlay,
    sync_agent_chrome,
)
from ocr_cache import recognize_words_cached  # noqa: E402
from instance_lock import SniperBusyError, acquire_sniper_lock  # noqa: E402
from ocr_langs import add_languages, list_catalog, reset_languages, set_languages  # noqa: E402
from session import (  # noqa: E402
    SessionData,
    clear_session,
    load_session,
    require_phase,
    require_session,
    save_session,
)
from stability import StabilityResult, wait_for_stable, wait_until_quiet  # noqa: E402
from window_win32 import (  # noqa: E402
    WindowInfo,
    close_window,
    focus_window,
    get_foreground_hwnd,
    list_windows,
    maximize_window,
    minimize_window,
    resolve_window,
    resolve_window_selector,
    restore_foreground,
    window_entry_for_agent,
)


def _write_stdout(text: str) -> None:
    try:
        sys.stdout.write(text)
        sys.stdout.write("\n")
        sys.stdout.flush()
    except UnicodeEncodeError:
        sys.stdout.buffer.write(text.encode("utf-8", errors="replace"))
        sys.stdout.buffer.write(b"\n")
        sys.stdout.buffer.flush()


def fresh_windows_snapshot() -> tuple[list[WindowInfo], list[dict[str, object]]]:
    entries = list_windows()
    agent_windows = [window_entry_for_agent(entry) for entry in entries]
    return entries, agent_windows


def emit(payload: dict[str, Any]) -> None:
    ensure_history_dir()
    ensure_state_dir()
    full = dict(payload)
    window_entries, agent_windows = fresh_windows_snapshot()
    full["windows"] = agent_windows
    full["window_count"] = len(agent_windows)

    session = load_session()
    if session is not None and session.window is not None:
        session_hwnd = int(session.window["hwnd"])
        if any(entry.hwnd == session_hwnd for entry in window_entries):
            full["window_uid"] = session_hwnd
            full["window_title"] = str(session.window.get("title", ""))

    # Screenshot and windows always reflect the desktop AFTER the requested action.
    if "screenshot" in full and full["screenshot"]:
        full.setdefault("screenshot_timing", "after_action")
        full.setdefault(
            "screenshot_note",
            "Screenshot captured after the requested action; it shows the resulting UI.",
        )
    full.setdefault("windows_timing", "after_action")
    full.setdefault(
        "windows_note",
        "Window list captured after the requested action. Window uid is stable for a window's lifetime.",
    )

    # Full payload (with internals) goes to the private state dir for the developer.
    debug_text = json.dumps(full, ensure_ascii=False)
    LAST_RESPONSE_FILE.write_text(debug_text, encoding="utf-8")
    # The agent-facing response is stripped of all internals.
    agent_payload = {key: value for key, value in full.items() if key not in INTERNAL_RESPONSE_KEYS}
    _write_stdout(json.dumps(agent_payload, ensure_ascii=False))


def emit_error(error: str, message: str, **extra: Any) -> int:
    payload: dict[str, Any] = {"ok": False, "error": error, "message": message, **extra}
    emit(payload)
    return 1


def emit_user_aborted(action: str, phase: str, message: str) -> int:
    emergency_cleanup(clear_session=False)
    return emit_error("UserAborted", message, action=action, phase=phase, aborted=True)


def session_window(session: SessionData) -> WindowInfo | None:
    if session.window is None:
        return None
    try:
        return resolve_window(hwnd=session.window["hwnd"], title=None)
    except LookupError:
        return None


def focus_target_window(window: WindowInfo | None) -> None:
    if window is not None:
        focus_window(window)


def prepare_agent_action(session: SessionData | None = None) -> None:
    clear_abort_state()
    if session is not None:
        focus_target_window(session_window(session))
    sync_agent_chrome(True)


def block_click_point(block: TextBlock) -> tuple[int, int]:
    return block_point(block, DEFAULT_BLOCK_AX, DEFAULT_BLOCK_AY)


def window_to_dict(window: WindowInfo) -> dict[str, Any]:
    return {
        "hwnd": window.hwnd,
        "title": window.title,
        "left": window.left,
        "top": window.top,
        "width": window.width,
        "height": window.height,
        "right": window.right,
        "bottom": window.bottom,
    }


def add_window_args(parser: argparse.ArgumentParser) -> None:
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--window", metavar="TITLE", help="Window title substring (must be unique).")
    group.add_argument("--uid", type=int, metavar="UID", help="Stable window uid from windows list.")


def resolve_window_from_args(args: argparse.Namespace) -> WindowInfo | None:
    if args.window is None and args.uid is None:
        return None
    return resolve_window(hwnd=args.uid, title=args.window)


def capture_frame(window: WindowInfo | None):
    if window is None:
        image, screen_w, screen_h = capture_fullscreen()
        return image, screen_w, screen_h, 0, 0, "fullscreen", None
    image, screen_w, screen_h, origin_x, origin_y = capture_window_region(window)
    return image, screen_w, screen_h, origin_x, origin_y, "window", window


def save_png(image, stamp: str, label: str) -> str:
    from PIL import Image

    ensure_history_dir()
    path = HISTORY_DIR / f"{stamp}_{label}.png"
    if image.mode == "RGBA":
        rgb = Image.new("RGB", image.size, (255, 255, 255))
        rgb.paste(image, mask=image.split()[3])
    elif image.mode != "RGB":
        rgb = image.convert("RGB")
    else:
        rgb = image
    palette = rgb.quantize(colors=256)
    palette.save(path, format="PNG", optimize=True)
    return str(path)


def save_blocks(blocks: list[TextBlock], stamp: str, label: str) -> str:
    ensure_state_dir()
    path = STATE_DIR / f"{stamp}_{label}_blocks.json"
    path.write_text(
        json.dumps([block.to_dict() for block in blocks], ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    return str(path)


def base_payload(
    *,
    action: str,
    phase: str,
    screenshot: str | None = None,
    session: SessionData | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "ok": True,
        "action": action,
        "phase": phase,
        "history_dir": str(HISTORY_DIR),
    }
    if screenshot is not None:
        payload["screenshot"] = screenshot
    if session is not None:
        payload["block_count"] = len(session.blocks)
        payload["detect_mode"] = session.detect_mode
        if session.selected_block_id is not None:
            payload["selected_block_id"] = session.selected_block_id
        if session.drag_to_block_id is not None:
            payload["from_block_id"] = session.selected_block_id
            payload["to_block_id"] = session.drag_to_block_id
    return payload


def build_session_from_capture(
    *,
    image,
    screen_w: int,
    screen_h: int,
    origin_x: int,
    origin_y: int,
    mode: str,
    window: WindowInfo | None,
    blocks: list[TextBlock],
    blocks_file: str,
    screenshots: dict[str, str],
    phase: str,
    detect_mode: str,
    selected_block_id: int | None = None,
    anchor_ax: float = 0.5,
    anchor_ay: float = 0.5,
) -> SessionData:
    return SessionData(
        phase=phase,
        timestamp=datetime.now().strftime("%Y%m%d_%H%M%S_%f"),
        mode=mode,
        screen_width=screen_w,
        screen_height=screen_h,
        origin_x=origin_x,
        origin_y=origin_y,
        image_width=image.size[0],
        image_height=image.size[1],
        window=window_to_dict(window) if window else None,
        blocks=[block.to_dict() for block in blocks],
        selected_block_id=selected_block_id,
        anchor_ax=anchor_ax,
        anchor_ay=anchor_ay,
        detect_mode=detect_mode,
        screenshots=screenshots,
        blocks_file=blocks_file,
    )


def detect_blocks(
    image,
    *,
    origin_x: int,
    origin_y: int,
    detect_mode: str,
    progress=None,
) -> list[TextBlock]:
    if detect_mode == "both":
        detect_mode = "text"
    if detect_mode == "text":
        words, _cache_stats = recognize_words_cached(image, origin_x, origin_y, progress=progress)
        return group_words_into_blocks(words, image, origin_x=origin_x, origin_y=origin_y)
    if detect_mode == "icon":
        return renumber_blocks(detect_icon_blocks(image, origin_x, origin_y, []))
    raise ValueError(f"Unsupported detect mode: {detect_mode!r}. Use 'text' or 'icon'.")


def analyze_image(
    image,
    *,
    origin_x: int,
    origin_y: int,
    stamp: str,
    detect_mode: str,
    progress=None,
) -> tuple[list[TextBlock], str, str]:
    if progress is not None:
        progress(0.12)
    ocr_progress = None
    if progress is not None:
        ocr_progress = lambda fraction: progress(0.12 + 0.7 * max(0.0, min(1.0, fraction)))  # noqa: E731
    blocks = detect_blocks(
        image,
        origin_x=origin_x,
        origin_y=origin_y,
        detect_mode=detect_mode,
        progress=ocr_progress,
    )
    if progress is not None:
        progress(0.82)
    blocks_file = save_blocks(blocks, stamp, "analyze")
    if blocks:
        marked = draw_blocks(image, blocks, origin_x=origin_x, origin_y=origin_y)
        screenshot = save_png(marked, stamp, "analyze")
    else:
        screenshot = save_png(image, stamp, "analyze_empty")
    if progress is not None:
        progress(0.96)
    return blocks, blocks_file, screenshot


def verify_block_label(
    blocks: list[TextBlock],
    block_id: int,
    expected_label: str,
    *,
    action: str,
    phase: str,
) -> TextBlock | None:
    if block_id < 1 or block_id > len(blocks):
        emit_error(
            "InvalidBlockId",
            f"Block id must be between 1 and {len(blocks)}, got {block_id}.",
            action=action,
            phase=phase,
            block_count=len(blocks),
        )
        return None

    block = find_block_safe(blocks, block_id)
    if block is None:
        emit_error(
            "InvalidBlockId",
            f"Block id {block_id} not found.",
            action=action,
            phase=phase,
        )
        return None

    if block_labels_match(expected_label, block):
        return block

    options = build_block_mismatch_options(blocks, block_id, expected_label)
    emit_error(
        "BlockTextMismatch",
        block_mismatch_message(options),
        action=action,
        phase=phase,
        block_id=block_id,
        block_label=expected_label.strip(),
        options=options,
    )
    return None


def _capture_from_session(session: SessionData):
    window = None
    if session.window is not None:
        window = resolve_window(hwnd=session.window["hwnd"], title=None)
    return capture_frame(window)


def stability_payload(stability: StabilityResult) -> dict[str, Any]:
    return {
        "status": stability.status,
        "elapsed_seconds": round(stability.elapsed_seconds, 2),
        "last_change_ratio": round(stability.last_change_ratio, 4),
    }


def reanalyze_session(
    session: SessionData,
    stamp: str,
    *,
    action: str,
    extra: dict[str, Any] | None = None,
) -> int:
    focus_target_window(session_window(session))
    time.sleep(0.25)
    image, screen_w, screen_h, origin_x, origin_y, mode, window_info = _capture_from_session(session)
    with analyze_progress() as progress:
        progress(0.08)
        blocks, blocks_file, screenshot = analyze_image(
            image,
            origin_x=origin_x,
            origin_y=origin_y,
            stamp=stamp,
            detect_mode=session.detect_mode,
            progress=progress,
        )
    if not blocks:
        emit(
            {
                "ok": False,
                "action": action,
                "phase": "analyzed",
                "error": "NoBlocksDetected",
                "message": "Action completed but no blocks were detected on screen.",
                "screenshot": screenshot,
                "history_dir": str(HISTORY_DIR),
            }
        )
        return 1

    new_session = build_session_from_capture(
        image=image,
        screen_w=screen_w,
        screen_h=screen_h,
        origin_x=origin_x,
        origin_y=origin_y,
        mode=mode,
        window=window_info,
        blocks=blocks,
        blocks_file=blocks_file,
        screenshots={"analyze": screenshot},
        phase="analyzed",
        detect_mode=session.detect_mode,
    )
    save_session(new_session)
    payload = base_payload(action=action, phase="analyzed", screenshot=screenshot, session=new_session)
    if extra:
        payload.update(extra)
    emit(payload)
    return 0


def finish_with_stability(
    *,
    session: SessionData,
    before_image,
    stamp: str,
    action: str,
    perform_action: Callable[[], None],
    extra: dict[str, Any] | None = None,
) -> int:
    before_path = save_png(before_image, stamp, f"before_{action}")
    session.screenshots[f"before_{action}"] = before_path
    save_session(session)

    perform_action()

    def capture_fn():
        image, *_rest = _capture_from_session(session)
        return image

    stability = wait_for_stable(before_image, capture_fn)
    image, screen_w, screen_h, origin_x, origin_y, mode, window_info = _capture_from_session(session)

    if stability.status == "stable" and stability.image is not None:
        post_image = stability.image
    else:
        post_image = stability.image or image

    with analyze_progress() as progress:
        new_blocks, blocks_file, screenshot = analyze_image(
            post_image,
            origin_x=origin_x,
            origin_y=origin_y,
            stamp=stamp,
            detect_mode=session.detect_mode,
            progress=progress,
        )

    stability_info = stability_payload(stability)
    screenshots = {f"before_{action}": before_path, "analyze": screenshot}

    if new_blocks:
        new_session = build_session_from_capture(
            image=post_image,
            screen_w=screen_w,
            screen_h=screen_h,
            origin_x=origin_x,
            origin_y=origin_y,
            mode=mode,
            window=window_info,
            blocks=new_blocks,
            blocks_file=blocks_file,
            screenshots=screenshots,
            phase="analyzed",
            detect_mode=session.detect_mode,
        )
        save_session(new_session)
    else:
        new_session = None

    if stability.status == "stable" and stability.image is not None:
        if not new_blocks:
            payload = {
                "ok": False,
                "action": action,
                "phase": "analyzed",
                "error": "NoBlocksDetected",
                "message": "Screen stabilized but no blocks were detected.",
                "screenshot": screenshot,
                "stability": stability_info,
                "block_count": 0,
                "history_dir": str(HISTORY_DIR),
            }
            if extra:
                payload.update(extra)
            emit(payload)
            return 1

        payload = base_payload(action=action, phase="analyzed", screenshot=screenshot, session=new_session)
        payload["stability"] = stability_info
        if extra:
            payload.update(extra)
        emit(payload)
        return 0

    payload = {
        "ok": False,
        "action": action,
        "phase": "analyzed" if new_session is not None else session.phase,
        "error": stability.status,
        "message": (
            "No screen change within 10 seconds."
            if stability.status == "no_change_10s"
            else "Screen kept changing for 10 seconds without stabilizing."
        ),
        "screenshot": screenshot,
        "stability": stability_info,
        "history_dir": str(HISTORY_DIR),
    }
    if new_session is not None:
        payload["block_count"] = len(new_blocks)
        payload["detect_mode"] = session.detect_mode
    else:
        payload["block_count"] = 0
    if extra:
        payload.update(extra)
    emit(payload)
    return 1


def cmd_windows(_args: argparse.Namespace) -> int:
    emit({"ok": True, "action": "windows", "phase": "idle"})
    return 0


def cmd_focus(args: argparse.Namespace) -> int:
    try:
        window = resolve_window_selector(args.window)
        focus_window(window)
        emit(
            {
                "ok": True,
                "action": "focus",
                "phase": "idle",
                "window_uid": window.hwnd,
                "title": window.title,
                "focused": True,
            }
        )
        return 0
    except LookupError as exc:
        return emit_error("InvalidWindow", str(exc), action="focus", phase="idle")
    except RuntimeError as exc:
        return emit_error("FocusFailed", str(exc), action="focus", phase="idle")
    except Exception as exc:
        return emit_error(type(exc).__name__, str(exc), action="focus", phase="idle")


def cmd_analyze(args: argparse.Namespace) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    detect_mode = args.detect
    try:
        clear_session_artifacts()
        window = resolve_window_from_args(args)
        focus_target_window(window)
        # Wait for post-focus redraws to finish before OCR (apps often settle slowly).
        def capture_fn():
            frame, *_rest = capture_frame(window)
            return frame

        stability = wait_until_quiet(capture_fn)
        # Single capture supplies both the frame and its geometry, so the
        # session and the agent screenshot describe the exact same pixels.
        image, screen_w, screen_h, origin_x, origin_y, mode, window_info = capture_frame(window)

        with analyze_progress() as progress:
            progress(0.08)
            blocks, blocks_file, screenshot = analyze_image(
                image,
                origin_x=origin_x,
                origin_y=origin_y,
                stamp=stamp,
                detect_mode=detect_mode,
                progress=progress,
            )
        if not blocks:
            emit(
                {
                    "ok": False,
                    "action": "analyze",
                    "phase": "idle",
                    "error": "NoBlocksDetected",
                    "message": f"No {detect_mode} blocks detected on screen.",
                    "screenshot": screenshot,
                    "block_count": 0,
                    "detect_mode": detect_mode,
                    "stability": stability_payload(stability),
                }
            )
            return 1

        session = build_session_from_capture(
            image=image,
            screen_w=screen_w,
            screen_h=screen_h,
            origin_x=origin_x,
            origin_y=origin_y,
            mode=mode,
            window=window_info,
            blocks=blocks,
            blocks_file=blocks_file,
            screenshots={"analyze": screenshot},
            phase="analyzed",
            detect_mode=detect_mode,
        )
        save_session(session)
        clear_abort_state()
        payload = base_payload(action="analyze", phase="analyzed", screenshot=screenshot, session=session)
        payload["stability"] = stability_payload(stability)
        emit(payload)
        return 0
    except Exception as exc:
        return emit_error(type(exc).__name__, str(exc), action="analyze", phase="idle")


def cmd_window_action(
    args: argparse.Namespace,
    *,
    action: str,
    operation: Callable[[WindowInfo], None],
) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    try:
        window = resolve_window_selector(args.window)
        operation(window)
        session = load_session()
        if session is not None and session.phase == "analyzed":
            return reanalyze_session(
                session,
                stamp,
                action=action,
                extra={"window_uid": window.hwnd, "title": window.title},
            )
        emit(
            {
                "ok": True,
                "action": action,
                "phase": "idle",
                "window_uid": window.hwnd,
                "title": window.title,
            }
        )
        return 0
    except LookupError as exc:
        return emit_error("InvalidWindow", str(exc), action=action, phase="idle")
    except RuntimeError as exc:
        return emit_error("WindowActionFailed", str(exc), action=action, phase="idle")
    except Exception as exc:
        return emit_error(type(exc).__name__, str(exc), action=action, phase="idle")


def cmd_click(args: argparse.Namespace) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    try:
        session = require_session()
        require_phase(session, "analyzed")
        blocks = session.block_objects()
        block = verify_block_label(
            blocks,
            args.block_id,
            args.label,
            action="click",
            phase=session.phase,
        )
        if block is None:
            return 1
        target_x, target_y = block_click_point(block)
        prepare_agent_action(session)
        before_image, *_rest = _capture_from_session(session)
        return finish_with_stability(
            session=session,
            before_image=before_image,
            stamp=stamp,
            action="click",
            perform_action=lambda: click_at(target_x, target_y),
            extra={"block_id": args.block_id, "block_label": args.label},
        )
    except UserAbortedError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_user_aborted("click", phase, str(exc))
    except RuntimeError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_error("InvalidPhase", str(exc), action="click", phase=phase)
    except LookupError as exc:
        return emit_error("SessionMissing", str(exc), action="click", phase="idle")
    except Exception as exc:
        return emit_error(type(exc).__name__, str(exc), action="click", phase="idle")


def cmd_dblclick(args: argparse.Namespace) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    try:
        session = require_session()
        require_phase(session, "analyzed")
        blocks = session.block_objects()
        block = verify_block_label(
            blocks,
            args.block_id,
            args.label,
            action="dblclick",
            phase=session.phase,
        )
        if block is None:
            return 1
        target_x, target_y = block_click_point(block)
        prepare_agent_action(session)
        before_image, *_rest = _capture_from_session(session)
        return finish_with_stability(
            session=session,
            before_image=before_image,
            stamp=stamp,
            action="dblclick",
            perform_action=lambda: double_click_at(target_x, target_y),
            extra={"block_id": args.block_id, "block_label": args.label},
        )
    except UserAbortedError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_user_aborted("dblclick", phase, str(exc))
    except RuntimeError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_error("InvalidPhase", str(exc), action="dblclick", phase=phase)
    except LookupError as exc:
        return emit_error("SessionMissing", str(exc), action="dblclick", phase="idle")
    except Exception as exc:
        return emit_error(type(exc).__name__, str(exc), action="dblclick", phase="idle")


def cmd_drag(args: argparse.Namespace) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    try:
        session = require_session()
        require_phase(session, "analyzed")
        blocks = session.block_objects()
        from_block = verify_block_label(
            blocks,
            args.from_id,
            args.from_label,
            action="drag",
            phase=session.phase,
        )
        if from_block is None:
            return 1
        to_block = verify_block_label(
            blocks,
            args.to_id,
            args.to_label,
            action="drag",
            phase=session.phase,
        )
        if to_block is None:
            return 1
        from_x, from_y = block_click_point(from_block)
        to_x, to_y = block_click_point(to_block)
        prepare_agent_action(session)
        before_image, *_rest = _capture_from_session(session)
        return finish_with_stability(
            session=session,
            before_image=before_image,
            stamp=stamp,
            action="drag",
            perform_action=lambda: drag_from_to(from_x, from_y, to_x, to_y),
            extra={
                "from_block_id": args.from_id,
                "from_block_label": args.from_label,
                "to_block_id": args.to_id,
                "to_block_label": args.to_label,
            },
        )
    except UserAbortedError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_user_aborted("drag", phase, str(exc))
    except RuntimeError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_error("InvalidPhase", str(exc), action="drag", phase=phase)
    except LookupError as exc:
        return emit_error("SessionMissing", str(exc), action="drag", phase="idle")
    except Exception as exc:
        return emit_error(type(exc).__name__, str(exc), action="drag", phase="idle")


def cmd_type(args: argparse.Namespace) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    try:
        session = require_session()
        require_phase(session, "analyzed")
        blocks = session.block_objects()
        block = verify_block_label(
            blocks,
            args.block_id,
            args.label,
            action="type",
            phase=session.phase,
        )
        if block is None:
            return 1
        target_x, target_y = block_click_point(block)
        clear_abort_state()
        focus_target_window(session_window(session))
        before_image, *_rest = _capture_from_session(session)

        def perform_type() -> None:
            click_at(target_x, target_y)
            time.sleep(0.15)
            focus_target_window(session_window(session))
            type_text(args.text, duration=TYPE_DURATION_SECONDS, press_enter=args.enter)

        return finish_with_stability(
            session=session,
            before_image=before_image,
            stamp=stamp,
            action="type",
            perform_action=perform_type,
            extra={
                "block_id": args.block_id,
                "block_label": args.label,
                "text": args.text,
                "press_enter": args.enter,
            },
        )
    except UserAbortedError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_user_aborted("type", phase, str(exc))
    except RuntimeError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_error("InvalidPhase", str(exc), action="type", phase=phase)
    except LookupError as exc:
        return emit_error("SessionMissing", str(exc), action="type", phase="idle")
    except Exception as exc:
        return emit_error(type(exc).__name__, str(exc), action="type", phase="idle")


def cmd_scroll(args: argparse.Namespace) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    try:
        session = require_session()
        require_phase(session, "analyzed")
        blocks = session.block_objects()
        block = verify_block_label(
            blocks,
            args.block_id,
            args.label,
            action="scroll",
            phase=session.phase,
        )
        if block is None:
            return 1
        target_x, target_y = block_click_point(block)
        clear_abort_state()
        focus_target_window(session_window(session))
        before_image, *_rest = _capture_from_session(session)
        return finish_with_stability(
            session=session,
            before_image=before_image,
            stamp=stamp,
            action="scroll",
            perform_action=lambda: scroll_at(target_x, target_y, args.direction, steps=args.steps),
            extra={
                "block_id": args.block_id,
                "block_label": args.label,
                "direction": args.direction,
                "steps": args.steps,
            },
        )
    except UserAbortedError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_user_aborted("scroll", phase, str(exc))
    except ValueError as exc:
        return emit_error("InvalidScroll", str(exc), action="scroll", phase="idle")
    except RuntimeError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_error("InvalidPhase", str(exc), action="scroll", phase=phase)
    except LookupError as exc:
        return emit_error("SessionMissing", str(exc), action="scroll", phase="idle")
    except Exception as exc:
        return emit_error(type(exc).__name__, str(exc), action="scroll", phase="idle")


def cmd_hotkey(args: argparse.Namespace) -> int:
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    try:
        parsed = parse_hotkey(args.keys)
        labels = [label for label, _vk in parsed]
        session = require_session()
        require_phase(session, "analyzed")
        prepare_agent_action(session)
        result = run_hotkey_countdown(labels, seconds=HOTKEY_COUNTDOWN_SECONDS)
        if result in {"countdown_cancelled", "countdown_aborted"}:
            message = (
                "Hotkey countdown cancelled by user (Escape)."
                if result == "countdown_aborted"
                else "Hotkey countdown cancelled by user."
            )
            return emit_user_aborted("hotkey", session.phase, message)
        if result != "countdown_done":
            return emit_error(
                "HotkeyTimeout",
                "Hotkey countdown did not complete.",
                action="hotkey",
                phase=session.phase,
            )
        before_image, *_rest = _capture_from_session(session)
        pressed_keys: list[str] = []

        def perform_hotkey() -> None:
            pressed_keys.extend(press_hotkey(args.keys))

        return finish_with_stability(
            session=session,
            before_image=before_image,
            stamp=stamp,
            action="hotkey",
            perform_action=perform_hotkey,
            extra={"keys": pressed_keys, "spec": args.keys},
        )
    except UserAbortedError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_user_aborted("hotkey", phase, str(exc))
    except ValueError as exc:
        return emit_error("InvalidHotkey", str(exc), action="hotkey", phase="idle")
    except RuntimeError as exc:
        session = load_session()
        phase = session.phase if session else "idle"
        return emit_error("InvalidPhase", str(exc), action="hotkey", phase=phase)
    except LookupError as exc:
        return emit_error("SessionMissing", str(exc), action="hotkey", phase="idle")
    except Exception as exc:
        return emit_error(type(exc).__name__, str(exc), action="hotkey", phase="idle")


def cmd_reset(_args: argparse.Namespace) -> int:
    clear_session_history()
    emit({"ok": True, "action": "reset", "phase": "idle", "message": "Session cleared."})
    return 0


def cmd_langs(args: argparse.Namespace) -> int:
    try:
        if args.langs_action == "set":
            config = set_languages(args.codes)
            payload = {
                "ok": True,
                "action": "langs",
                "subaction": "set",
                "current": config["languages"],
                "models": config["models"],
                "fingerprint": config["fingerprint"],
                "message": "OCR languages saved and models ready.",
            }
        elif args.langs_action == "add":
            config = add_languages(args.codes)
            payload = {
                "ok": True,
                "action": "langs",
                "subaction": "add",
                "current": config["languages"],
                "models": config["models"],
                "fingerprint": config["fingerprint"],
                "message": "OCR languages added and models ready.",
            }
        elif args.langs_action == "reset":
            config = reset_languages()
            payload = {
                "ok": True,
                "action": "langs",
                "subaction": "reset",
                "current": config["languages"],
                "models": config["models"],
                "fingerprint": config["fingerprint"],
                "message": "OCR languages reset to default.",
            }
        else:
            payload = {"ok": True, "action": "langs", "subaction": "show", **list_catalog()}
        emit(payload)
        return 0
    except ValueError as exc:
        return emit_error("InvalidLanguage", str(exc), action="langs", phase="idle")
    except (OSError, RuntimeError, FileNotFoundError) as exc:
        return emit_error(type(exc).__name__, str(exc), action="langs", phase="idle")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Image-first desktop automation via text and icon blocks."
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    analyze_parser = subparsers.add_parser("analyze", help="Detect blocks and return numbered screenshot.")
    analyze_parser.add_argument(
        "--detect",
        choices=["text", "icon"],
        default="text",
        help="Detection mode: text (default) OCR blocks, or icon blocks.",
    )
    add_window_args(analyze_parser)

    click_parser = subparsers.add_parser(
        "click",
        help="Click block N immediately (label verified), then return fresh screenshot.",
    )
    click_parser.add_argument("block_id", type=int, help="Block number from analyze screenshot.")
    click_parser.add_argument("label", help="Block text from screenshot (verified before click).")

    dblclick_parser = subparsers.add_parser(
        "dblclick",
        help="Double-click block N immediately (label verified), then return fresh screenshot.",
    )
    dblclick_parser.add_argument("block_id", type=int, help="Block number from analyze screenshot.")
    dblclick_parser.add_argument("label", help="Block text from screenshot (verified before double-click).")

    drag_parser = subparsers.add_parser(
        "drag",
        help="Drag from block A to block B immediately (labels verified), then return fresh screenshot.",
    )
    drag_parser.add_argument("from_id", type=int, help="Source block number.")
    drag_parser.add_argument("from_label", help="Source block text from screenshot.")
    drag_parser.add_argument("to_id", type=int, help="Destination block number.")
    drag_parser.add_argument("to_label", help="Destination block text from screenshot.")

    type_parser = subparsers.add_parser("type", help="Click block N, then type text.")
    type_parser.add_argument("block_id", type=int, help="Block number to click before typing.")
    type_parser.add_argument("label", help="Block text from screenshot (verified before click).")
    type_parser.add_argument("text", help="Text to type after clicking the block.")
    type_parser.add_argument("--enter", action="store_true", help="Press Enter after typing.")

    hotkey_parser = subparsers.add_parser("hotkey", help="Show hotkey countdown, then press keys.")
    hotkey_parser.add_argument("keys", help='Key combination, e.g. "Ctrl+Shift+P".')

    scroll_parser = subparsers.add_parser(
        "scroll",
        help="Move to block N and scroll wheel (Shift+wheel for left/right).",
    )
    scroll_parser.add_argument("block_id", type=int, help="Block number over the scroll target.")
    scroll_parser.add_argument("label", help="Block text from screenshot (verified before scroll).")
    scroll_parser.add_argument(
        "direction",
        choices=["up", "down", "left", "right"],
        help="Scroll direction: up/down = wheel, left/right = Shift+wheel.",
    )
    scroll_parser.add_argument(
        "--steps",
        type=int,
        default=3,
        metavar="N",
        help="Number of wheel notches (default: 3).",
    )

    subparsers.add_parser("reset", help="Clear session and exit automation loop.")
    subparsers.add_parser("windows", help="List visible windows with stable uids and titles.")

    langs_parser = subparsers.add_parser(
        "langs",
        help="Show or configure OCR target languages (persisted across sessions).",
    )
    langs_subparsers = langs_parser.add_subparsers(dest="langs_action")
    langs_subparsers.add_parser("reset", help="Reset OCR languages to default ru+en.")
    langs_set = langs_subparsers.add_parser("set", help="Replace OCR languages and download models.")
    langs_set.add_argument("codes", nargs="+", help="Language codes, e.g. ru en de ja.")
    langs_add = langs_subparsers.add_parser("add", help="Add OCR languages and download models.")
    langs_add.add_argument("codes", nargs="+", help="Language codes to add.")

    window_selector_help = "Window uid from windows list, or unique title substring."
    focus_parser = subparsers.add_parser(
        "focus",
        help="(Advanced) Focus a window. Prefer analyze --window/--uid; focus is restored automatically.",
    )
    focus_parser.add_argument("window", help=window_selector_help)
    minimize_parser = subparsers.add_parser("minimize", help="Minimize a window.")
    minimize_parser.add_argument("window", help=window_selector_help)
    maximize_parser = subparsers.add_parser("maximize", help="Maximize a window.")
    maximize_parser.add_argument("window", help=window_selector_help)
    close_parser = subparsers.add_parser("close", help="Close a window.")
    close_parser.add_argument("window", help=window_selector_help)

    return parser


def main(argv: list[str] | None = None) -> int:
    configure_utf8_stdio()
    argv = list(argv if argv is not None else sys.argv[1:])
    if "--install-deps" in argv:
        with acquire_sniper_lock():
            ensure_dependencies()
            emit({"ok": True, "action": "install-deps", "phase": "idle", "message": "dependencies installed"})
        return 0

    parser = build_parser()
    args = parser.parse_args(argv)
    command = args.command

    try:
        with acquire_sniper_lock():
            reclaim_stale_overlay()
            caller_hwnd = get_foreground_hwnd()
            try:
                if command == "windows":
                    return cmd_windows(args)
                if command == "focus":
                    return cmd_focus(args)
                if command == "minimize":
                    return cmd_window_action(args, action="minimize", operation=minimize_window)
                if command == "maximize":
                    return cmd_window_action(args, action="maximize", operation=maximize_window)
                if command == "close":
                    return cmd_window_action(args, action="close", operation=close_window)
                if command == "analyze":
                    return cmd_analyze(args)
                if command == "click":
                    return cmd_click(args)
                if command == "dblclick":
                    return cmd_dblclick(args)
                if command == "drag":
                    return cmd_drag(args)
                if command == "type":
                    return cmd_type(args)
                if command == "hotkey":
                    return cmd_hotkey(args)
                if command == "scroll":
                    return cmd_scroll(args)
                if command == "reset":
                    return cmd_reset(args)
                if command == "langs":
                    return cmd_langs(args)

                parser.print_help()
                return 0
            finally:
                restore_foreground(caller_hwnd)
                stop_overlay()
    except SniperBusyError:
        return emit_error(
            "AnotherSniperBusy",
            "Another sniper command is running. Wait and retry; never run sniper in parallel.",
            phase="idle",
        )


if __name__ == "__main__":
    raise SystemExit(main())
