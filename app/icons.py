"""Extract real Windows app icons (Win32 & UWP) via IShellItemImageFactory."""

from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import io
import threading
from pathlib import Path

from PIL import Image

from app.config import ICON_CACHE_DIR

_ICON_LOCK = threading.Lock()


class _GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_ulong),
        ("Data2", ctypes.c_ushort),
        ("Data3", ctypes.c_ushort),
        ("Data4", ctypes.c_ubyte * 8),
    ]


class _SIZE(ctypes.Structure):
    _fields_ = [("cx", ctypes.c_long), ("cy", ctypes.c_long)]


class _BITMAP(ctypes.Structure):
    _fields_ = [
        ("bmType", ctypes.c_long),
        ("bmWidth", ctypes.c_long),
        ("bmHeight", ctypes.c_long),
        ("bmWidthBytes", ctypes.c_long),
        ("bmPlanes", ctypes.c_ushort),
        ("bmBitsPixel", ctypes.c_ushort),
        ("bmBits", ctypes.c_void_p),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wt.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wt.WORD),
        ("biBitCount", wt.WORD),
        ("biCompression", wt.DWORD),
        ("biSizeImage", wt.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wt.DWORD),
        ("biClrImportant", wt.DWORD),
    ]


_IID_IMAGE_FACTORY = _GUID(
    0xBCC18B79, 0xBA16, 0x442F, (ctypes.c_ubyte * 8)(0x80, 0xC4, 0x8A, 0x59, 0xC3, 0x0C, 0x46, 0x3B)
)
_SIIGBF_RESIZETOFIT = 0x00000000


def _hbitmap_to_png(hbitmap: int) -> bytes | None:
    gdi32 = ctypes.windll.gdi32
    user32 = ctypes.windll.user32

    bmp = _BITMAP()
    if not gdi32.GetObjectW(wt.HANDLE(hbitmap), ctypes.sizeof(bmp), ctypes.byref(bmp)):
        return None
    w, h = bmp.bmWidth, bmp.bmHeight
    if w <= 0 or h <= 0:
        return None

    bmi = _BITMAPINFOHEADER()
    bmi.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
    bmi.biWidth = w
    bmi.biHeight = -h  # top-down DIB
    bmi.biPlanes = 1
    bmi.biBitCount = 32
    bmi.biCompression = 0  # BI_RGB

    buf = ctypes.create_string_buffer(w * h * 4)
    hdc = user32.GetDC(None)
    try:
        rows = gdi32.GetDIBits(hdc, wt.HANDLE(hbitmap), 0, h, buf, ctypes.byref(bmi), 0)
    finally:
        user32.ReleaseDC(None, hdc)
    if not rows:
        return None

    img = Image.frombuffer("RGBA", (w, h), buf, "raw", "BGRA", 0, 1)
    out = io.BytesIO()
    img.save(out, format="PNG")
    return out.getvalue()


def get_app_icon_png(app_uid: str, app_id: str, cache_dir: Path = ICON_CACHE_DIR, size: int = 96) -> bytes | None:
    """Return cached or freshly extracted PNG icon bytes for a Windows AppID."""
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path = cache_dir / f"{app_uid}.png"
    if cache_path.exists():
        return cache_path.read_bytes()

    with _ICON_LOCK:
        if cache_path.exists():
            return cache_path.read_bytes()

        ole32 = ctypes.windll.ole32
        shell32 = ctypes.windll.shell32
        gdi32 = ctypes.windll.gdi32

        ole32.CoInitialize(None)
        ptr = ctypes.c_void_p()
        hr = shell32.SHCreateItemFromParsingName(
            f"shell:AppsFolder\\{app_id}",
            None,
            ctypes.byref(_IID_IMAGE_FACTORY),
            ctypes.byref(ptr),
        )
        if hr != 0 or not ptr.value:
            return None

        vtable = ctypes.cast(ptr.value, ctypes.POINTER(ctypes.c_void_p)).contents.value
        vtbl_fn_ptrs = ctypes.cast(vtable, ctypes.POINTER(ctypes.c_void_p))

        # IShellItemImageFactory::GetImage is vtable index 3; IUnknown::Release is index 2
        get_image_type = ctypes.WINFUNCTYPE(ctypes.c_long, ctypes.c_void_p, _SIZE, ctypes.c_int, ctypes.POINTER(wt.HBITMAP))
        release_type = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)
        get_image = get_image_type(vtbl_fn_ptrs[3])
        release = release_type(vtbl_fn_ptrs[2])

        hbitmap = wt.HBITMAP()
        try:
            hr_img = get_image(ptr.value, _SIZE(size, size), _SIIGBF_RESIZETOFIT, ctypes.byref(hbitmap))
            if hr_img != 0 or not hbitmap.value:
                return None
            png_bytes = _hbitmap_to_png(hbitmap.value)
            if png_bytes:
                cache_path.write_bytes(png_bytes)
            return png_bytes
        finally:
            if hbitmap.value:
                gdi32.DeleteObject(hbitmap)
            release(ptr.value)
