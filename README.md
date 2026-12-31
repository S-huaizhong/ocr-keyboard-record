# OCR & Keyboard Record

@S.huaizhong & LaoXia(ark-code-latest)  ·  Version 1.3.1 · [CHANGELOG](./CHANGELOG.md)

[中文](./README.zh-CN.md) · **English**

A Windows tray tool for region OCR, independent notes and local input history. Recording is off by default. OCR and notes work with recording off.

| Default shortcut | Action |
|---|---|
| `Ctrl+Shift+F` | Select a region on the monitor under the pointer |
| `Ctrl+Alt+X` | Open read-only input history |
| `Ctrl+Alt+N` | Create a text document |

Left-click the tray icon to select a region. The right-click menu lists Region OCR, Input History, New Text Document, Settings and Quit. Menu shortcuts reflect your preferences.

## Region OCR

Drag a rectangle and press Enter to recognize text or choose **Copy image**. If the region is smaller than 45 × 24 pixels, drag again. The cyan outline stays until the operation ends. The toolbar prefers space outside the region and can wrap onto two rows.

| Region selection | Single line |
|---|---|
| ![Capture actions](./docs/screenshots/v130-capture-en.png) | ![Copy short text](./docs/screenshots/v130-short-en.png) |

- **Single line** — Select Copy text or press Ctrl+C. Choose Find or press Ctrl+F to search.
- **Multiple lines** — Start typing to search. The active match has a thick red outline and other matches have thin yellow outlines. Enter and Shift+Enter move forward and back. Copy all preserves recognized line order.
- **Selection** — Choose Select and drag through the text. The count includes spaces and line breaks. Escape returns to search. Press it again to close, or use × to close immediately.
- **Recovery** — Cancel recognition or select again after an empty result, error or timeout. A failed copy keeps the selection available. Image copy also offers a retry.

![Search and navigate](./docs/screenshots/v130-search-en.png)

| Continuous selection | Clipboard unavailable |
|---|---|
| ![Select](./docs/screenshots/v130-selection-en.png) | ![Failed copy](./docs/screenshots/v130-copy-error-en.png) |

Auto prefers RapidOCR when ready and otherwise uses Windows OCR. Verify identifiers against the original text, especially similar letters, numbers and symbols.

## Settings

| General & shortcuts | Privacy & retention |
|---|---|
| ![Settings](./docs/screenshots/v130-settings-en.png) | ![Privacy](./docs/screenshots/v130-privacy-en.png) |

Language changes immediately. Switching languages or tabs preserves pending edits. Press Apply changes to save the OCR engine and shortcuts. Each field shows validation and Windows registration status separately from the save confirmation. Content scrolls if the window is too short.

**Privacy** — Local history may contain passwords, codes or personal messages. Turning recording off keeps existing history. If saving an off switch fails, the source stays off for this session. Retry before restarting. Shortening retention asks for confirmation before cleanup.

## History and notes

| Read-only history | Note editor |
|---|---|
| ![History](./docs/screenshots/v130-history-en.png) | ![File encoding and character count](./docs/screenshots/v130-editor-en.png) |

Select text to copy and scroll upward to page through older entries. The toolbar offers Refresh, Copy all and Clear. Copy all includes the whole retention period up to two million characters. Clear asks before permanently deleting all entries. Close this window when finished.

Notes retain the native Windows frame, 14-point text and word wrap. Open with Ctrl+O, save with Ctrl+S and save as with Ctrl+Shift+S. The toolbar shows the file encoding and non-whitespace count. Saving encodes the entire document and flushes a temporary file before replacing the destination. If the original encoding cannot represent an edit, you can save a UTF-8 copy. Quitting from the tray checks every unsaved note. Cancelling or failing to save keeps the windows open.

The screenshots show isolated Tk test windows with fictional documents, simulated shortcut states and a simulated clipboard error. OCR fixtures use fixed text coordinates for reproducible layouts.

## Local checks

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
.\.venv\Scripts\python.exe -B -m tests.windows_ui_smoke --models
.\.venv\Scripts\python.exe -B -m tests.windows_tray_smoke
```

The second command needs a Windows desktop, the Chinese OCR language pack and local models. It uses synthetic data. Add `--screenshots` to refresh the example screenshots for this version.

The third command briefly opens native menus on a test window. It checks cancellation and all five actions after the OCR monitor lookup. Actions go to an isolated queue.

---

## Performance

These historical measurements predate 1.3.0. Timing varies by region and engine.

Reference numbers on the author's machine (Intel i7-8700K, 32 GB RAM, RTX 3070, Windows 11, **CPU inference only**):

| Metric | Value |
|---|---|
| Idle RSS (tray resident) | ~60 MB |
| Peak RSS during one OCR pass | ~100 MB |
| 2K screen (2560 × 1440) end-to-end latency | **4– 8 s** from hotkey to overlay |
| 1080p screen (1920 × 1080) end-to-end latency | ~2– 4 s |
| Cold start of RapidOCR (first hotkey after launch) | +0.8 s one-off |
| Log append rate under heavy typing | negligible; each entry is a single JSON line |

No GPU acceleration is used — the whole pipeline runs on the CPU via `onnxruntime`, so a modern quad-core box is enough. If you have a slower CPU the OCR latency grows roughly linearly with pixel count; consider searching a smaller region or scaling down the primary monitor.

---

## Built on

Everything below is Python-only or freely available:

- **OCR**: [RapidOCR](https://github.com/RapidAI/RapidOCR) 1.2.3 (ONNX) as the primary engine, [`winocr`](https://pypi.org/project/winocr/) as fallback.
- **Inference runtime**: [`onnxruntime`](https://onnxruntime.ai/) (CPU EP).
- **Image capture**: [Pillow](https://python-pillow.org/) captures the monitor under the pointer when OCR is triggered — no extra native dependency.
- **Keyboard hook**: [`keyboard`](https://pypi.org/project/keyboard/) (uses the Windows `LowLevelKeyboardProc` in the kernel-mode hook layer).
- **IME commit capture**: [`comtypes`](https://pypi.org/project/comtypes/) + [`uiautomation`](https://pypi.org/project/uiautomation/) subscribing to `TextChanged` events (best-effort, optional).
- **Tray icon** — Win32 window and native menu with a Pillow icon.
- **Overlay UI**: standard-library `tkinter` (a frozen virtual-desktop selection layer plus a transparent result canvas).
- **DPI**: `ctypes.windll.shcore.SetProcessDpiAwareness(2)` for correct multi-monitor coordinates.
- **Storage**: JSON Lines in `memory/keylog/log.jsonl` — no database, no cloud, everything stays on the user's disk.

Single file (`screen_search.py`) drives the whole app; no build step, no service, no auto-updater.

---

## Requirements

- **Python** 3.10 or higher (currently tested on 3.14)
- **Windows** 10 / 11 (relies on Win32 API, `winocr`, DPI awareness)

### One-click install (recommended)

Double-click `setup.bat` at the project root:

- Automatically locates a local Python interpreter (project-specific deploy → `py -3` → `python.exe` on PATH)
- Creates an isolated `.venv/` under the project directory
- Installs all dependencies
- Afterwards `run_screen_search.bat`, `install_autostart.bat`, or any manual launch will automatically pick up `.venv`

### Manual install

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

Core dependencies: `Pillow`, `numpy`, `keyboard`, `winocr`, `pystray`, `rapidocr-onnxruntime` (pinned to 1.2.3, which works on Python 3.11–3.14 at runtime even though its installer declares Python ≤ 3.10; `setup.bat` handles the corner case with `--ignore-requires-python` when needed).
Optional dependencies: `comtypes`, `uiautomation` (Chinese IME capture; the corresponding switch is greyed out when they are missing, without impacting other functionality).

`winocr` requires Windows 10 1809 or higher, with the corresponding OCR language pack installed (Chinese by default). Local validation uses the ONNX models bundled with RapidOCR.

## Running

Silent GUI launch (recommended for daily use):

```
run_screen_search.bat
```

Debug launch with a console (for reading tracebacks):

```
run_screen_search_debug.bat
```

After launch:

- Tray icon: a blank ruled-paper design rendered independently at native sizes from 16 to 64 pixels; left-click starts region selection, while the right-click menu provides Region OCR, Input History, New Text Document, and Settings
- Global hotkeys: defaults are `Ctrl+Shift+F` for region OCR, `Ctrl+Alt+X` for input history, and `Ctrl+Alt+N` for a new text document; all three can be changed in Settings. Registration is checked at startup, missing keys are retried every 30 seconds, and all three are rebound after resume, session reconnect/unlock, Explorer restart, or a settings change
- Built-in text editor: standard Windows title bar, border, native shadow, dragging, resizing, minimize, and close behavior; opens within the pointer monitor's work area at its effective DPI and remembers the last valid geometry. The live character count sits in the File toolbar, while a visually 70%-opaque scrollbar floats inside the text area only when scrolling is needed; includes 14-point text, automatic wrapping, Open, Save, Save As, encoding preservation, and close confirmation

## Logon autostart

The Startup tab offers Off, Standard and Administrator. Windows may ask for approval. Reopen the tab to verify the current state.

## Directory layout

```
ocr-keyboard-record/
├── screen_search.py            main program (single file)
├── setup.bat                   one-click install (creates .venv + installs deps)
├── run_screen_search.bat       silent launch (prefers .venv)
├── run_screen_search_debug.bat launch with console
├── install_autostart.bat       register logon autostart (prefers .venv)
├── uninstall_autostart.bat     remove logon autostart
├── requirements.txt            dependency manifest
├── README.md                   English documentation (this file)
├── README.zh-CN.md             Chinese documentation
├── CHANGELOG.md                version history
├── LICENSE                     license
├── .venv/                      project-local virtual environment (auto-created by setup.bat, .gitignore-d)
└── memory/
    └── keylog/
        ├── config.json         recorder configuration (auto-generated)
        ├── app.json            hotkeys and OCR engine preference
        ├── editor.json         text-editor window geometry (auto-generated)
        ├── lang.json           UI language persistence
        └── log.jsonl           keyboard / clipboard log (generated at first run)
```

The `memory/keylog/` directory is resolved relative to `screen_search.py`, so the project never writes to any external workspace.

---

## Data storage location and format

> This project does **not** use system-level directories (like `%APPDATA%` or `%LOCALAPPDATA%`). All runtime files live in `memory/keylog/` next to `screen_search.py`, making backup and migration straightforward.

### File overview

| Path (relative to project) | Content | Format | When written |
|---|---|---|---|
| `memory/keylog/log.jsonl` | Keyboard input + clipboard log | [JSON Lines](https://jsonlines.org/) (one JSON object per line) | Appended continuously while process runs |
| `memory/keylog/config.json` | Retention days and switches | Plain JSON | When privacy or retention preferences change |
| `memory/keylog/app.json` | Three hotkeys and OCR engine preference | Plain JSON | When Settings are applied |
| `memory/keylog/editor.json` | Last valid text-editor position, size, and DPI | Plain JSON | After the editor is moved or resized |
| `memory/keylog/lang.json` | UI language selection (zh / en) | Plain JSON | When the language is changed in Settings |

### `log.jsonl` entry example

Each line is an independent JSON object; main fields:

```jsonl
{"ts": 1783933814.13, "kind": "key",  "text": "@"}
{"ts": 1783933814.38, "kind": "ime",  "text": "你好"}
{"ts": 1783933815.02, "kind": "clip", "text": "copied content"}
{"ts": 1783933816.44, "kind": "key",  "text": "[*Ctrl+C]"}
```

| Field | Meaning |
|---|---|
| `ts` | UNIX timestamp (seconds, with fractional part) |
| `kind` | Event type: `key` normal key or shortcut label / `ime` IME commit (via UI Automation) / `clip` clipboard copy |
| `text` | Event content; shortcuts / special keys are stored as bracket labels like `[*Ctrl+C]` `[*Enter]` (the `[*` prefix avoids collision with normal `[xxx]` syntax found in source code and terminals) |

### Screen OCR data

OCR results from the screen search flow are kept **in memory only** and released when the next OCR pass starts. **Nothing is written to disk.**

### Retention and cleanup

- **Automatic expiry cleanup**: default 3 days (configurable in Settings to 3 / 7 / 15 days). Cleanup runs at process startup + on the first append of each day (to avoid long-running sessions missing the midnight rollover). Expired entries are removed in-place when `log.jsonl` is rewritten; no backup is kept.
- **Manual clear**: click the "Clear" button in the input-record panel and confirm deletion of `log.jsonl` (**no backup is kept**).
- **Manual file delete**: you can delete `memory/keylog/log.jsonl` directly; it will be recreated on the next launch.
- **Search / migration**: general text tools (`type`, `Get-Content`, `jq`, etc.) can read `log.jsonl` directly.

### Privacy

**Privacy opt-in by default**: since 1.1.x, keyboard logging / clipboard watching / Chinese IME capture are **all disabled on first launch** and must be enabled manually in Settings. Switch states are stored in `memory/keylog/config.json` (`keylog_enabled` / `clipboard_enabled` / `uia_enabled`), and the tray tooltip shows the current recording state in real time.

Since 1.1.4, disabling a switch prevents the corresponding clipboard or focused-control content from being read, not merely written to the log. A per-installation single-instance guard also prevents duplicate hooks and duplicate records.

`log.jsonl` stores the **complete local keyboard + clipboard activity** (only when the corresponding switch is on), which may include passwords, private chats, verification codes, and other sensitive information. Please note:

- **Relies solely on local disk isolation.** This project does not send any data to external servers — no cloud sync, no telemetry.
- **Before sharing the project directory** (uploading to cloud drives, sending archives to others, etc.), **manually delete or verify** that `log.jsonl` does not contain sensitive content.
- **The bundled [`.gitignore`](./.gitignore) already excludes `log.jsonl` and its backups**, so `git push` to GitHub etc. will not upload the log file. But you must still handle it during rename / manual copy.
- For long-term archiving, consider moving `log.jsonl` to a protected personal directory (e.g. a BitLocker-encrypted volume).

---

## Known Issues

The issues below are limitations of the current single-file Python architecture, third-party OCR models, and Windows IME internals. Some may be addressed by future major-version rewrites; others are fundamentally out of scope.

### 1. Screen OCR: text lines containing Chinese or spaces exhibit rightward-cumulative highlight offset

**Symptom**: when searching Chinese words or lines containing spaces after region OCR, the highlight boxes may drift character-by-character rightward; the further right, the larger the deviation.

**Technical cause**:

- The primary engine RapidOCR outputs bounding boxes at the line level, not the character level.
- Its DBNet detector head is not particularly sensitive to Chinese spaces, so real spaces are often dropped — e.g. `给 牢虾 发消息` may be recognized as `给牢虾发消息` (fewer recognized characters than the truth).
- The line-level bbox width still corresponds to the real pixel width including spaces. Any algorithm that "evenly divides the line bbox across recognized text" or "walks per character using physical width" will accumulate rightward offset because character counts do not match.
- Each missing character position offsets subsequent characters by ~3–10 px; over a 20-character line the drift can exceed 60 px.

**Approaches evaluated (none fully resolved)**:

| Approach | Result |
|---|---|
| Line-bbox even split + weighted Chinese/English char partition | Rightward drift persists |
| Row-height-based character-width walk from line start | Drift reduced but still visible |
| Global 1.5× stretch for spaced lines + bbox center anchor | Short words distort, long lines still off |
| Heuristic secondary OCR (2× rescan for suspicious lines only) | Limited hit rate, higher CPU cost |
| Whole-image 2× preprocessing then re-OCR | Space recall improves, but CPU ~4×, memory +~60 MB |

**Possible future directions**:

- Introduce GPU / DirectML acceleration to make whole-image 2× preprocessing the default precision tier
- Adopt the full PP-OCRv4 rec branch that emits character-level bboxes (the current slim ONNX build does not support this)
- Migrate to a heavier OCR engine (full PaddleOCR, TrOCR, etc.) at the cost of initialization time and dependency size

### 2. Input recording: Chinese IME committed text is captured through a best-effort UI Automation path

**Status (since 1.1.1)**: an opt-in UI Automation subscription to `EditControl.TextChanged` has been implemented, and can be enabled via the **Chinese IME** switch in Settings. When it works, the log line will look like `{"kind":"ime","text":"你好"}` — the true committed text rather than the raw pinyin. The limitations below still apply to targets outside UI Automation's reach.

**Symptom (when UIA capture is off or unavailable)**: typing "你好" with Microsoft Pinyin, Sogou, QQ, Rime, etc. may show up in the panel as `你hao1好`, `nihao1你好`, or `n h a o 1 你好`. English input is unaffected; IMEs of other languages have not been tested.

**Technical cause**:

- This project uses [`keyboard`](https://pypi.org/project/keyboard/) for keyboard hooks, which relies on the Windows `LowLevelKeyboardProc` kernel-mode hook — this only captures physical key down/up events.
- Windows Chinese IMEs are built on TSF (Text Services Framework) or IMM32 internals. The entire conversion path from pinyin composition to the final commit happens inside the IME process, bypassing the normal keyboard message channel.
- The IME dispatches the commit via `WM_IME_COMPOSITION` / `WM_CHAR` directly to the focused window, and these messages never reach the low-level keyboard hook.
- Consequently, the hook alone only observes pinyin letters (as normal English keypresses) and candidate digits (as selection shortcuts). The final Chinese text has to be reconstructed separately — either via clipboard-adjacent capture or, since 1.1.1, via UI Automation subscribing to `TextChanged` events on focused edit controls.
- The alternative — injecting the target process and hooking `ImmGetCompositionString` / TSF — involves DLL injection and UWP sandbox compatibility issues, and is out of scope for a single-file Python script.

**Coverage gaps of the current UIA implementation**:

- UWP sandboxed apps (Store apps, Widgets) — UIA events blocked by the sandbox
- Custom-drawn input controls that don't expose the standard `Edit` pattern (e.g. VS Code Webviews, some browser extensions, IDE completion popups)
- Games and fullscreen exclusive apps
- Electron / Chromium WebView content without accessibility trees enabled
- Any target where the switch is left disabled by the user (default state)

### 3. Screen OCR: extreme aspect-ratio images may return zero detections

**Symptom**: when the screenshot height is below ~300 px and width above ~2000 px (e.g. system title bars, notification banners), RapidOCR DBNet may return an empty detection set. Try Windows OCR and select the area again.

**Technical cause**: DBNet's training samples cluster around a limited aspect-ratio range; extreme ratios fall outside its effective envelope. A more general detection model in a future rewrite would mitigate this.

---

## License

MIT License — see [LICENSE](./LICENSE).

## Authors

- **S.huaizhong** — project design and decisions
- **LaoXia (ark-code-latest)** — implementation (OpenClaw agent collaboration)
