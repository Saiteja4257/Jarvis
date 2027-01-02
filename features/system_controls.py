"""Native Windows OS system controls (brightness, battery/CPU/RAM, Wi-Fi, Dark Mode, Lock PC, screenshot save).

All actions operate directly via Windows Win32, COM WMI, WinRT Radio, Registry, and PIL ImageGrab
without opening Windows Settings UI or Snipping Tool.
"""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import datetime as _dt
import os
import re
import subprocess
import time
import uuid
import winreg

from PIL import ImageGrab

_PERSONALIZE_SUBKEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
_CREATE_NO_WINDOW = 0x08000000

_KNOWN_FOLDER_GUIDS = {
    "pictures": "{33E28130-4E1E-4676-835A-98395C3BC3BB}",
    "screenshots": "{b7bede81-df94-4682-a7d8-57a52620b86f}",
    "desktop": "{B4BFCC3A-DB2C-424C-B029-7FE99A87C641}",
    "downloads": "{374DE290-123F-4565-9164-39C4925E467B}",
    "documents": "{FDD39AD0-238F-46AF-ADB4-6C85480369C7}",
}

_ALLOWED_SCREENSHOT_EXTS = frozenset({".png", ".jpg", ".jpeg", ".bmp", ".webp"})


class _SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ("ACLineStatus", ctypes.c_ubyte),
        ("BatteryFlag", ctypes.c_ubyte),
        ("BatteryLifePercent", ctypes.c_ubyte),
        ("SystemStatusFlag", ctypes.c_ubyte),
        ("BatteryLifeTime", ctypes.c_uint),
        ("BatteryFullLifeTime", ctypes.c_uint),
    ]


class _MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ("dwLength", ctypes.c_uint),
        ("dwMemoryLoad", ctypes.c_uint),
        ("ullTotalPhys", ctypes.c_ulonglong),
        ("ullAvailPhys", ctypes.c_ulonglong),
        ("ullTotalPageFile", ctypes.c_ulonglong),
        ("ullAvailPageFile", ctypes.c_ulonglong),
        ("ullTotalVirtual", ctypes.c_ulonglong),
        ("ullAvailVirtual", ctypes.c_ulonglong),
        ("sullAvailExtendedVirtual", ctypes.c_ulonglong),
    ]


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", wintypes.DWORD),
        ("Data2", wintypes.WORD),
        ("Data3", wintypes.WORD),
        ("Data4", ctypes.c_ubyte * 8),
    ]

    @classmethod
    def from_str(cls, guid_str: str) -> "_GUID":
        u = uuid.UUID(guid_str)
        g = cls()
        g.Data1, g.Data2, g.Data3 = u.time_low, u.time_mid, u.time_hi_version
        g.Data4[:] = u.bytes[8:]
        return g


def get_known_folder(folder_hint: str = "pictures") -> str:
    """Resolve user folder path ('Pictures', 'Screenshots', 'Desktop', 'Downloads', 'Documents') via Windows KnownFolders."""
    key = re.sub(r"[^a-z]+", "", str(folder_hint or "pictures").strip().lower())
    alias_map = {
        "": "pictures",
        "pic": "pictures",
        "pics": "pictures",
        "picture": "pictures",
        "pictures": "pictures",
        "screenshot": "screenshots",
        "screenshots": "screenshots",
        "desktop": "desktop",
        "download": "downloads",
        "downloads": "downloads",
        "doc": "documents",
        "docs": "documents",
        "document": "documents",
        "documents": "documents",
    }
    canon = alias_map.get(key, "pictures")
    guid_str = _KNOWN_FOLDER_GUIDS.get(canon)
    if guid_str:
        try:
            ptr = ctypes.c_wchar_p()
            hr = ctypes.windll.shell32.SHGetKnownFolderPath(
                ctypes.byref(_GUID.from_str(guid_str)), 0, 0, ctypes.byref(ptr)
            )
            if hr == 0 and ptr.value:
                resolved = os.path.normpath(ptr.value)
                ctypes.windll.ole32.CoTaskMemFree(ptr)
                return resolved
            if ptr.value:
                ctypes.windll.ole32.CoTaskMemFree(ptr)
        except Exception:
            pass
    home = os.path.expanduser("~")
    if canon == "screenshots":
        return os.path.normpath(os.path.join(home, "Pictures", "Screenshots"))
    return os.path.normpath(os.path.join(home, canon.capitalize()))


def get_battery_status() -> dict:
    """Read battery percentage, AC/charging state, and remaining runtime via Win32 GetSystemPowerStatus."""
    sps = _SYSTEM_POWER_STATUS()
    if not ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(sps)):
        return {"ok": False, "error": "Failed to query Windows power status."}
    has_battery = not bool(sps.BatteryFlag & 128)
    pct = None if sps.BatteryLifePercent == 255 else int(sps.BatteryLifePercent)
    ac_online = sps.ACLineStatus == 1
    charging = bool(sps.BatteryFlag & 8)
    rem_sec = None if sps.BatteryLifeTime == 0xFFFFFFFF else int(sps.BatteryLifeTime)
    rem_text = ""
    if rem_sec is not None and rem_sec > 0:
        mins = rem_sec // 60
        hrs, m_rem = divmod(mins, 60)
        rem_text = f"{hrs}h {m_rem}m" if hrs else f"{m_rem}m"
    if not has_battery:
        summary = "Desktop / AC power (no battery installed)."
    elif ac_online:
        summary = f"Battery at {pct}% ({'charging' if charging else 'plugged in'})." if pct is not None else "Plugged into AC power."
    else:
        tail = f" (~{rem_text} remaining)" if rem_text else ""
        summary = f"Battery at {pct}% on battery power{tail}." if pct is not None else "Running on battery power."
    return {
        "ok": True,
        "has_battery": has_battery,
        "percent": pct,
        "plugged_in": ac_online,
        "charging": charging,
        "remaining_seconds": rem_sec,
        "remaining_text": rem_text,
        "summary": summary,
    }


def _read_system_times() -> tuple[int, int, int]:
    idle = wintypes.FILETIME()
    kernel = wintypes.FILETIME()
    user = wintypes.FILETIME()
    ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kernel), ctypes.byref(user))
    conv = lambda ft: (int(ft.dwHighDateTime) << 32) | int(ft.dwLowDateTime)
    return conv(idle), conv(kernel), conv(user)


def get_cpu_ram_status(sample_seconds: float = 0.10) -> dict:
    """Read live CPU usage percent and physical RAM utilization via Win32 APIs (<120ms, no extra packages)."""
    ms = _MEMORYSTATUSEX(dwLength=ctypes.sizeof(_MEMORYSTATUSEX))
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(ms)):
        return {"ok": False, "error": "Failed to query Windows memory status."}

    i1, k1, u1 = _read_system_times()
    time.sleep(max(0.02, min(0.30, float(sample_seconds))))
    i2, k2, u2 = _read_system_times()
    di = max(0, i2 - i1)
    tot = max(1, (k2 - k1) + (u2 - u1))
    cpu_pct = round(max(0.0, min(100.0, (1.0 - di / tot) * 100.0)), 1)

    gb = float(1024 ** 3)
    total_gb = round(ms.ullTotalPhys / gb, 2)
    avail_gb = round(ms.ullAvailPhys / gb, 2)
    used_gb = round(max(0.0, (ms.ullTotalPhys - ms.ullAvailPhys) / gb), 2)
    ram_pct = int(ms.dwMemoryLoad)

    return {
        "ok": True,
        "cpu_percent": cpu_pct,
        "cpu_cores": int(os.cpu_count() or 1),
        "ram_percent": ram_pct,
        "ram_used_gb": used_gb,
        "ram_available_gb": avail_gb,
        "ram_total_gb": total_gb,
        "summary": f"CPU {cpu_pct}%, RAM {ram_pct}% ({used_gb}/{total_gb} GB used).",
    }


def _wmi_read_brightness() -> int | None:
    """Read primary display brightness (0..100) via in-process COM WMI, returning None if unsupported."""
    import comtypes
    import comtypes.client as cc

    comtypes.CoInitialize()
    try:
        loc = cc.CreateObject("WbemScripting.SWbemLocator")
        svc = loc.ConnectServer(".", r"root\WMI")
        objs = list(svc.ExecQuery("SELECT CurrentBrightness FROM WmiMonitorBrightness"))
        if not objs:
            return None
        return int(objs[0].Properties_("CurrentBrightness").Value)
    except Exception:
        return None
    finally:
        comtypes.CoUninitialize()


def _wmi_write_brightness(level: int) -> bool:
    """Set primary display brightness (0..100) via in-process COM WmiSetBrightness."""
    import comtypes
    import comtypes.client as cc

    lvl = max(0, min(100, int(level)))
    comtypes.CoInitialize()
    try:
        loc = cc.CreateObject("WbemScripting.SWbemLocator")
        svc = loc.ConnectServer(".", r"root\WMI")
        objs = list(svc.ExecQuery("SELECT * FROM WmiMonitorBrightnessMethods"))
        if not objs:
            return False
        cls_def = svc.Get("WmiMonitorBrightnessMethods")
        meth = cls_def.Methods_("WmiSetBrightness")
        in_params = meth.InParameters.SpawnInstance_()
        in_params.Properties_.Item("Timeout").Value = 1
        in_params.Properties_.Item("Brightness").Value = lvl
        objs[0].ExecMethod_("WmiSetBrightness", in_params)
        return True
    except Exception:
        return False
    finally:
        comtypes.CoUninitialize()


def control_brightness(mode: str = "", value: int | None = None) -> dict:
    """Get, set (0..100), or adjust display brightness cleanly without opening Settings."""
    m = str(mode or "").strip().lower()
    cur = _wmi_read_brightness()
    if m in ("get", "status") or (not m and value is None):
        if cur is None:
            return {"ok": False, "error": "Display brightness control (WMI) is not supported on this monitor."}
        return {"ok": True, "action": "brightness", "brightness": cur, "summary": f"Brightness is {cur}%."}

    target: int | None = None
    if m in ("max", "full"):
        target = 100
    elif m in ("min", "minimum"):
        target = 0
    elif m in ("up", "increase", "higher", "brighter", "+"):
        if cur is None:
            return {"ok": False, "error": "Display brightness control (WMI) is not supported on this monitor."}
        step = abs(int(value)) if value is not None else 15
        target = min(100, cur + step)
    elif m in ("down", "decrease", "lower", "dim", "dimmer", "-"):
        if cur is None:
            return {"ok": False, "error": "Display brightness control (WMI) is not supported on this monitor."}
        step = abs(int(value)) if value is not None else 15
        target = max(0, cur - step)
    elif value is not None:
        target = max(0, min(100, int(value)))

    if target is None:
        return {"ok": False, "error": "Provide a brightness level (0-100) or mode ('up'/'down'/'max'/'min'/'get')."}

    if not _wmi_write_brightness(target):
        return {"ok": False, "error": "Failed to adjust display brightness via WMI (external desktop monitors often require physical controls)."}
    after = _wmi_read_brightness()
    final_lvl = target if after is None else after
    return {
        "ok": True,
        "action": "brightness",
        "previous_brightness": cur,
        "brightness": final_lvl,
        "summary": f"Set brightness to {final_lvl}%.",
    }


def _read_theme_reg(subkey: str = _PERSONALIZE_SUBKEY) -> tuple[int, int] | None:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_READ) as k:
            apps_v, _ = winreg.QueryValueEx(k, "AppsUseLightTheme")
            sys_v, _ = winreg.QueryValueEx(k, "SystemUsesLightTheme")
            return int(apps_v), int(sys_v)
    except OSError:
        return None


def _write_theme_reg(light_val: int, subkey: str = _PERSONALIZE_SUBKEY) -> None:
    val = 1 if light_val else 0
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, subkey, 0, winreg.KEY_SET_VALUE) as k:
        winreg.SetValueEx(k, "AppsUseLightTheme", 0, winreg.REG_DWORD, val)
        winreg.SetValueEx(k, "SystemUsesLightTheme", 0, winreg.REG_DWORD, val)


def _broadcast_theme_change() -> None:
    u32 = ctypes.windll.user32
    HWND_BROADCAST = 0xFFFF
    WM_SETTINGCHANGE = 0x001A
    SMTO_ABORTIFHUNG = 0x0002
    for param in ("ImmersiveColorSet", "WindowsThemeElement"):
        try:
            u32.SendMessageTimeoutW(
                HWND_BROADCAST, WM_SETTINGCHANGE, 0, ctypes.c_wchar_p(param), SMTO_ABORTIFHUNG, 400, None
            )
        except Exception:
            pass


def control_dark_mode(mode: str = "toggle", subkey: str = _PERSONALIZE_SUBKEY) -> dict:
    """Get or switch Windows Dark/Light Mode directly via Personalize registry + WM_SETTINGCHANGE."""
    m = str(mode or "toggle").strip().lower()
    cur_pair = _read_theme_reg(subkey)
    cur_dark = (cur_pair[0] == 0) if cur_pair is not None else None
    if m in ("get", "status"):
        if cur_dark is None:
            return {"ok": False, "error": "Could not read Windows theme setting."}
        lbl = "dark" if cur_dark else "light"
        return {"ok": True, "action": "dark_mode", "dark_mode": cur_dark, "theme": lbl, "summary": f"Windows theme is {lbl} mode."}

    if m in ("on", "enable", "enabled", "dark", "true", "1"):
        want_dark = True
    elif m in ("off", "disable", "disabled", "light", "false", "0"):
        want_dark = False
    elif m in ("toggle", "switch", ""):
        want_dark = not bool(cur_dark) if cur_dark is not None else True
    else:
        return {"ok": False, "error": f"Unsupported dark_mode option '{mode}'. Use 'on', 'off', 'toggle', or 'get'."}

    try:
        _write_theme_reg(0 if want_dark else 1, subkey=subkey)
    except OSError as exc:
        return {"ok": False, "error": f"Failed updating Windows theme registry: {exc}"}
    _broadcast_theme_change()
    lbl = "dark" if want_dark else "light"
    return {
        "ok": True,
        "action": "dark_mode",
        "dark_mode": want_dark,
        "theme": lbl,
        "previous_dark_mode": cur_dark,
        "summary": f"Switched Windows to {lbl} mode.",
    }


def _read_netsh_wifi() -> dict:
    """Read fast Wi-Fi connection status via netsh wlan show interfaces (~60ms)."""
    try:
        r = subprocess.run(
            ["netsh", "wlan", "show", "interfaces"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=_CREATE_NO_WINDOW,
        )
        txt = (r.stdout or "") + "\n" + (r.stderr or "")
    except Exception as exc:
        return {"ok": False, "error": str(exc)}

    def _field(label: str) -> str:
        m = re.search(rf"^\s*{re.escape(label)}\s*:\s*(.+)$", txt, re.IGNORECASE | re.MULTILINE)
        return m.group(1).strip() if m else ""

    state = _field("State").lower()
    ssid = _field("SSID")
    sig = _field("Signal")
    name = _field("Name") or "Wi-Fi"
    if "no wireless interface" in txt.lower() or "auto configuration service" in txt.lower() and not state:
        return {"ok": False, "error": "No wireless Wi-Fi adapter detected."}
    return {
        "ok": True,
        "adapter": name,
        "state": state or "unknown",
        "ssid": ssid,
        "signal": sig,
        "wifi_on": state not in ("disconnected", "off", "hardware off", "software off", "") or bool(ssid) or state == "disconnected",
    }


_RADIO_SPECS: dict[str, tuple[str, str, str]] = {
    # action_key: (WinRT RadioKind enum name, human label, boolean status field)
    "wifi": ("WiFi", "Wi-Fi", "wifi_on"),
    "bluetooth": ("Bluetooth", "Bluetooth", "bluetooth_on"),
}


def _winrt_radio(radio_key: str, target_state: str | None = None) -> dict:
    """Read or toggle a Windows 11 radio via WinRT Radio API without admin elevation."""
    spec = _RADIO_SPECS.get(str(radio_key or "").strip().lower())
    if not spec:
        return {"ok": False, "error": f"Unsupported radio '{radio_key}'."}
    kind_enum, label, _flag_key = spec
    action_ps = ""
    if target_state in ("on", "off"):
        enum_val = "On" if target_state == "on" else "Off"
        action_ps = (
            f"$acc = $awaitFn.MakeGenericMethod([Windows.Devices.Radios.RadioAccessStatus]).Invoke($null, @([Windows.Devices.Radios.Radio]::RequestAccessAsync()));"
            f"$acc.Wait();"
            f"$setOp = $radio.SetStateAsync([Windows.Devices.Radios.RadioState]::{enum_val});"
            f"$setT = $awaitFn.MakeGenericMethod([Windows.Devices.Radios.RadioAccessStatus]).Invoke($null, @($setOp));"
            f"$setT.Wait();"
            f"Write-Output ('ACCESS=' + $setT.Result);"
        )
    ps_script = (
        "Add-Type -AssemblyName System.Runtime.WindowsRuntime;"
        "$null = [Windows.Devices.Radios.Radio,Windows.System.Devices,ContentType=WindowsRuntime];"
        "$null = [Windows.Devices.Radios.RadioState,Windows.System.Devices,ContentType=WindowsRuntime];"
        "$null = [Windows.Devices.Radios.RadioKind,Windows.System.Devices,ContentType=WindowsRuntime];"
        "$null = [Windows.Devices.Radios.RadioAccessStatus,Windows.System.Devices,ContentType=WindowsRuntime];"
        "$awaitFn = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.IsGenericMethod })[0];"
        "$op = [Windows.Devices.Radios.Radio]::GetRadiosAsync();"
        "$task = $awaitFn.MakeGenericMethod([System.Collections.Generic.IReadOnlyList[Windows.Devices.Radios.Radio]]).Invoke($null, @($op));"
        "$task.Wait();"
        f"$radio = $task.Result | Where-Object {{ $_.Kind -eq [Windows.Devices.Radios.RadioKind]::{kind_enum} }} | Select-Object -First 1;"
        "if (-not $radio) { Write-Output 'NO_RADIO'; exit 0 };"
        "Write-Output ('BEFORE=' + $radio.State);"
        + action_ps
        + "if ($radio) { Write-Output ('AFTER=' + $radio.State) }"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", ps_script],
            capture_output=True,
            text=True,
            timeout=8,
            creationflags=_CREATE_NO_WINDOW,
        )
    except Exception as exc:
        return {"ok": False, "error": f"Failed accessing {label} radio: {exc}"}

    out = (r.stdout or "").strip()
    if "NO_RADIO" in out:
        return {"ok": False, "error": f"No {label} radio device found on this PC."}
    before_m = re.search(r"BEFORE=(\w+)", out)
    after_m = re.search(r"AFTER=(\w+)", out)
    acc_m = re.search(r"ACCESS=(\w+)", out)
    before_s = before_m.group(1) if before_m else ""
    after_s = after_m.group(1) if after_m else before_s
    acc_s = acc_m.group(1) if acc_m else ""
    if acc_s and acc_s != "Allowed":
        return {"ok": False, "error": f"Windows denied {label} radio change ({acc_s}).", "state": after_s.lower()}
    if not before_s and not after_s:
        err_s = (r.stderr or "").strip()
        return {"ok": False, "error": err_s or f"Could not query {label} radio."}
    return {"ok": True, "before": before_s.lower(), "state": after_s.lower(), "access": acc_s or "Allowed"}


def _winrt_wifi_radio(target_state: str | None = None) -> dict:
    """Read or toggle Windows 11 Wi-Fi radio cleanly via WinRT Radio API."""
    return _winrt_radio("wifi", target_state=target_state)


def _control_radio(radio_key: str, mode: str = "get") -> dict:
    """Get radio status or turn a supported Windows radio (Wi-Fi / Bluetooth) On / Off / Toggle."""
    spec = _RADIO_SPECS.get(str(radio_key or "").strip().lower())
    if not spec:
        return {"ok": False, "error": f"Unsupported radio '{radio_key}'."}
    _kind_enum, label, flag_key = spec
    m = str(mode or "get").strip().lower()
    if m in ("get", "status", ""):
        nw = _read_netsh_wifi() if radio_key == "wifi" else {}
        if nw.get("ok") and nw.get("state") == "connected":
            return {
                "ok": True,
                "action": "wifi",
                "wifi_on": True,
                "connected": True,
                "ssid": nw.get("ssid", ""),
                "signal": nw.get("signal", ""),
                "summary": f"Wi-Fi is on and connected to '{nw.get('ssid')}' ({nw.get('signal')}).",
            }
        radio = _winrt_radio(radio_key, None)
        if radio.get("ok"):
            is_on = radio.get("state") == "on"
            state_desc = ("on (disconnected)" if is_on else "off") if radio_key == "wifi" else ("on" if is_on else "off")
            res = {
                "ok": True,
                "action": radio_key,
                flag_key: is_on,
                "state": radio.get("state", "on" if is_on else "off"),
                "summary": f"{label} radio is {state_desc}.",
            }
            if radio_key == "wifi":
                res["connected"] = False
            return res
        return nw if nw.get("error") else radio

    if m in ("on", "enable", "enabled"):
        want = "on"
    elif m in ("off", "disable", "disabled"):
        want = "off"
    elif m in ("toggle", "switch"):
        cur_r = _winrt_radio(radio_key, None)
        if not cur_r.get("ok"):
            return cur_r
        want = "off" if cur_r.get("state") == "on" else "on"
    else:
        return {"ok": False, "error": f"Unsupported {label} mode '{mode}'. Use 'on', 'off', 'toggle', or 'get'."}

    res = _winrt_radio(radio_key, want)
    if not res.get("ok"):
        return res
    is_on = res.get("state") == "on"
    return {
        "ok": True,
        "action": radio_key,
        flag_key: is_on,
        "previous_state": res.get("before", ""),
        "state": res.get("state", want),
        "summary": f"Turned {label} {'on' if is_on else 'off'}.",
    }


def control_wifi(mode: str = "get") -> dict:
    """Get Wi-Fi status or turn Wi-Fi radio On / Off / Toggle without opening Windows Settings."""
    return _control_radio("wifi", mode=mode)


def control_bluetooth(mode: str = "get") -> dict:
    """Get Bluetooth status or turn Bluetooth radio On / Off / Toggle without opening Windows Settings."""
    return _control_radio("bluetooth", mode=mode)


def lock_pc() -> dict:
    """Lock the Windows workstation immediately via Win32 LockWorkStation."""
    ok = bool(ctypes.windll.user32.LockWorkStation())
    if not ok:
        return {"ok": False, "action": "lock_pc", "error": "LockWorkStation failed."}
    return {"ok": True, "action": "lock_pc", "locked": True, "summary": "Locked the PC."}


def save_screenshot(folder: str = "pictures", filename: str = "") -> dict:
    """Capture the current screen cleanly and save a collision-safe image directly to Pictures/Desktop/Downloads."""
    dest_dir = get_known_folder(folder or "pictures")
    os.makedirs(dest_dir, exist_ok=True)

    raw_fn = os.path.basename(str(filename or "").strip())
    if raw_fn:
        stem, ext = os.path.splitext(raw_fn)
        stem = re.sub(r'[<>:"/\\|?*\x00-\x1f]+', "_", stem).strip(" .") or "Screenshot"
        ext_low = ext.lower()
        if ext_low not in _ALLOWED_SCREENSHOT_EXTS:
            ext_low = ".png"
    else:
        stem = _dt.datetime.now().strftime("Screenshot_%Y-%m-%d_%H-%M-%S")
        ext_low = ".png"

    cand = os.path.join(dest_dir, f"{stem}{ext_low}")
    idx = 2
    while os.path.exists(cand):
        cand = os.path.join(dest_dir, f"{stem}_{idx}{ext_low}")
        idx += 1

    img = ImageGrab.grab()
    w, h = img.size
    if ext_low in (".jpg", ".jpeg"):
        img = img.convert("RGB")
    img.save(cand)
    sz = int(os.path.getsize(cand))

    try:
        from features import disk_assistant
        disk_assistant.invalidate_index(dest_dir)
    except Exception:
        pass

    return {
        "ok": True,
        "action": "screenshot",
        "filename": os.path.basename(cand),
        "folder": dest_dir,
        "path": cand,
        "resolution": [w, h],
        "size_bytes": sz,
        "summary": f"Saved screenshot '{os.path.basename(cand)}' to {dest_dir}.",
    }


def get_system_status() -> dict:
    """Return unified snapshot of battery, CPU, RAM, brightness, Wi-Fi, Bluetooth, and Dark Mode without opening Settings."""
    bat = get_battery_status()
    cpu_ram = get_cpu_ram_status(sample_seconds=0.08)
    bright = control_brightness("get")
    wifi = control_wifi("get")
    bt = control_bluetooth("get")
    theme = control_dark_mode("get")

    parts = []
    if bat.get("ok"):
        parts.append(bat["summary"])
    if cpu_ram.get("ok"):
        parts.append(cpu_ram["summary"])
    if bright.get("ok"):
        parts.append(bright["summary"])
    if wifi.get("ok"):
        parts.append(wifi["summary"])
    if bt.get("ok"):
        parts.append(bt["summary"])
    if theme.get("ok"):
        parts.append(theme["summary"])

    return {
        "ok": True,
        "action": "get_status",
        "battery": bat,
        "cpu_ram": cpu_ram,
        "brightness": bright.get("brightness") if bright.get("ok") else None,
        "wifi": wifi,
        "bluetooth": bt,
        "dark_mode": theme.get("dark_mode") if theme.get("ok") else None,
        "summary": " ".join(parts),
    }


def _normalize_action_key(raw: str) -> str:
    return re.sub(r"[^a-z0-9_]+", "_", str(raw or "").strip().lower()).strip("_")


_ACTION_ALIASES: dict[str, str] = {
    "get_status": "get_status",
    "status": "get_status",
    "system_status": "get_status",
    "health": "get_status",
    "battery": "battery",
    "battery_status": "battery",
    "power": "battery",
    "cpu_ram": "cpu_ram",
    "cpu": "cpu_ram",
    "ram": "cpu_ram",
    "memory": "cpu_ram",
    "performance": "cpu_ram",
    "cpu_ram_status": "cpu_ram",
    "brightness": "brightness",
    "screen_brightness": "brightness",
    "display_brightness": "brightness",
    "wifi": "wifi",
    "wi_fi": "wifi",
    "wlan": "wifi",
    "bluetooth": "bluetooth",
    "bt": "bluetooth",
    "blue_tooth": "bluetooth",
    "dark_mode": "dark_mode",
    "theme": "dark_mode",
    "light_mode": "dark_mode",
    "dark": "dark_mode",
    "light": "dark_mode",
    "lock_pc": "lock_pc",
    "lock": "lock_pc",
    "lock_screen": "lock_pc",
    "lock_workstation": "lock_pc",
    "screenshot": "screenshot",
    "save_screenshot": "screenshot",
    "capture_screenshot": "screenshot",
    "take_screenshot": "screenshot",
}


def canonical_system_action(raw: str) -> str:
    """Resolve a raw or aliased system_control action name into its canonical action string."""
    return _ACTION_ALIASES.get(_normalize_action_key(raw), "")


def run_system_control(args: dict) -> dict:
    """Dispatch OS system control actions safely without launching Windows Settings UI."""
    raw_act = _normalize_action_key(args.get("action") or "")
    mode = str(args.get("mode") or "").strip().lower()
    raw_val = args.get("value")
    val_int: int | None = None
    if raw_val is not None and str(raw_val).strip() != "":
        try:
            val_int = int(float(raw_val))
        except (TypeError, ValueError):
            return {"ok": False, "error": f"Invalid numeric value '{raw_val}'."}

    act = canonical_system_action(raw_act)
    if not act:
        return {
            "ok": False,
            "error": (
                f"Unknown system_control action '{args.get('action')}'. "
                "Use one of: 'brightness', 'battery', 'cpu_ram', 'get_status', 'wifi', 'bluetooth', 'dark_mode', 'lock_pc', 'screenshot'."
            ),
        }

    if act == "brightness":
        return control_brightness(mode=mode, value=val_int)
    if act == "battery":
        return get_battery_status()
    if act == "cpu_ram":
        return get_cpu_ram_status()
    if act == "get_status":
        return get_system_status()
    if act in _RADIO_SPECS:
        return _control_radio(act, mode=mode or "get")
    if act == "dark_mode":
        inferred_m = mode or ("on" if raw_act == "dark" else ("off" if raw_act in ("light", "light_mode") else "toggle"))
        return control_dark_mode(mode=inferred_m)
    if act == "lock_pc":
        return lock_pc()
    if act == "screenshot":
        return save_screenshot(
            folder=str(args.get("folder") or "pictures"),
            filename=str(args.get("filename") or ""),
        )
    return {"ok": False, "error": f"Unhandled action '{act}'."}
