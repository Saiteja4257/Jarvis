# Desktop Jarvis

A Windows desktop voice assistant powered by the Gemini Live API (`gemini-4-live`) with real-time screen vision, Windows UI Automation, built-in `Windows.Media.Ocr` text fallback, Set-of-Marks (`[1] [2] ...`) visual tagging, and a transparent Win32 floating mascot overlay.

---

## Key Features

- **Real-Time Voice + Vision:** Streams microphone PCM audio (`16 kHz`) and live screen frames (`0.5 FPS` default) over WebSockets with automatic reconnect and two-key failover/load separation (`GEMINI_API_KEY` + `GEMINI_API_KEY_2`).
- **Floating Mascot Overlay (`overlay.py` + `layered_window.py`):** Per-pixel alpha click-through desktop widget at the top-center of the screen with 4×-supersampled Ultramarine mascot rendering, spring bounce animation, blinking eyes, smooth letter-by-letter reply captions, mic mute, speaker mute (muted by default with on-screen captions), live-screen toggle, and spherical implosion exit animation.
- **Multi-Layer UI Control Pipeline:**
  1. **Windows UI Automation (`click_ui_element`, `list_ui_elements`):** Fast native C++ cached tree scan with browser DOM scoping (`_browser_document_root`), positional `index` selection (`1=first, 2=second, ...`), episode number matching, and hover control discovery.
  2. **Windows Built-in OCR (`Windows.Media.Ocr`):** Persistent WinRT background worker kicks in automatically on UIA misses (no extra installs needed) to find text rendered inside thumbnails, canvas views, or custom controls.
  3. **Set-of-Marks (`click_tag`):** Draws numbered pill badges (`[1]`, `[2]`, ...) over clickable elements—including unlabeled `<svg>` icons—on `see_screen`, failed `click_ui_element`, and un-changed `Escape` screenshots, with automatic tag invalidation after UI changes.
  4. **Last-Resort Screen Coordinates (`click_screen`):** Normalized `0..1000` click with `0..1000` grid overlay and before/after visual change verification.
- **App & Multi-Browser Control:** Opens installed Windows apps automatically via Start Menu / `AppsFolder` lookup, routes URLs/sites cleanly (`Chrome`, `Cốc Cốc`, `Edge`, `Brave`, `Firefox`), and manages individual or inactive browser tabs via `manage_tabs`.
- **Indian English & Telugu Support:** Built-in prompt tuning for Indian apps/sites (Swiggy, Zomato, Amazon, Flipkart, NetMirror, WhatsApp Web, Spotify) and Tenglish/English dictation.

---

## Project Structure

| File | Purpose |
| :--- | :--- |
| `desktop_jarvis.py` | Main Gemini Live client, audio I/O, UI Automation, OCR worker, Set-of-Marks tagging, tools, and safety guards |
| `overlay.py` | Floating top-center mascot overlay UI, controls (mic/speaker/live screen/close), and animated reply captions |
| `layered_window.py` | Win32 `UpdateLayeredWindow` wrapper for transparent, non-activating (`WS_EX_NOACTIVATE`) overlay windows |
| `Jarvis.pyw` | Windowless GUI launcher invoking `Overlay` + `desktop_jarvis` |
| `Launch Jarvis.bat` | Double-click Windows batch launcher (`pythonw.exe Jarvis.pyw`) |
| `requirements.txt` | Python package dependencies |

---

## Setup

### 1. Prerequisites
- **OS:** Windows 10 or Windows 11 (required for Win32 layered overlay, Windows UI Automation, and `Windows.Media.Ocr`).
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
Create a `.env` file in the repository root (already git-ignored):

```env
GEMINI_API_KEY=your_primary_gemini_api_key
GEMINI_API_KEY_2=your_optional_backup_or_planner_key
```

Optional environment variables:
- `GEMINI_LIVE_MODEL` (default: `gemini-4-live`)
- `GEMINI_LIVE_VOICE` (default: `Aoede`)
- `DESKTOP_PLANNER_MODEL` (default: `gemini-3.5-flash`)

---

## Running Jarvis

### Quick Launch (GUI Overlay)
Double-click `Launch Jarvis.bat`, or run:
```powershell
pythonw Jarvis.pyw
```

### Terminal Launch (with Console Logs)
```powershell
python desktop_jarvis.py
```

### CLI Options (`desktop_jarvis.py` & `Jarvis.pyw`)
- `--live-screen` / `--no-live-screen`: Enable or disable continuous screen streaming (default: on).
- `--fps <0.1..2.0>`: Screen capture frame rate (default: `0.5`).
- `--model <name>`: Override the Gemini Live model (default: `gemini-4-live`).
- `--replies`: Start with spoken TTS audio unmuted (default: muted, captions shown below the mascot).

---

## Built-in Tools

`open_app`, `list_open_windows`, `focus_window`, `close_window`, `manage_tabs`, `list_ui_elements`, `click_ui_element`, `click_tag`, `click_screen`, `see_screen`, `type_text`, `press_hotkey`, `scroll_screen`, `execute_goal`, and `quit_jarvis`.

---

## Safety Controls

- **Voice Exit:** Say *"Terminate yourself"* or *"Quit Jarvis"* (`quit_jarvis`).
- **Mouse Failsafe:** Slam the mouse cursor to the top-left corner of the screen (`pyautogui.FAILSAFE = True`).
- **Keyboard Interrupt:** Press `Ctrl+C` in the terminal (or click the close button in the expanded overlay bar).
