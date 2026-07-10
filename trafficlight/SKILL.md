---
name: trafficlight
description: >-
  Windows fullscreen color overlay for agent task lifecycle: yellow at task start
  (privacy while working), red when user attention is required, green when done.
  Use at the beginning of every agent task, when blocked on the user, when
  reporting errors or questions, when the task completes, or when the user says
  trafficlight, /trafficlight, светофор, жёлтый/красный/зелёный свет.
---

# Trafficlight

Fullscreen desktop overlay on Windows so the user does not need to watch the screen while the agent works. The overlay blocks casual peeking at chat and tool output. Stays visible until the user dismisses it (click or any key), or until a new color replaces it.

## Script location

`C:/cursor_hacks/trafficlight/trafficlight.ps1`

Wrapper: `C:/cursor_hacks/trafficlight/trafficlight.bat`

## Colors

| Color | Meaning | Run when |
|-------|---------|----------|
| `yellow` | Agent is working | **Immediately** at the start of every task — first action after understanding the request |
| `red` | User attention needed | Errors that block progress, need help, approval, credentials, ambiguous choices, or any question for the user |
| `green` | Task completed | Requested work is actually done and verified (build passed, fix confirmed, deliverable ready) |

## Lifecycle (mandatory)

1. **Task starts** → run `yellow` in the background (`block_until_ms: 0`) before other work. Do not skip this step.
2. **Agent needs the user** → run `red` (replaces yellow). Explain in chat what is needed.
3. **Task succeeds** → run `green` (replaces yellow/red). Only after the work truly succeeded.

If the user dismisses yellow while work continues, that is fine. Do not re-show yellow unless a new task starts.

## How to run

Always execute via Shell (do not only tell the user to run it):

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "C:/cursor_hacks/trafficlight/trafficlight.ps1" -Color yellow
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "C:/cursor_hacks/trafficlight/trafficlight.ps1" -Color red
```

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File "C:/cursor_hacks/trafficlight/trafficlight.ps1" -Color green
```

Or via batch:

```bat
C:\cursor_hacks\trafficlight\trafficlight.bat yellow
C:\cursor_hacks\trafficlight\trafficlight.bat red
C:\cursor_hacks\trafficlight\trafficlight.bat green
```

- **Yellow** at task start: background (`block_until_ms: 0`) so the agent keeps working.
- **Red** and **green**: background is fine; the user dismisses when ready.

Starting a new color automatically closes any existing trafficlight overlay.

## Rules

1. **Yellow first** on every new task — privacy screen while the agent runs.
2. **Red** when the user must act or answer — not for silent internal errors you can fix alone.
3. **Green** only after real success — e.g. tests pass, push succeeded, fix verified.
4. Run on the user's Windows machine; requires interactive desktop (PowerShell + WinForms).
5. Do not flash colors in a tight loop.

## Install (share this folder)

1. Copy this entire `trafficlight` folder to `C:\cursor_hacks\trafficlight\`.
2. Copy `SKILL.md` to `%USERPROFILE%\.cursor\skills\trafficlight\SKILL.md`.
3. Optional: copy `trafficlight-command.md` to `%USERPROFILE%\.cursor\commands\trafficlight.md`.
