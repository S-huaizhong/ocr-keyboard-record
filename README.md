# OCR & Keyboard Record

[中文](./README.zh-CN.md) · **English**　|　Version 1.3.1　|　[Changelog](./CHANGELOG.md) · [MIT](./LICENSE)

Select a region on Windows to copy text from a picture, search subtitles or save a passage in a separate note. OCR runs locally. **Keyboard, clipboard and Chinese IME history are off on first launch.** You can use OCR and notes with all three switches off.

**[Download the 1.3.1 source bundle](https://github.com/S-huaizhong/ocr-keyboard-record/releases/download/v1.3.1/ocr-keyboard-record-v1.3.1.zip)** · [SHA-256 checksum](https://github.com/S-huaizhong/ocr-keyboard-record/releases/download/v1.3.1/ocr-keyboard-record-v1.3.1.zip.sha256) · [Release notes](https://github.com/S-huaizhong/ocr-keyboard-record/releases/tag/v1.3.1)

This version fixes the tray menu failing to open after region OCR. You can also copy a single line directly and review each unsaved note before quitting.

## Install or upgrade

1. Use Windows 10 or 11 with [Python 3.10 or later](https://www.python.org/downloads/windows/). Windows OCR requires Windows 10 version 1809 or later and the OCR component for your language.
2. Extract the ZIP and run `setup.bat` in the extracted folder. Setup downloads dependencies and creates or reuses a local `.venv`.
3. Run `run_screen_search.bat` and look for the ruled-paper icon in the notification area. Press `Ctrl+Shift+F`, drag over one line, press Enter to recognize it, then press `Ctrl+C` to copy.

**Upgrading**　Save all notes and exit the old instance first. Extract the new files into the application folder, keep the existing `memory/` folder and run setup and the launcher again. If the old tray menu is unresponsive, save your work and sign out of Windows or close only the process you have identified as the old app. If you move the app, check the previous installation’s startup settings to prevent shortcut conflicts.

## Quick reference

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

The Startup tab shows the current installation’s sign-in behavior. Windows may ask for approval when changing the administrator startup option.

**Privacy** — Local history may contain passwords, codes or personal messages. Turning recording off keeps existing history. If saving an off switch fails, the source stays off for this session. Retry before restarting. Shortening retention asks for confirmation before cleanup.

## History and notes

| Read-only history | Note editor |
|---|---|
| ![History](./docs/screenshots/v130-history-en.png) | ![File encoding and character count](./docs/screenshots/v130-editor-en.png) |

Select text to copy and scroll upward to page through older entries. The toolbar offers Refresh, Copy all and Clear. Copy all includes the whole retention period up to two million characters. Clear asks before permanently deleting all entries. Close this window when finished.

Notes retain the native Windows frame, 14-point text and word wrap. Open with Ctrl+O, save with Ctrl+S and save as with Ctrl+Shift+S. The toolbar shows the file encoding and non-whitespace count. Saving encodes the entire document and flushes a temporary file before replacing the destination. If the original encoding cannot represent an edit, you can save a UTF-8 copy. Quitting from the tray checks every unsaved note. Cancelling or failing to save keeps the windows open.

The screenshots show isolated Tk test windows with fictional documents, simulated shortcut states and a simulated clipboard error. OCR fixtures use fixed text coordinates for reproducible layouts.

## Local data and privacy

Record only your own input on devices where you have permission. **History is stored in plain text** and can contain passwords, verification codes and private messages. Use the release download when sharing the app. Keep your working folder private.

The app stores preferences and history under `memory/keylog/` beside `screen_search.py`. You choose where to save notes. Screenshots and OCR results are processed in memory. Copying sends the selection to the Windows clipboard.

| File | Contents |
|---|---|
| `app.json` | Three shortcuts and the OCR engine preference |
| `config.json` | Privacy switches and retention period |
| `lang.json`, `editor.json` | Interface language and note window position, size and DPI |
| `log.jsonl` | Local history for enabled sources, with a timestamp, type and content per line |

Retention defaults to 3 days, with 7 and 15 days also available. The app checks for expired entries by local date at startup and on the first write each day. Switching recording off keeps existing entries. To permanently remove them, select **Clear** in Input History and confirm. The app makes no backup.

## Troubleshooting

| Symptom | What to check |
|---|---|
| Right-click stops working after OCR | Exit the old instance and launch 1.3.1. Replacing files leaves a running instance on its previous code. |
| A shortcut does nothing | Check its registration status in Settings. Choose another combination if necessary. Windows registration is retried every 30 seconds. |
| Highlights drift near spaces or Chinese characters | RapidOCR returns line positions. Missing spaces and mixed scripts affect estimated character positions. Select a smaller region and compare with the original. |
| A very wide line returns no text | Select shorter sections or switch to Windows OCR. Recognition times out after 15 seconds. |
| Chinese IME text is incomplete | Some applications expose incomplete text through Windows accessibility interfaces. Check the original or the saved document. |
| No tray icon appears | Check hidden icons first. After closing any running instance, use `run_screen_search_debug.bat` to inspect startup errors. |

## Implementation and checks

The [application](./screen_search.py) uses Python, Tk and a native Win32 tray menu. Pillow captures the display under the pointer when selection begins. OCR processes only the selected region. The app uses [RapidOCR](https://github.com/RapidAI/RapidOCR) on the CPU when ready and falls back to [Windows OCR](https://pypi.org/project/winocr/). The [dependency list](./requirements.txt) pins `rapidocr-onnxruntime` 1.2.3. This version was tested with Python 3.14.5.

<details>
<summary>Verify the download and run the regression tests</summary>

Run this in PowerShell from the download folder. Compare the result with the matching `.sha256` file. The checksum applies only to the named release ZIP.

```powershell
Get-FileHash .\ocr-keyboard-record-v1.3.1.zip -Algorithm SHA256
```

After setup, run the following from the application folder.

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
.\.venv\Scripts\python.exe -B -m tests.windows_ui_smoke --models
.\.venv\Scripts\python.exe -B -m tests.windows_tray_smoke
```

The second command needs a Windows desktop, the Chinese OCR language pack and local models. It uses synthetic data. Add `--screenshots` to refresh the example screenshots for this version.

The third command briefly opens native menus on a test window. It checks cancellation and all five actions after the OCR monitor lookup. Actions go to an isolated queue.

</details>

## License

MIT License — see [LICENSE](./LICENSE).

## Authors

- **S.huaizhong** — project design and decisions
- **LaoXia (ark-code-latest)** — implementation (OpenClaw agent collaboration)
