# Trafficlight

Fullscreen desktop overlay on Windows so you can step away while the agent works. Colors signal task state without reading chat. Stays on screen until dismissed with a click or any key.

## Install

1. Copy the `trafficlight` folder to `C:\cursor_hacks\trafficlight\` (or keep it anywhere and update paths in the skill).
2. Copy `SKILL.md` to `%USERPROFILE%\.cursor\skills\trafficlight\SKILL.md`.
3. Optional: copy `trafficlight-command.md` to `%USERPROFILE%\.cursor\commands\trafficlight.md` for `/trafficlight`.

Requires Windows with PowerShell and .NET WinForms (interactive desktop).

## Colors

| Color  | Meaning              |
|--------|----------------------|
| Yellow | Agent is working     |
| Red    | Your attention needed |
| Green  | Task done            |

## Manual test

```bat
C:\cursor_hacks\trafficlight\trafficlight.bat yellow
C:\cursor_hacks\trafficlight\trafficlight.bat red
C:\cursor_hacks\trafficlight\trafficlight.bat green
```

Each new color replaces the previous overlay.
