# Jarvis-Beta (Desktop Jarvis)

A Windows desktop voice & vision AI assistant powered by the Gemini Live API (`gemini-4-live`) with live screen streaming, multi-layer Windows UI Automation, built-in `Windows.Media.Ocr`, Set-of-Marks (`[1] [2] ...`) visual tagging, autonomous background monitors, a transparent floating mascot overlay with a built-in Settings menu, and fast local disk file lookup + WhatsApp file sharing.

---

## Key Features

### 1. Real-Time Voice, Vision & Network Resilience
- **Gemini Live Streaming:** Streams microphone PCM audio (`16 kHz`) and live desktop screen frames (`0.1–2.0 FPS`, default `0.5 FPS` with frame-diff skipping) over WebSockets.
- **Multi-Key Failover & Auto-Reconnect:** Supports `GEMINI_API_KEY` + `GEMINI_API_KEY_2` failover, persistent network status indicators (`Slow network` / `No internet connection. Waiting to reconnect...`), and automatic WebSocket reconnection when connectivity returns.
- **First-Run Setup Dialog (`jarvis_config.py`):** Prompts for Primary & Backup Gemini API keys on first launch and persists them cleanly in `.env` or `%APPDATA%\Jarvis-Beta\.env` (`--setup` reopens anytime).

### 2. Floating Mascot Overlay & Mascot Menu (`overlay.py` + `layered_window.py`)
- **Click-Through Top-Bar Mascot:** Per-pixel alpha layered window (`UpdateLayeredWindow` + `WS_EX_NOACTIVATE`) with 4×-supersampled rendering, edge-aware bar expansion (left/center/right), spring bounce, blinking eyes, smooth letter-by-letter floating captions, mic mute, speaker mute (captions-only by default), live-screen toggle, and spherical implosion exit animation.
- **Mascot Menu UI (`≡` Button):** 4×-AA matte charcoal interface with smooth single-window slide+fade transitions, spring scrolling, and 5 tabs:
  - **How to Use** — quick start guide & control overview
  - **Features** — categorized capability reference
  - **Voice & Keys** — spoken examples & shortcut reference
  - **Settings** — live customization without hand-editing `.env`
  - **About** — active model, voice, FPS, speed, accent, key count, and config paths

### 3. Built-in Mascot Settings Panel & Live Gemini Customization
Saved atomically to `%APPDATA%\Jarvis-Beta\settings.json` (`jarvis_config.py`):
- **Theme Accent (Instant):** Switch between `Ultramarine`, `Emerald`, `Violet`, `Cyan`, `Amber`, and `Crimson` tints for the menu and active `≡` button glow immediately.
- **Live Screen Vision FPS (`0.1–2.0`):** Adjust frame capture rate live (`- 0.1` / `+ 0.1` and `0.25`, `0.5`, `1`, `1.5`, `2` presets) without dropping the current session.
- **Voice Picker (`GEMINI_LIVE_VOICE`):** Choose among `Aoede`, `Puck`, `Charon`, `Kore`, `Fenrir`, `Leda`, `Orus`, and `Zephyr`.
- **Spoken Reply Speed (`0.75x–1.50x`):** Live pitch-preserving WSOLA time-scaling in pure NumPy (`0.8x`, `0.9x`, `1x`, `1.15x`, `1.3x`, `1.5x`; bypassed bit-for-bit at `1.0x`).
- **Startup Defaults:** Configure startup spoken replies, initial mic mute state, and initial live-screen capture state (overridden if explicit CLI flags are passed).
- **Modify Gemini Live (Custom Instructions):** Type custom persona, language, tone, or behavior instructions directly inside the Settings editor (`Save Prompt` / `Save & Reconnect`, `Clear Prompt`, `Reset Defaults`, `Ctrl+S` save, `Esc` close).

### 4. Quick Disk File Finder & Safe Downloads Organizer (`disk_assistant.py`)
- **Pre-Warmed Disk File Index (`find_disk_files`):** Asynchronously indexes user folders (`Downloads`, `Documents`, `Desktop`, `Pictures`, `Videos`, `Music`, `OneDrive` mirrors, and top-level user directories) with directory `st_mtime` auto-invalidation so newly downloaded files appear immediately.
- **Natural File Search & Open:** Handles prompts like *"Open the PDF I downloaded today"* or *"Find my resume file and open it"* across `file_type`, `time_filter` (`today`, `yesterday`, `recent`, `week`, `month`), `folder`, and keywords. Sensitive credential/secret files (`.env`, `.pem`, `.key`, `.pfx`, `.p12`, `.kdbx`, `id_rsa`, `credentials.json`) are excluded automatically.
- **Confirmation-Gated Downloads Cleanup (`organize_downloads`):** Scans loose top-level files in `Downloads` (preserving subfolders and `.crdownload`/`.part`/`.tmp` partial downloads) into `PDFs/`, `Images/`, `Archives/`, `Documents/`, `Videos/`, `Audio/`, and `Installers/`. Strictly requires `action='preview'` before `action='apply'` with `confirm=True`, handles filename collisions (`name (1).ext`), and supports `action='undo'`.

### 5. Fast WhatsApp File Sending & Autonomous Monitors (`manage_monitors`, `send_file_whatsapp`)
- **Fast WhatsApp File Sending, Deletion & Auto-Responder (`manage_monitors`, `send_file_whatsapp`, `delete_chat_message`):**
  - **Zero-Lag WhatsApp File Send (`send_file_whatsapp`):** Finds the local file on disk, focuses WhatsApp (Desktop window or browser tab) + the target contact, attaches via Win32 `CF_HDROP` clipboard paste (`Ctrl+V`) into attachment preview (with native `#32770` `Attach -> Document` fallback), and clicks `Send` in one step.
  - **Direct Message / Media Deletion (`delete_chat_message`):** Locates the exact message/photo/file bubble via UIA row bounds, hovers to click `Open message options` (with bubble context-menu fallback), selects `Delete`, and confirms `Delete for everyone` / `Delete for me` automatically in one call.
- **Auto Disk Lookup on WhatsApp File Requests:** When monitoring WhatsApp (`watch_type='whatsapp_chat'`, `then_type='auto_reply'` or `'auto_send_file'`), incoming messages requesting a file (e.g., `"Send me the agentic trading pdf"`, `"Bhai resume bhej na"`) automatically match and send the requested non-sensitive disk file cleanly, asking for clarification if multiple distinct files match.
- **Conditional Background Monitors (`If X -> Do Y`):** Supports continuous or one-shot rules across `whatsapp_chat` (contextual AI replies + call/system notice filtering), `window_title` (app/video/tab open or close), `ui_element` (e.g., `Skip Ad`), `screen_text` (UIA + OCR), `screen_visual` (AI visual condition checks), and `screen_change`.

### 6. Multi-Layer UI Automation, Shortcuts & Compound Queuing
- **4-Stage UI Targeting:** Native Windows UIA (`click_ui_element`, `list_ui_elements`, positional `index`, row anchoring via `near`) -> built-in `Windows.Media.Ocr` -> numbered Set-of-Marks badges (`click_tag`) -> normalized coordinates (`click_screen`).
- **Keyboard-First & Smooth Typing:** Prioritizes native hotkeys (`press_hotkey` with fallback if no screen change), smooth Unicode typing (`_type_unicode_text`), and single-click verified fullscreen/media controls.
- **Fast App Launcher & Multi-Browser Tabs:** Caches Start Menu / `AppsFolder` entries on disk (`start_apps_cache.json`), launches Chrome/Edge PWAs directly, waits cleanly while heavy apps initialize, routes URLs across `Chrome`, `Cốc Cốc`, `Edge`, `Brave`, and `Firefox`, manages tabs via `manage_tabs`, and supports English, Telugu, and Tenglish commands.

---

## Project Structure

| File | Purpose |
| :--- | :--- |
| `desktop_jarvis.py` | Main Gemini Live client, audio WSOLA playback, UI Automation, OCR worker, SoM tagging, monitors, WhatsApp file sender, and safety guards |
| `disk_assistant.py` | Standalone pre-warmed disk file finder, WhatsApp file-request extractor, and confirmation-gated `Downloads` organizer |
| `jarvis_config.py` | Portable config/log paths (`%APPDATA%\Jarvis-Beta`), `.env` & `settings.json` persistence, startup CLI merging, and API key setup dialog |
| `overlay.py` | Floating top-center mascot overlay UI, interactive wing controls, letter-by-letter captions, and 4×-AA Mascot Menu & Settings panel |
| `layered_window.py` | Win32 `UpdateLayeredWindow` and `SetLayeredWindowAttributes` helpers for transparent, non-activating (`WS_EX_NOACTIVATE`) windows |
| `Jarvis.pyw` | Windowless GUI entry point (`--diag`, `--setup`, and `Overlay` launch) |
| `Launch Jarvis.bat` | Double-click Windows batch launcher (`pythonw.exe Jarvis.pyw`) |
| `Jarvis-Beta.spec` | PyInstaller specification for building standalone `dist\Jarvis-Beta.exe` |
| `requirements.txt` | Python package dependencies |

---

## Setup

### 1. Prerequisites
- **OS:** Windows 10 or Windows 11 (required for Win32 layered windows, Windows UI Automation, `CF_HDROP` shell clipboard transfer, and `Windows.Media.Ocr`).
- **Python:** Python 3.10+ (the batch launcher defaults to `%LOCALAPPDATA%\Python\bin\pythonw.exe`).

### 2. Install Dependencies
```powershell
pip install -r requirements.txt
```

Packages in `requirements.txt`:
- `Pillow>=9.1`
- `PyAutoGUI`
- `sounddevice`
- `uiautomation`
- `websockets>=14`
- `comtypes`
- `pycaw==20260927`
- `psutil>=7`

### 3. Configure API Keys
Launch `Jarvis.pyw` / `Jarvis-Beta.exe` to use the graphical API key setup dialog, or create a `.env` file in the repository root (git-ignored):

```env
GEMINI_API_KEY=your_primary_gemini_api_key
GEMINI_API_KEY_2=your_optional_backup_or_planner_key
```

Optional environment variables (voice, FPS, spoken speed, startup toggles, accent theme, and custom Gemini Live instructions can also be configured inside the Mascot Menu **Settings** tab):
- `GEMINI_LIVE_MODEL` (default: `gemini-4-live`)
- `GEMINI_LIVE_VOICE` (default: `Aoede`)
- `DESKTOP_PLANNER_MODEL` (default: `gemini-3.5-flash`)

---

## Running & Building

### Quick Launch (GUI Overlay)
Double-click `Launch Jarvis.bat` (or `dist\Jarvis-Beta.exe` once built), or run:
```powershell
pythonw Jarvis.pyw
```

### Terminal Launch (with Console Logs)
```powershell
python desktop_jarvis.py
```

### Build Standalone Windows `.exe`
```powershell
python -m PyInstaller --noconfirm --clean Jarvis-Beta.spec
```
Outputs `dist\Jarvis-Beta.exe` cleanly (supports `--diag` runtime diagnostics check as well).

### CLI Options (`desktop_jarvis.py` & `Jarvis.pyw`)
- `--live-screen` / `--no-live-screen`: Override continuous screen streaming at launch.
- `--fps <0.1..2.0>`: Override screen capture frame rate at launch (otherwise uses saved Settings or `0.5`).
- `--model <name>`: Override the Gemini Live model (default: `gemini-4-live`).
- `--replies`: Start with spoken TTS audio unmuted regardless of saved Settings.
- `--setup`: Open the Gemini API key setup dialog before starting.
- `--diag` (`Jarvis.pyw` / `Jarvis-Beta.exe`): Run non-destructive runtime diagnostics (`%APPDATA%\Jarvis-Beta\diag.txt`) and exit.

---

## Built-in Tools

`open_app`, `list_open_windows`, `focus_window`, `close_window`, `manage_tabs`, `list_ui_elements`, `click_ui_element`, `click_tag`, `click_screen`, `see_screen`, `type_text`, `press_hotkey`, `scroll_screen`, `manage_monitors`, `find_disk_files`, `organize_downloads`, `send_file_whatsapp`, `delete_chat_message`, `execute_goal`, and `quit_jarvis`.

---

## Safety Controls

- **Voice Exit & Interrupt:** Say *"Stop"* to abort remaining queued actions immediately, *"Stop monitors"* to stop background rules, or *"Terminate yourself"* / *"Quit Jarvis"* (`quit_jarvis`) to exit cleanly.
- **Mouse Failsafe:** Slam the mouse cursor to the top-left corner of the screen (`pyautogui.FAILSAFE = True`).
- **Downloads & Privacy Protections:** `organize_downloads` never moves files without an explicit preview + confirmation step, and secret/key files (`.env`, `.pem`, `.key`, `.pfx`, `id_rsa`, etc.) are blocked from disk file search, opening, or WhatsApp auto-sharing.
- **Keyboard Interrupt:** Press `Ctrl+C` in the terminal or click `✕` / `Quit Jarvis` in the mascot menu.
