# Jarvis-Beta (Desktop Jarvis)

A Windows desktop voice & vision AI assistant powered by the Gemini Live API (`gemini-4-live`) with live screen streaming, multi-layer Windows UI Automation, built-in `Windows.Media.Ocr`, Set-of-Marks (`[1] [2] ...`) visual tagging, a 60-minute Visual Time-Machine, Live Screen X-Ray (Groq / Gemini web deal & repo lookup), Smart Region / Thumbnail / QR Auto-Cropping, a Per-Application Windows Volume Mixer, Multi-Doc Cross-Compare Q&A (`pypdf`), a Context-Aware Tone Rewriter & Clean Code/LeetCode Paster, an Auto Slide & Document Maker (`.pptx`, `.docx`, `.pdf`, `.xlsx`), Persistent Work Reminders & Timers (`reminders.json`), a persistent Personal Memory Graph (`memory.json`), an opt-in **3D Hologram File View** (`ui/hologram_view.py`), Smart Booking/Venue/Canvas Guards, Offline Fallback Mode *(Under Development)*, Opt-In Webcam Hand Gestures *(Under Development)*, opt-in Groq <-> Gemini hybrid `.env` routing, offline image/PDF shrinking & conversion, autonomous background monitors, a translucent midnight-blue glass mascot overlay with a built-in Settings menu, and fast semantic disk lookup + cross-app file sharing.

---

## Hologram File View Preview

![Jarvis-Beta Hologram File View Preview](assets/hologram_view_preview.png)

> **Opt-In 3D Orbital File Shelf (`ui/hologram_view.py`)**

| Control / Input | What It Does |
| :--- | :--- |
| **Launch (`≡` Menu → Hologram View or `hologram_files`)** | Opens recent or matching disk files on an elliptical 3D layered carousel beneath the mascot bar |
| **Spin (`MouseWheel` / Click-Drag / `←` `→` `↑` `↓`)** | Glides frosted cards smoothly with continuous subpixel perspective scaling and analytical AA rings |
| **Direct Jump (`1–8` keys or side-card click)** | Rotates straight to any numbered card along the shortest arc |
| **Instant Card Actions (`Open` / `Read` / `Send`)** | Launches the file, summarizes it offline without viewer windows, or pastes straight into active chat apps |

---

## Key Features

### 1. Real-Time Voice, Vision & Network Resilience
- **Gemini Live Streaming:** Streams microphone PCM audio (`16 kHz`) and live desktop screen frames (`0.1–2.0 FPS`, default `0.5 FPS` with frame-diff skipping) over WebSockets.
- **Multi-Key Failover & Auto-Reconnect:** Supports `GEMINI_API_KEY` + `GEMINI_API_KEY_2` failover, persistent network status indicators (`Slow network` / `No internet connection. Waiting to reconnect...`), and automatic WebSocket reconnection when connectivity returns.
- **First-Run Setup Dialog (`core/jarvis_config.py`):** Prompts for Primary & Backup Gemini API keys on first launch and persists them cleanly in `.env` or `%APPDATA%\Jarvis-Beta\.env` (`--setup` reopens anytime).

### 2. Floating Mascot Overlay & Mascot Menu (`ui/overlay.py` + `ui/layered_window.py`)
- **Translucent Glass Top-Bar Mascot:** Per-pixel alpha layered window (`UpdateLayeredWindow` + `WS_EX_NOACTIVATE`) with 4×-supersampled anti-aliased geometry, translucent midnight-blue glass bar, edge-aware bar expansion (left/center/right), spring bounce, blinking eyes, smooth letter-by-letter floating captions, mic mute, speaker mute (captions-only by default), live-screen toggle, numbered interactive file chooser overlay, and spherical implosion exit animation.
- **Mascot Menu UI (`≡` Button):** 4×-AA matte charcoal interface with smooth single-window slide+fade transitions, spring scrolling, sidebar quick toggles (**Hologram View** & **Hand Gestures (Dev)**), and 5 tabs:
  - **How to Use** — quick start guide & control overview
  - **Features** — 21 categorized bento cards covering Voice & Vision, Apps & Tabs, Media & Video, Cross-App Share & Reader, Visual Time-Machine, Offline File Studio, Monitors, System Controls, Live Screen X-Ray, Hybrid AI Router, Smart Snip, Per-App Audio Mixer, Multi-Doc Q&A, Smart Writer, Personal Memory Vault, Offline Fallback *(Under Development)*, Webcam Hand Gestures *(Under Development)*, Workflow Guards, Auto Slide & Document Maker, Timers & Work Reminders, and 3D Hologram File View
  - **Voice & Shortcuts** — spoken examples across all capabilities & keyboard shortcut reference
  - **Settings** — live customization without hand-editing `.env`
  - **About** — active model, voice, FPS, speed, accent, key count, and config paths

### 3. Built-in Mascot Settings Panel & Live Gemini Customization
Saved atomically to `%APPDATA%\Jarvis-Beta\settings.json` (`core/jarvis_config.py`):
- **Theme Accent (Instant):** Switch between `Ultramarine`, `Emerald`, `Violet`, `Cyan`, `Amber`, and `Crimson` tints cleanly across the UI.
- **Live Screen Vision FPS (`0.1–2.0`):** Adjust frame capture rate live (`- 0.1` / `+ 0.1` and `0.25`, `0.5`, `1`, `1.5`, `2` presets) without dropping the current session.
- **Voice Picker (`GEMINI_LIVE_VOICE`):** Choose among `Aoede`, `Puck`, `Charon`, `Kore`, `Fenrir`, `Leda`, `Orus`, and `Zephyr`.
- **Spoken Reply Speed (`0.75x–1.50x`):** Live pitch-preserving WSOLA time-scaling in pure NumPy (`0.8x`, `0.9x`, `1x`, `1.15x`, `1.3x`, `1.5x`; bypassed bit-for-bit at `1.0x`).
- **Startup Defaults & Custom Instructions:** Configure startup replies, mic mute, live-screen capture, and edit custom Gemini persona/behavior instructions inside Settings (`Save Prompt` / `Save & Reconnect`, `Clear Prompt`, `Reset Defaults`, `Ctrl+S` save, `Esc` close).

### 4. Semantic Disk Finder, Non-Opening Reader & Safe Downloads Organizer (`features/disk_assistant.py`)
- **Pre-Warmed Disk Index + Semantic Search (`find_disk_files`):** Asynchronously indexes user folders (`Downloads`, `Documents`, `Desktop`, `Pictures`, `Videos`, `Music`, `OneDrive` mirrors, and top-level user directories) with directory `st_mtime` auto-invalidation and Gemini embedding semantic matching (`gemini-embedding-001`) filtered against noise so unrelated files aren't suggested.
- **Interactive File Chooser:** When multiple matches exist, displays crisp numbered pills (`[1]..[N]`) with thumbnails so you can click or say the number, supporting `file_type`, `time_filter` (`today`, `yesterday`, `recent`, `week`, `month`), `folder`, and automatic all-folder fallback if a guessed folder wasn't named. Sensitive secret/key files (`.env`, `.pem`, `.key`, `.pfx`, `.p12`, `.kdbx`, `id_rsa`, `credentials.json`) are excluded automatically.
- **Non-Opening Document & ID Reader (`read_disk_file`):** Reads PDFs, Word docs, spreadsheets, text/code files, and images (`Windows.Media.Ocr` + Gemini multimodal) to answer questions (*"Read my PAN card number without opening it"*, *"Summarize the PDF I downloaded today"*) without launching viewer windows.
- **Confirmation-Gated Downloads Cleanup (`organize_downloads`):** Organizes loose top-level files in `Downloads` (preserving subfolders and `.crdownload`/`.part`/`.tmp` partial downloads) into `PDFs/`, `Images/`, `Archives/`, `Documents/`, `Videos/`, `Audio/`, and `Installers/`. Strictly requires `action='preview'` before `action='apply'` (`confirm=True`), handles filename collisions, and supports `action='undo'`.

### 5. Offline "Do It In Memory" File Shrinker, Converter & Instant Upload (`features/file_transform.py`)
- **100% Local File Transformation (`transform_and_send_file`):** Never uploads private IDs or resumes to online converters and never overwrites source files.
- **Exact Size Budget Compression (`max_kb`):** Uses Pillow in-memory binary search over quality (`92–38`) and aspect-preserving downscaling (plus PNG palette quantization) to shrink images and PDFs cleanly under target limits (e.g., *"Compress my Verisk resume under 1 MB"*, *"under 200 KB"*).
- **Format Conversion & Page Extraction:** Converts cleanly across `PNG ↔ JPG ↔ WEBP ↔ BMP ↔ PDF` (flattening transparent PNG alpha channels cleanly onto white) and extracts specific PDF page ranges (`"1-2"`, `"2"`, `"1,3"`) using built-in Windows WinRT `Windows.Data.Pdf.PdfDocument` (or optional vector-preserving `pypdf` if installed).
- **Live Caption Progress & One-Step Send:** Emits status captions (`Converting...`, `Compressing under X KB...`, `Ready (...) — sending...`), deduplicates repeat transforms (`120s` cache), and optionally delivers the converted result directly into WhatsApp, active upload fields, or open `#32770` File Open dialogs.

### 6. Visual Time-Machine — "Recall What Was On My Screen" (`features/screen_recall.py`)
- **Deduped 60-Minute Rolling Buffer:** Runs passively alongside live streaming (reusing already-captured frames with zero extra screen grabs, or `2.5s` lightweight polling when live vision is paused/off) in an in-memory `deque` capped at `60` minutes (`DEFAULT_RETENTION_SECS = 3600`), `240` frames, and `~18 MB` RAM. Identical/static screens (`mean_diff < 2.2` and `< 32` changed pixels on a `64×36` grid) are deduplicated cleanly.
- **Title, URL & Privacy Guards:** Records foreground window titles (`<0.05ms`) and reads active browser toolbar URLs only on accepted change frames; automatically skips Lock Screen, `InPrivate`/`Incognito`/`Private Browsing` tabs, and password managers (`1Password`, `Bitwarden`, `KeePass`, `LastPass`, `Dashlane`).
- **Lazy Recall & Reopen (`recall_screen_history`):** Parses relative times (*"What was that error / price / GitHub repo I saw 15 minutes ago?"*), runs local Windows OCR lazily only on shortlisted candidates (caching OCR per frame), verifies across top candidates with Gemini vision (plus offline OCR fallback), and optionally reopens the exact webpage URL or focuses the window (`reopen=true`).

### 7. Cross-App File Sharing, WhatsApp & Autonomous Monitors (`core/jarvis_monitors.py`)
- **Instant Clipboard Share (`send_file_whatsapp`, `paste_disk_file`):**
  - Captures the live active screen first (`capture_screen=true`) before switching windows so shared live QR codes/screens aren't overwritten by destination apps, or finds files on disk and attaches via Win32 `CF_HDROP` `Ctrl+V` + Send/Enter across WhatsApp (with self-chat `'You'` / `'my number'` alias resolution and rail/group banner filtering), Telegram, Discord, Slack, Teams, Gmail, Instagram, LinkedIn, ChatGPT, and already-open File Open dialogs without opening dialogs unless requested.
- **Direct Message Deletion (`delete_chat_message`):** Locates target text/media bubbles via UIA row bounds and executes `Delete` (`Delete for everyone` / `Delete for me`) in one call.
- **Auto Disk Lookup on WhatsApp File Requests & Conditional Monitors (`manage_monitors`):** Monitors `whatsapp_chat` (contextual AI replies + automatic non-sensitive disk file sharing on incoming requests), `window_title`, `ui_element` (e.g., `Skip Ad`), `screen_text` (UIA + OCR), `screen_visual` (AI visual condition checks), and `screen_change`.

### 8. OS System Controls, Multi-Layer UI Automation & Compound Queuing (`features/system_controls.py`, `core/jarvis_vision.py`, `core/jarvis_apps.py`, `core/jarvis_media.py`)
- **Direct OS System Controls (`system_control`):** Adjusts screen brightness (`get`/`set`/`up`/`down`), battery level, CPU & RAM usage, Wi-Fi & Bluetooth status/toggle, Windows Dark/Light Mode, Lock PC, and direct screenshot capture to `Pictures`/`Screenshots`/`Desktop`/`Downloads`/`Documents` without opening Settings UI.
- **4-Stage UI Targeting & Multi-Browser Control:** Native Windows UIA (`click_ui_element`, `list_ui_elements`, `index`, `near`) -> `Windows.Media.Ocr` -> Set-of-Marks badges (`click_tag`) -> normalized `click_screen`; smooth Unicode typing (`_type_unicode_text`), keyboard-first shortcuts (`press_hotkey`), SPA/canvas grid helpers, cached Start Menu/PWA launching across Chrome, Cốc Cốc, Edge, Brave, and Firefox (`manage_tabs`), and English/Telugu/Tenglish support.

### 9. Live Screen X-Ray — Deal Comparison & Repo Lookup Without Switching Tabs (`features/screen_xray.py`)
- **Zero-Interruption Live Web Lookup (`xray_screen`):** Reads the active window title, browser toolbar URL, and screen content without moving the mouse, clicking, or pausing videos — checking Flipkart/Amazon prices, bank/store offers, or GitHub repos shown in videos/posts and flashing a clean 2-line verdict directly under the mascot while saving `top_url` / `sources` for instant follow-up opening (`open_app`).
- **Groq Speed + Automatic Gemini Failover:** Uses fast Groq Vision (`qwen/qwen3.8-27b`, `~0.6s`) upfront when visual identification helps fix voice STT typos or read unlabeled items, paired with Groq `browser_search` (`openai/gpt-oss-20b` / `120b`, `GROQ_REASONING_EFFORT=low`), and automatically falls back to Gemini `google_search` grounding (`auto` mode) + local Windows OCR when needed.

### 10. Opt-In Hybrid AI Router & Live `.env` Controls (`features/llm_router.py`, `core/jarvis_config.py`)
- **Non-Invasive Master & Per-Feature Toggles (`gemini` | `groq` | `auto`):** Cleanly routes WhatsApp auto-replies (`WA_REPLY_PROVIDER`), incoming WhatsApp file-request extraction (`WA_EXTRACT_PROVIDER`), visual screen monitors (`VISUAL_MONITOR_PROVIDER`), Visual Time-Machine frame selection (`SCREEN_RECALL_PROVIDER`), disk image reading (`DISK_IMAGE_PROVIDER`), Multi-Doc Q&A (`FOLDER_QA_PROVIDER`), Smart Writer (`SMART_WRITER_PROVIDER`), Auto Slide & Document Maker (`DOC_MAKER_PROVIDER`), and Memory Graph extraction (`MEMORY_GRAPH_PROVIDER`), or sets a single master default (`LLM_HELPER_PROVIDER`), plus `OFFLINE_VOICE` (`1` / `0`) for offline voice listening.
- **Live Hot-Reload & Key Failover:** Any edits saved to `.env` (`GROQ_API_KEY*`, `GROQ_FAST_MODEL`, `GROQ_VISION_MODEL`, `GROQ_SEARCH_MODEL`, `GROQ_REASONING_EFFORT`, `SCREEN_XRAY_PROVIDER`, `DOC_MAKER_GEMINI_MODEL`, `DOC_MAKER_GROQ_MODEL`, `LLM_HELPER_PROVIDER`, or per-feature toggles) apply live on the next tool/helper call without restarting Jarvis, with automatic failover rotation and cooldowns across configured keys.

### 11. Smart Region, Thumbnail & QR Auto-Cropper (`features/smart_snip.py`)
- **Targeted Region & Thumbnail Cropping (`smart_snip`):** Captures only the requested thumbnail/image (`mode='thumbnail'`, `target='...'`), card (`mode='card'`), QR code (`mode='qr'`), popup/modal (`mode='popup'`), chart/code region, or `0..1000` normalized `box=[x1, y1, x2, y2]` cleanly excluding browser chrome and the taskbar.
- **UIA + OCR + Background-Gutter Pairing:** Pairs live Windows UIA bounding boxes and `Windows.Media.Ocr` anchors with dense visual rectangle detection so named thumbnails and cards crop accurately without hardcoding site layouts.
- **Clipboard Copy & Direct Share:** Saves cropped PNGs to `Pictures\Snips` (or `Screenshots`/`Desktop`/`Downloads`/`Documents`), copies both `CF_HDROP` and `CF_DIB` to the clipboard, and can immediately forward the crop to WhatsApp or another app.

### 12. Per-Application Windows Volume Mixer (`features/audio_mixer.py`)
- **Direct Windows Core Audio Control (`app_audio`):** Uses Windows Core Audio COM (`IAudioSessionManager2` / `ISimpleAudioVolume` via bundled `comtypes`) to adjust volume (`set`, `up`, `down`), `mute`, `unmute`, `toggle_mute`, or list active per-app audio sessions (Spotify, Chrome, Discord, VLC, Edge, Teams, Zoom, etc.) without changing master Windows volume or opening Mixer UI.
- **Background Ducking (`duck_others`):** Lowers all other active audio sessions cleanly (default `duck_to=20%`) while keeping your target app clear, plus idle playback-aware media routing (`"stop it"` routes to Pause when media is playing).

### 13. Multi-Doc Cross-Compare Q&A (`features/folder_qa.py`)
- **Side-by-Side Document Comparison (`compare_disk_files`):** Pairs `disk_assistant.py` search with local `pypdf` PDF text extraction, local OCR fallback, and `llm_router.py` (`FOLDER_QA_PROVIDER`) to diff or compare 2+ resumes, PDFs, Word docs, spreadsheets, or notes without opening any viewer windows.
- **Cross-Folder Q&A:** Searches across multiple files in a folder (*"Across my PDFs in Downloads, check where my joining date or PAN is mentioned"*) with fast structured extraction and line-level diff summaries.

### 14. Context-Aware Smart Writer & Clean Code Paster (`features/smart_writer.py`)
- **Full-Draft Reading Across Scrolled Boxes (`smart_write`):** Uses Windows UIA (`ValuePattern` / `TextPattern`) and verified `Ctrl+A` -> `Ctrl+C` rich-editor reading (`GetClipboardSequenceNumber`) to read entire drafts in Gmail, LinkedIn DMs, Slack, Teams, or Monaco/VS Code (even lines scrolled off-screen), while preserving Gmail reply threads (`On ... wrote:`) cleanly.
- **Prose, Tenglish Polish & LeetCode/IDE Paste:** Converts rough voice/Tenglish notes into concise, polite, or formal messages via Groq (`SMART_WRITER_PROVIDER`, ~0.4s) and supports `mode='code'` (`GROQ_CODE_MODEL`, default `llama-3.3-70b-versatile` + optional screen capture for visible LeetCode problems) pasted atomically via `CF_UNICODETEXT` + `Ctrl+V` with markdown fences stripped and zero bracket duplication or indent drift, while keeping `type_text` verbatim dictation untouched.

### 15. Long-Term Personal Memory Graph (`features/memory_graph.py`)
- **Persistent Local Vault (`memory_vault`):** Unlike the 60-minute RAM screen buffer, stores explicit facts, commitments, IDs, dates, preferences, and balances permanently on disk at `%APPDATA%\Jarvis-Beta\memory.json` indexed with 256-dim `gemini-embedding-001` vectors (`save`, `recall`, `update`, `forget`, and `list`).
- **Explicit Save, Update & Forget Controls:** Handles queries like *"Remember my bike insurance renews Oct 14"*, *"Who owes me money?"*, *"Rohit paid me back"* (`status='settled'`), and *"Forget dinner money"*, while automatically refusing to save passwords, OTPs, PINs, CVVs, or API keys.

### 16. Offline Fallback Mode *(Under Development)* (`features/offline_commands.py`)
- **Local `[CHAT]` Command Execution:** Automatically activates whenever internet drops (`_wait_until_network_back()`), letting typed chat commands still open/close apps and local files, pick `[1..N]` matches, toggle Wi-Fi/Bluetooth/Dark Mode, check battery/CPU/RAM/brightness, adjust media/per-app volume, capture screenshots, check time/date, and query local saved memories without internet.
- **Local Offline Voice (`OfflineVoiceBridge`) — *Under Development*:** Uses `sherpa-onnx` Moonshine Tiny ONNX + Silero VAD (cached once in `%APPDATA%\Jarvis-Beta\models\stt\`) with Windows `System.Speech` fallback and voice target validation. Still under active development — offline `[CHAT]` is reliable, while live microphone transcription in noisy environments/accents continues to be refined.

### 17. Opt-In Webcam Hand Gestures *(Under Development)* (`features/hand_gestures.py`)
- **Off by Default (`HAND_GESTURES=0`):** Never touches your webcam until explicitly turned on per session via the Mascot Menu **Hand Gestures (Dev)** toggle or voice/chat (`hand_gestures`). Cleanly releases the webcam on toggle-off, exit, or menu close.
- **Local CPU Inference (Zero AI Quota):** Uses MediaPipe (`hand_landmarker.task` & `face_landmarker.task`, cached once under `%APPDATA%\Jarvis-Beta\models\gestures\`) over OpenCV DirectShow capture:
  - **Open Palm** *(held steady ~0.55s, unlatches on lower/fist)*: **Play / Pause** active media.
  - **Finger on Lips** *(index tip near mouth ~0.25s)*: Toggle Mute / Unmute for Windows system audio (`HAND_GESTURE_MUTE_TARGET=system`) or Jarvis mic (`HAND_GESTURE_MUTE_TARGET=mic`).
- **Status:** *(Under Development)* — detection accuracy varies with lighting, camera angle, and overlapping face/hand gestures.

### 18. Smart Date, Venue & Canvas Safety Guards (`desktop_jarvis.py`, `core/jarvis_tools.py`, `core/jarvis_vision.py`)
- **Pre-Slot Date Gate & Cross-Turn Memory:** Dynamically resolves non-today date requests (`"tomorrow"`, `"Monday"`, `"03 Jan"`), blocks premature clock-time clicks on Today's default slots, auto-selects verified date pills via UIA/OCR strip coordinates (`Home` fallback if scrolled off), preserves the selected date across follow-up clarifications on the same window, and verifies `Home`/`End` navigation hotkeys.
- **Venue Filter & Global-Search Redirect:** Preserves active in-page filters (blocking accidental `'Close search'` clicks), redirects top-navbar sitewide searches into local filter inputs (`_focus_inpage_filter_search`) once inside a listing/showtimes view, enforces explicit `"in <venue>"` constraints via automatic `near=` injection, matches partial/misspelled venues without brand confusion, and refuses blind `click_tag` guesses inside loaded `<canvas>` seat maps.

### 19. Auto Slide & Document Maker (`features/doc_maker.py`)
- **Full 4-Format Generation (`create_document`):** Creates styled, editable **PowerPoint decks (`.pptx`)** with `python-pptx` (title, KPI metric cards, 2-column comparisons, step timelines, tables, native editable charts, callouts, and automatic Presenter Notes spillover), **Word reports (`.docx`)** with `python-docx`, **vector PDFs (`.pdf`)** with `fpdf2` (Windows TrueType Unicode fonts supporting `₹`, `—`, and bullets cleanly), and **Excel workbooks (`.xlsx`)** with `openpyxl` (formulas like `=SUM(...)`, frozen headers, summary rows, and native charts).
- **Any Topic, File, Comparison, Screen, or Clipboard Input:** Reads local reports via `features/disk_assistant.py` & `features/folder_qa.py` (with interactive `[1..N]` choosers when ambiguous), captures open screen/browser articles via OCR/vision, or fetches verified web context (`google_search` / `browser_search`) on current-topic requests.
- **Live `.env` Model Routing, Sticky Progress & Dedup Safety:** Reads `DOC_MAKER_PROVIDER` (`auto` | `gemini` | `groq`), `DOC_MAKER_GEMINI_MODEL`, and `DOC_MAKER_GROQ_MODEL` live per call; keeps the `Drafting...` / `Building...` HUD caption persistent (`persist=True`) until completion; prevents duplicate `_2` copies via single-flight locking & `25s` dedup cache; and aborts cleanly via cooperative `cancel_event` if timed out or stopped. Saves non-overwriting files to `Documents\Jarvis Docs` (or `Downloads`/`Desktop` if asked) and can share straight to WhatsApp/apps.

### 20. Persistent Timers & Work Reminders (`features/reminders.py`)
- **Disk-Backed Countdowns & Alarms (`reminder`):** Saves pending reminders with exact `due_at` clock timestamps atomically in `%APPDATA%\Jarvis-Beta\reminders.json` (`0 MB` extra dependencies) so active reminders survive restarts and laptop sleep (labeling overdue alerts with `missed_by=...`).
- **Natural Time Parsing & Context Snapshots:** Supports relative delays (*"in 10 minutes"*, *"after 30 seconds"*, *"1 hour 15 minutes"*, *"half an hour"*, *"few minutes"*), clock times (*"at 5:30 PM"*, *"tomorrow at 9 AM"*), `list`, `cancel` (ID/query/`cancel_all`), and `snooze`, plus optional active window/URL capture when you reference current work (*"Remind me about this repo in 20 minutes"*).
- **Custom Soft Chime + HUD & Voice Alerts:** Synthesizes a gentle 2-note chime (`numpy` + `wave` + `winsound.PlaySound` `SND_MEMORY | SND_ASYNC`) with zero background AI quota, alerting cleanly both while online (`run_monitors()`) and during offline reconnect waits (`_wait_until_network_back()`).

### 21. Opt-In 3D Hologram File View (`ui/hologram_view.py`)
- **Frosted Orbital File Carousel (`hologram_files`):** Toggle from the **Mascot Menu (`≡`) → Hologram View** or by voice/chat (*"Show my recent files in hologram view"*, *"Show recent PDFs in hologram"*) to display recent or matching disk files as 3D tilted translucent glass cards floating cleanly beneath the mascot bar.
- **Continuous Mipmapped Subpixel Scrolling:** Uses OpenCV SIMD premultiplied `RGBa` mipmap warping paired with `UpdateLayeredWindow` DIB pooling for fluid wheel scrolling, click-and-drag swiping, arrow keys (`←` / `→` / `↑` / `↓`), direct click, and `1–8` number shortcuts with analytical anti-aliased orbit rings.
- **Live Thumbnails & Instant Card Actions:** Renders PDF page previews and image thumbnails asynchronously while giving every front card direct **`Open`**, **`Read`** (non-opening summary), and **`Send`** (share to active apps) buttons, plus `Enter` to open and `Esc` or top-right `(✕)` to close cleanly.

---

## Project Structure

```text
Jarvis-Beta/
├── Jarvis.pyw / desktop_jarvis.py / Launch Jarvis.bat / Jarvis-Beta.spec
├── core/        # Engine runtime parts, UIA/OCR, prompts, monitors, config & tool dispatcher
├── features/    # All standalone capability modules (docs, reminders, writer, recall, vision QA, etc.)
├── ui/          # Floating mascot overlay, 3D Hologram File View & Win32 transparent window helpers
└── assets/      # Mascot artwork, Hologram preview asset & icons
```

| Path | Purpose |
| :--- | :--- |
| `desktop_jarvis.py` | Main Gemini Live runtime, audio WSOLA playback, turn guards, tool queue, background reminder polling, offline reconnect router, and live screen streaming hook |
| `Jarvis.pyw` | Windowless GUI entry point (`--diag`, `--setup`, and `Overlay` launch) |
| `Launch Jarvis.bat` | Double-click Windows batch launcher (`pythonw.exe Jarvis.pyw`) |
| `Jarvis-Beta.spec` | PyInstaller specification for building standalone `dist\Jarvis-Beta.exe` |
| `requirements.txt` | Python package dependencies |
| `core/jarvis_config.py` | Portable config/log paths (`%APPDATA%\Jarvis-Beta`), `.env` & `settings.json` persistence, `resource_path()`, startup CLI merging, and API key setup dialog |
| `core/jarvis_prompts.py` | Gemini/Groq model config, URL rules, system instructions, API key helpers, and all 36 `TOOLS` declarations |
| `core/jarvis_vision.py` | Multi-layer Windows UIA tree walker, persistent `Windows.Media.Ocr` worker, canvas seat-grid annotation, and SoM badges |
| `core/jarvis_apps.py` | Start Menu/PWA cache, window management, browser tab control, chooser/hologram emission, and HUD status callbacks |
| `core/jarvis_media.py` | Media playback verification, WebView2 focus bridge helpers, volume/slider control, and fullscreen state verification |
| `core/jarvis_monitors.py` | `CF_HDROP` cross-app file paste/WhatsApp self-chat sender, chat deletion, File Open dialog helpers, and `_MonitorManager` |
| `core/jarvis_tools.py` | `run_tool()` dispatcher connecting desktop, browser, media, monitors, disk search/reader, docs, reminders, OS controls, X-Ray, hologram view, and screen recall |
| `features/disk_assistant.py` | Async file indexer, Gemini semantic search + lexical/chooser ranking, non-opening file/ID reader, and Downloads organizer |
| `features/file_transform.py` | Offline Pillow + Windows WinRT PDF size-budget compressor, format converter, page extractor, and transform deduplication cache |
| `features/screen_recall.py` | 60-minute deduped Visual Time-Machine ring buffer, URL/privacy tracker, lazy OCR, and multimodal recall/reopen |
| `features/screen_xray.py` | Live Screen X-Ray (`xray_screen`) for price/deal/repo web lookup via Groq (`browser_search` + vision) with automatic Gemini `google_search` fallback |
| `features/folder_qa.py` | Multi-doc `compare_disk_files` Q&A & side-by-side comparison (`pypdf` + local OCR + Groq/Gemini router) without opening viewers |
| `features/doc_maker.py` | Auto Slide & Document Maker (`create_document`) for `.pptx`, `.docx`, `.pdf`, and `.xlsx` with live `.env` routing and sticky progress |
| `features/reminders.py` | Persistent work reminders & countdown timers (`reminders.json`) with natural time parsing, context saving, snooze/cancel & custom 2-note chime |
| `features/smart_writer.py` | Context-aware prose/Tenglish tone rewriter, scrolled-draft reader & atomic LeetCode/IDE code paster (`smart_write`) |
| `features/llm_router.py` | Live `.env`-hot-reloaded router (`gemini` / `groq` / `auto`) for WhatsApp replies, extractors, visual monitors, screen recall, disk images, doc Q&A, and smart writer |
| `features/smart_snip.py` | Targeted thumbnail, card, QR code, modal, and `[x1, y1, x2, y2]` screen cropper with UIA/OCR pairing and dual clipboard export |
| `features/memory_graph.py` | Persistent local Personal Memory Graph (`memory.json`, 256-dim `gemini-embedding-001` index) for saving, recalling, settling, and forgetting facts |
| `features/hand_gestures.py` | *(Under Development)* Opt-in local MediaPipe + OpenCV webcam gesture controller (`Open Palm`=Play/Pause, `Finger on Lips`=Mute/Unmute) |
| `features/offline_commands.py` | *(Under Development)* Local `[CHAT]` command parser + `OfflineVoiceBridge` (`sherpa-onnx` Moonshine Tiny ONNX / `System.Speech` fallback) during disconnects |
| `features/audio_mixer.py` | Per-application Windows Core Audio mixer (`list`, `set`, `up`, `down`, `mute`, `unmute`, `duck_others`) via `comtypes` |
| `features/system_controls.py` | Direct Windows controls (brightness, battery, CPU/RAM, Wi-Fi, Bluetooth, Dark Mode, Lock PC, and PNG screenshot capture) |
| `ui/overlay.py` | Floating top-center mascot overlay UI, interactive pill/chooser cards, captions, and 4×-AA Mascot Menu & Settings panel |
| `ui/hologram_view.py` | Opt-in 3D orbital Hologram File View window (`HologramFileView`) with mipmapped subpixel warping, wheel/drag/key navigation, and live file actions |
| `ui/layered_window.py` | Win32 `UpdateLayeredWindow`, persistent DIB surface pool, and `SetLayeredWindowAttributes` helpers for transparent (`WS_EX_NOACTIVATE`) windows |
| `assets/` | Mascot artwork (`Curled Ultramarine Ribbon Mascot.png`), Hologram View preview (`hologram_view_preview.png`), and application icon (`jarvis_icon.ico`) |

---

## Setup

### 1. Prerequisites
- **OS:** Windows 10 or Windows 11 (required for Win32 layered windows, Windows UI Automation, `CF_HDROP` shell clipboard transfer, `Windows.Media.Ocr`, and `Windows.Data.Pdf.PdfDocument`).
- **Python:** Python 3.10+ (the batch launcher defaults to `%LOCALAPPDATA%\Python\bin\pythonw.exe`).

### 2. Install Dependencies
```powershell
pip install -r requirements.txt
```

Packages in `requirements.txt`:
- `Pillow>=9.1`
- `pypdf>=4.0`
- `PyAutoGUI`
- `sounddevice`
- `uiautomation`
- `websockets>=14`
- `comtypes`
- `pycaw==20260927`
- `psutil>=7`
- `sherpa-onnx>=2.0`
- `mediapipe>=1.5`
- `python-pptx>=1.0`
- `python-docx>=1.1`
- `fpdf2>=2.8`
- `openpyxl>=3.1`

*(Note: `pypdf` accelerates vector PDF text extraction cleanly alongside Pillow + WinRT `PdfDocument`, `python-pptx`/`python-docx`/`fpdf2`/`openpyxl` power native Office/PDF creation, `sherpa-onnx` powers local voice transcription when cached in `%APPDATA%\Jarvis-Beta\models\stt\`, and `mediapipe` powers opt-in webcam hand gestures when cached in `%APPDATA%\Jarvis-Beta\models\gestures\`.)*

### 3. Configure API Keys
Launch `Jarvis.pyw` / `Jarvis-Beta.exe` to use the graphical API key setup dialog, or create a `.env` file in the repository root (git-ignored):

```env
GEMINI_API_KEY=your_primary_gemini_api_key
GEMINI_API_KEY_2=your_optional_backup_or_planner_key
GROQ_API_KEY=your_optional_groq_api_key
```

Optional environment variables (voice, FPS, spoken speed, startup toggles, accent theme, and custom Gemini Live instructions can also be configured inside the Mascot Menu **Settings** tab):
- `GEMINI_LIVE_MODEL` (default: `gemini-4-live`)
- `GEMINI_FAST_MODEL` (default: `gemini-3.5-flash-lite`)
- `GEMINI_DECISION_MODEL` (default: `gemini-decision-2`)
- `GEMINI_EMBEDDING_MODEL` (default: `gemini-embedding-001`)
- `GEMINI_LIVE_VOICE` (default: `Aoede`)
- `DESKTOP_PLANNER_MODEL` (default: `gemini-3.5-flash`)
- `GROQ_SEARCH_MODEL` / `GROQ_VISION_MODEL` / `GROQ_FAST_MODEL` / `GROQ_CODE_MODEL` / `GROQ_REASONING_EFFORT` (defaults: `openai/gpt-oss-20b`, `qwen/qwen3.8-27b`, `llama-3.1-8b-instant`, `llama-3.3-70b-versatile`, `low`)
- `SCREEN_XRAY_PROVIDER` (default: `auto` — `groq` | `gemini` | `auto`)
- `SMART_WRITER_PROVIDER` (default: `auto` — `groq` | `gemini` | `auto`)
- `DOC_MAKER_PROVIDER` / `DOC_MAKER_GEMINI_MODEL` / `DOC_MAKER_GROQ_MODEL` (defaults: `auto`, `gemini-3.5-flash-lite,gemini-3.5-flash`, `openai/gpt-oss-120b,openai/gpt-oss-20b` — hot-reloaded live from `.env`)
- `MEMORY_GRAPH_PROVIDER` (default: `auto` — `groq` | `gemini` | `auto`)
- `OFFLINE_VOICE` (default: `1` — set `0` to keep offline fallback chat-only; feature under development)
- `HAND_GESTURES` (default: `0` — opt-in per session via Menu or voice; feature under development)
- `HAND_GESTURE_MUTE_TARGET` (default: `system` — `system` | `mic` for finger-on-lips mute toggle)
- `LLM_HELPER_PROVIDER` (default: `gemini` — master switch for `WA_REPLY_PROVIDER`, `WA_EXTRACT_PROVIDER`, `VISUAL_MONITOR_PROVIDER`, `SCREEN_RECALL_PROVIDER`, `DISK_IMAGE_PROVIDER`, and `FOLDER_QA_PROVIDER`)
- `JARVIS_RECALL_RETENTION_SECS` / `JARVIS_RECALL_MAX_RAM_MB` / `JARVIS_RECALL_MAX_ENTRIES` / `JARVIS_RECALL_POLL_SECS` (Visual Time-Machine limits; defaults: `3600`s, `18` MB, `240` frames, `2.5`s)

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

`open_app`, `list_open_windows`, `list_installed_apps`, `focus_window`, `close_window`, `manage_tabs`, `list_ui_elements`, `click_ui_element`, `click_tag`, `click_screen`, `see_screen`, `type_text`, `press_hotkey`, `scroll_screen`, `manage_monitors`, `find_disk_files`, `read_disk_file`, `compare_disk_files`, `organize_downloads`, `send_file_whatsapp`, `paste_disk_file`, `delete_chat_message`, `system_control`, `transform_and_send_file`, `recall_screen_history`, `xray_screen`, `smart_snip`, `app_audio`, `smart_write`, `memory_vault`, `hand_gestures`, `hologram_files`, `create_document`, `reminder`, `execute_goal`, and `quit_jarvis`.

---

## Safety Controls

- **Voice Exit & Interrupt:** Say *"Stop"* to abort remaining queued actions immediately, *"Stop monitors"* to stop background rules, or *"Terminate yourself"* / *"Quit Jarvis"* (`quit_jarvis`) to exit cleanly.
- **Mouse Failsafe:** Slam the mouse cursor to the top-left corner of the screen (`pyautogui.FAILSAFE = True`).
- **Downloads & Privacy Protections:** `organize_downloads` never moves files without an explicit preview + confirmation step; `transform_and_send_file` and `create_document` never overwrite existing source/destination files; `screen_recall` excludes Lock Screen, password vaults, and Incognito/InPrivate windows; `smart_write` verifies editable focus before reading/replacing and falls back to clipboard safely without auto-sending/submitting; and secret/key files (`.env`, `.pem`, `.key`, `.pfx`, `id_rsa`, etc.) are blocked from disk search, Q&A, transformation, document creation, or sharing.
- **Keyboard Interrupt:** Press `Ctrl+C` in the terminal or click `✕` / `Quit Jarvis` in the mascot menu.
