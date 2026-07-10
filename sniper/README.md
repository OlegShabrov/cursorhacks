# sniper

Image-first desktop automation for AI agents on Windows.

**For AI agents:** [`AGENTS.md`](AGENTS.md)

## Install

```powershell
python C:\cursor_hacks\sniper\sniper.py --install-deps
```

## Commands

```powershell
python C:\cursor_hacks\sniper\sniper.py windows
python C:\cursor_hacks\sniper\sniper.py analyze --window "Mixpanel"
python C:\cursor_hacks\sniper\sniper.py analyze --uid 265868
python C:\cursor_hacks\sniper\sniper.py click 3 "Save"
python C:\cursor_hacks\sniper\sniper.py dblclick 3 "Report.txt"
python C:\cursor_hacks\sniper\sniper.py drag 2 "Card" 7 "Trash"
python C:\cursor_hacks\sniper\sniper.py scroll 3 "Table" right --steps 5
python C:\cursor_hacks\sniper\sniper.py reset
```

Screenshots: `%USERPROFILE%\Documents\sniper\` (PNG only)

Cursor skill: `sniper` in `~/.cursor/skills/`.
