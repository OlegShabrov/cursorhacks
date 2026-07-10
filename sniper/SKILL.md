---
name: sniper
description: >-
  Windows desktop automation for AI agents: numbered screenshot blocks, immediate
  clicks and double-clicks with label verification, drags, scroll, automatic
  window focus/restore, keyboard typing into a chosen block. Use for native
  Windows apps — not browser MCP.
---

# sniper — Windows desktop automation (image-first)

**Script:** `C:\cursor_hacks\sniper\sniper.py`

---

## Mission

Sniper gives you eyes and hands on the real Windows desktop. You work with **screenshots with numbered blocks** and a small set of commands. The tool is a black box: you send a command, you get back a screenshot (and a short status). That is all you need.

The user stays in their own window (usually Cursor) — the tool handles window focusing automatically and always returns focus when done.

---

## The only two things you have

1. **Screenshots** — every action command returns a **fresh numbered screenshot taken AFTER the action**. Open it, study the full image. Block numbers come **only from the black square badges** drawn on the image.
2. **Commands** — listed below. Nothing else exists. Do not look for other files, dumps, or side channels.

---

## Windows: uid and title (stable addressing)

Every response carries a `windows` list. Each entry has a **stable `uid`** (never changes while the window exists) and a `title`:

```json
{"uid": 265868, "title": "Mixpanel — Яндекс Браузер", "focused": false}
```

Address windows **by uid** (preferred) or **by unique title substring** — never by position in the list; the order changes all the time.

```powershell
python C:\cursor_hacks\sniper\sniper.py analyze --uid 265868
python C:\cursor_hacks\sniper\sniper.py analyze --window "Mixpanel"
python C:\cursor_hacks\sniper\sniper.py minimize 265868
python C:\cursor_hacks\sniper\sniper.py maximize "Mixpanel"
```

---

## Commands

```powershell
python C:\cursor_hacks\sniper\sniper.py windows
python C:\cursor_hacks\sniper\sniper.py analyze --window "Mixpanel"
python C:\cursor_hacks\sniper\sniper.py click 4 "Save"
python C:\cursor_hacks\sniper\sniper.py dblclick 4 "Report.txt"

python C:\cursor_hacks\sniper\sniper.py drag 2 "Card" 7 "Trash"

python C:\cursor_hacks\sniper\sniper.py type 12 "Search" "hello" --enter
python C:\cursor_hacks\sniper\sniper.py scroll 15 "Table" right --steps 5
python C:\cursor_hacks\sniper\sniper.py hotkey "Ctrl+S"
python C:\cursor_hacks\sniper\sniper.py langs
python C:\cursor_hacks\sniper\sniper.py langs set ru en
python C:\cursor_hacks\sniper\sniper.py reset
```

| Command | What it does |
|---------|--------------|
| `windows` | Lists visible windows with stable `uid` + `title` (also included in every response) |
| `analyze --uid U` / `analyze --window "Title"` | Focuses the window, waits for UI to settle, returns numbered screenshot |
| `click N "label"` | Clicks block N (label verified), returns post-action numbered screenshot |
| `dblclick N "label"` | Double-clicks block N (label verified), returns post-action numbered screenshot |
| `drag A "from" B "to"` | Drags A→B (labels verified), returns post-action numbered screenshot |
| `type N "label" "text"` | Clicks block N (label verified), types text, returns post-action screenshot |
| `scroll N "label" DIRECTION [--steps N]` | Scrolls over block N: `up`/`down` = wheel, `left`/`right` = Shift+wheel |
| `hotkey "Ctrl+S"` | Presses a key combination (5s on-screen countdown), returns post-action screenshot |
| `langs` | Shows current OCR languages, available codes, installed models |
| `langs set ru en` | Sets OCR languages, downloads missing models, persists across sessions |
| `langs add ja` | Adds a language to the current OCR selection |
| `langs reset` | Resets OCR languages to default `ru en` |
| `minimize W` / `maximize W` / `close W` | Window management; W = uid or unique title substring |
| `reset` | Ends the session |

---

## Response fields (after every action)

Responses include `screenshot_timing: "after_action"` and `windows_timing: "after_action"`. The screenshot and the windows list always show the desktop **after** the requested command finished. `window_uid` / `window_title` identify the session's target window.

---

## Workflows

### Click

```
1. windows                    → find target uid (or use a unique title)
2. analyze --uid U            → open screenshot, find the block number and label
3. click N "label"            → click happens, post-action numbered screenshot returned
```

Pick id and label from the screenshot. If they match, the tool clicks immediately — no preview step.

### Type into a field

```
1. analyze --window "App"     → find the input field's block number on the screenshot
2. type 57 "Search" "query"   → clicks block 57, types, post-action screenshot returned
```

Always verify on the screenshot that the block you picked is really the input field you mean — there may be several similar-looking fields on screen.

### Scroll a table or panel

```
1. analyze --uid U
2. scroll 15 "Table" right --steps 5   → horizontal scroll (Shift+wheel), fresh screenshot
3. scroll 15 "Table" down --steps 3    → vertical scroll, fresh screenshot
```

Pick a block inside the scrollable area. Use `left`/`right` for horizontal scroll, `up`/`down` for vertical.

### Drag

```
1. analyze --uid U
2. drag 4 "Card" 9 "Trash"    → drag happens, post-action numbered screenshot returned
```

### Switch between windows

Never call `focus`. Just run `analyze --uid U` (or `--window "Title"`) for whichever window you need next — the tool focuses it, acts, and returns focus to the user's window automatically.

```
analyze --uid 265868  → click 3 "Save"                 (app one)
analyze --window "Notepad" → type 12 "Search" "hello"  (app two)
reset
```

---

## Agent rules

1. **Never run sniper commands in parallel.** If the response is `AnotherSniperBusy`, wait and retry — one command at a time.
2. **Non-English UI:** before `analyze`, run `langs set ru en` (or other codes). Use `langs` to see available codes and current selection.
3. Always open and study the **screenshot** after every command that returns one.
4. Block numbers come **only from black square badges** on the screenshot.
5. **Always pass block id and label together** — copy the visible text from the screenshot:
   `click 57 "Search"`, `dblclick 12 "Report.txt"`, `scroll 15 "Table" right`, `type 57 "Search" "query"`, `drag 4 "Card" 9 "Trash"`.
6. Before acting, verify on the screenshot that id and label point to the right element.
7. Address windows by **uid** (stable) or unique title substring — never by list position.
8. Never call `focus` — use `analyze --uid U` / `analyze --window "Title"`.
9. After any action, use the newly returned screenshot; the old one is stale.
10. Call `reset` when the task is done.

If id and label do not match, the tool rejects the command and suggests corrections.

---

## Setup (once)

```powershell
python C:\cursor_hacks\sniper\sniper.py --install-deps
```
