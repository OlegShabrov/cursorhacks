# sniper — AI agent protocol (image-first)

**Path:** `C:\cursor_hacks\sniper\sniper.py`

The tool is a **black box**. You have exactly two things: **screenshots** it returns and the **commands** below. Do not look for or rely on anything else.

## Windows: stable uid + title

- Every response includes a fresh `windows` list. Each entry: `{"uid": <stable id>, "title": "...", "focused": bool}`.
- **`uid` never changes while the window exists** — safe to reuse across commands.
- Address windows by `uid` (preferred) or by unique `title` substring. List order is meaningless.
- Never call `focus`. Pass `--uid U` or `--window "Title"` to `analyze` — the tool focuses that window, acts, and restores the user's window when done.
- To switch apps, just run `analyze --uid U` for the other window.

## Workflows

**Click:** `analyze` → `click N "label"` → post-action numbered screenshot  
**Double-click:** `analyze` → `dblclick N "label"` → post-action numbered screenshot  
**Drag:** `analyze` → `drag A "from" B "to"` → post-action numbered screenshot  
**Type:** `analyze` → `type N "label" "text"` → post-action numbered screenshot  
**Scroll:** `analyze` → `scroll N "label" up|down|left|right [--steps N]` → post-action numbered screenshot  

Every action returns a screenshot and windows list captured **after** the action (`screenshot_timing` / `windows_timing` = `after_action`). The tool itself continues from that same post-action state — what you see is what it has.

## Commands

| Command | Purpose |
|---------|---------|
| `windows` | List visible windows with stable `uid` + `title` (attached to every response) |
| `analyze [--uid U | --window "Title"]` | Focus, wait for UI settle, numbered screenshot |
| `click N "label"` | Click block N (label verified), return post-action screenshot |
| `dblclick N "label"` | Double-click block N (label verified), return post-action screenshot |
| `drag A "from" B "to"` | Drag A→B (labels verified), return post-action screenshot |
| `type N "label" TEXT [--enter]` | Click block N (label verified), type text, return post-action screenshot |
| `scroll N "label" DIR [--steps N]` | Scroll over block N: up/down = wheel, left/right = Shift+wheel |
| `hotkey KEYS` | Key combination with on-screen countdown, return post-action screenshot |
| `langs` | Show OCR language config, available codes, installed models |
| `langs set CODES...` | Set OCR languages (downloads models), persisted across sessions |
| `langs add CODES...` | Add OCR languages to current selection |
| `langs reset` | Reset OCR languages to default `ru en` |
| `minimize W` / `maximize W` / `close W` | Window management; W = uid or unique title substring |
| `reset` | End session |

## Label verification

Always pass **block id and label together** from the screenshot badges:

```
click 57 "Search"
dblclick 12 "Report.txt"
scroll 15 "Table" right --steps 5
type 57 "Search" "your query"
drag 4 "Card" 9 "Trash"
```

Label matching ignores spaces, punctuation, case, and line breaks. If id and label disagree, the command is rejected with options: the actual text at the entered id, ids where the entered text really is, and the closest similar blocks:

```
No such text at that block number. Options:
- entered id 57: Q Search
- id 58: Search
- similar id 60: Search settings
```

Pick the right id from the options and retry.

If id and label match, the tool executes immediately — no hover, no confirm, no preview.

## Type (block required)

1. Find the input field on the screenshot. Pass **id and label**: `type 57 "Search" "your query"`.
2. The tool clicks block N first, then types.
3. Optional `--enter` presses Enter after the text.
4. A post-action numbered screenshot is returned.

## Rules

- **Never run sniper commands in parallel.** If you get `AnotherSniperBusy`, wait and retry one command at a time.
- **Non-English UI:** run `langs set ru en` (or other codes) before `analyze`. Check `langs` for available codes.
- Address windows by **uid** or unique title — never by list position.
- The screenshot is the single source of truth. Study the full image every time.
- Block numbers only from black square badges.
- After any action the old screenshot is stale — use the new one.
- `reset` when done.
