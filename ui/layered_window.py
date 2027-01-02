"""Present a Tk window with per-pixel alpha on Windows."""
import ctypes as ct
from ctypes import wintypes as wt


class BitmapHeader(ct.Structure):
    _fields_ = [
        ("size", wt.DWORD), ("width", wt.LONG), ("height", wt.LONG),
        ("planes", wt.WORD), ("bits", wt.WORD), ("compression", wt.DWORD),
        ("image_size", wt.DWORD), ("xppm", wt.LONG), ("yppm", wt.LONG),
        ("used", wt.DWORD), ("important", wt.DWORD),
    ]


class Blend(ct.Structure):
    _fields_ = [(key, ct.c_ubyte) for key in ("op", "flags", "opacity", "alpha")]


user = ct.WinDLL("user32", use_last_error=True)
gdi = ct.WinDLL("gdi32", use_last_error=True)
user.IsWindow.argtypes = [wt.HWND]
user.IsWindow.restype = wt.BOOL
user.GetParent.argtypes = [wt.HWND]
user.GetParent.restype = wt.HWND
user.GetWindowLongW.argtypes = [wt.HWND, ct.c_int]
user.SetWindowLongW.argtypes = [wt.HWND, ct.c_int, wt.LONG]
user.UpdateLayeredWindow.argtypes = [
    wt.HWND, wt.HDC, ct.POINTER(wt.POINT), ct.POINTER(wt.SIZE),
    wt.HDC, ct.POINTER(wt.POINT), wt.DWORD, ct.POINTER(Blend), wt.DWORD,
]
gdi.CreateCompatibleDC.argtypes = [wt.HDC]
gdi.CreateCompatibleDC.restype = wt.HDC
gdi.CreateDIBSection.argtypes = [
    wt.HDC, ct.POINTER(BitmapHeader), wt.UINT, ct.POINTER(ct.c_void_p), wt.HANDLE, wt.DWORD,
]
gdi.CreateDIBSection.restype = wt.HBITMAP
gdi.SelectObject.argtypes = [wt.HDC, wt.HANDLE]
gdi.SelectObject.restype = wt.HANDLE
gdi.DeleteObject.argtypes = [wt.HANDLE]
gdi.DeleteDC.argtypes = [wt.HDC]


def is_valid(hwnd) -> bool:
    """Return True when hwnd refers to an existing native window."""
    return bool(hwnd and user.IsWindow(hwnd))


def enable(root, click_through: bool = False):
    root.update_idletasks()
    hwnd = user.GetParent(root.winfo_id())
    # WS_EX_LAYERED | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW keeps focus untouched & hidden from Alt-Tab; WS_EX_TRANSPARENT passes clicks through.
    styles = user.GetWindowLongW(hwnd, -20) | 0x00080000 | 0x08000000 | 0x00000080
    if click_through:
        styles |= 0x00000020
    user.SetWindowLongW(hwnd, -20, styles)
    return hwnd


def present(hwnd, frame, left, top, opacity: int = 255):
    width, height = frame.size
    alpha_const = max(0, min(255, int(opacity)))
    # Top-down 32-bit DIB. Windows requires premultiplied BGRA.
    data = frame.convert("RGBa").tobytes("raw", "BGRa")
    header = BitmapHeader(ct.sizeof(BitmapHeader), width, -height, 1, 32)
    bits = ct.c_void_p()
    dc = gdi.CreateCompatibleDC(None)
    if not dc:
        raise ct.WinError(ct.get_last_error())
    bitmap = old = None
    try:
        bitmap = gdi.CreateDIBSection(dc, header, 0, ct.byref(bits), None, 0)
        if not bitmap:
            raise ct.WinError(ct.get_last_error())
        old = gdi.SelectObject(dc, bitmap)
        if not old:
            raise ct.WinError(ct.get_last_error())
        ct.memmove(bits, data, len(data))
        if not user.UpdateLayeredWindow(hwnd, None, wt.POINT(round(left), round(top)), wt.SIZE(width, height),
                                        dc, wt.POINT(), 0, Blend(0, 0, alpha_const, 1), 2):
            raise ct.WinError(ct.get_last_error())
    finally:
        if old:
            gdi.SelectObject(dc, old)
        if bitmap:
            gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def update_transform(hwnd, left: int, top: int, opacity: int = 255):
    """Hardware-composite layered window position and global alpha (~0.1ms) without re-uploading pixels."""
    alpha_const = max(0, min(255, int(opacity)))
    if not user.UpdateLayeredWindow(hwnd, None, wt.POINT(round(left), round(top)), None,
                                    None, None, 0, Blend(0, 0, alpha_const, 1), 2):
        raise ct.WinError(ct.get_last_error())
