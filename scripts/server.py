"""Servidor MCP (stdio) para controle rapido do desktop Windows.

Zero dependencias externas: apenas Python 3 stdlib + Win32/GDI+/ole32 via ctypes.
Opcionalmente usa uia_helper.exe (ao lado deste arquivo) para inspecao UI Automation.
Compativel com Antigravity, Antigravity CLI, Claude Code, Codex e qualquer cliente MCP stdio.
"""
import atexit
import base64
import ctypes
import ctypes.wintypes as w
import json
import os
import queue
import subprocess
import sys
import threading
import time
import uuid

# ---------- UTF-8 e DPI ----------
for _stream in (sys.stdin, sys.stdout, sys.stderr):
    if _stream is not None and hasattr(_stream, "reconfigure"):
        try:
            _stream.reconfigure(encoding="utf-8", newline="\n")
        except Exception:
            try:
                _stream.reconfigure(encoding="utf-8")
            except Exception:
                pass

u = ctypes.windll.user32
g = ctypes.windll.gdi32
k = ctypes.windll.kernel32
ole = ctypes.windll.ole32
gdip = ctypes.windll.gdiplus

try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
except Exception:
    try:
        u.SetProcessDPIAware()
    except Exception:
        pass

HERE = os.path.dirname(os.path.abspath(__file__))
UIA_HELPER = os.path.join(HERE, "uia_helper.exe")

# ---------- Constantes Win32 ----------
SRCCOPY = 0x00CC0020
CAPTUREBLT = 0x40000000
HALFTONE = 4
PW_RENDERFULLCONTENT = 0x00000002
MONITORINFOF_PRIMARY = 0x00000001

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_WHEEL = 0x0800
MOUSEEVENTF_HWHEEL = 0x1000
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

KEYEVENTF_EXTENDEDKEY = 0x0001
KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004

WM_CLOSE = 0x0010
SW_MAXIMIZE = 3
SW_MINIMIZE = 6
SW_RESTORE = 9

HWND_TOPMOST = ctypes.c_void_p(-1)
HWND_NOTOPMOST = ctypes.c_void_p(-2)
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002
DIB_RGB_COLORS = 0
PS_SOLID = 0

# ---------- Structs ----------
class GUID(ctypes.Structure):
    _fields_ = [
        ("Data1", ctypes.c_uint32),
        ("Data2", ctypes.c_uint16),
        ("Data3", ctypes.c_uint16),
        ("Data4", ctypes.c_ubyte * 8),
    ]


def _make_guid(s):
    return GUID.from_buffer_copy(uuid.UUID(s).bytes_le)


CLSID_JPEG = _make_guid("{557CF401-1A04-11D3-9A73-0000F81EF32E}")
CLSID_PNG = _make_guid("{557CF406-1A04-11D3-9A73-0000F81EF32E}")
ENCODER_QUALITY = _make_guid("{1D5BE4B5-FA4A-452D-9CDD-5DB35105E7EB}")


class GdiplusStartupInput(ctypes.Structure):
    _fields_ = [
        ("GdiplusVersion", ctypes.c_uint32),
        ("DebugEventCallback", ctypes.c_void_p),
        ("SuppressBackgroundThread", w.BOOL),
        ("SuppressExternalCodecs", w.BOOL),
    ]


class EncoderParameter(ctypes.Structure):
    _fields_ = [
        ("Guid", GUID),
        ("NumberOfValues", ctypes.c_ulong),
        ("Type", ctypes.c_ulong),
        ("Value", ctypes.c_void_p),
    ]


class EncoderParameters(ctypes.Structure):
    _fields_ = [
        ("Count", ctypes.c_uint),
        ("Parameter", EncoderParameter * 1),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", w.DWORD),
        ("biWidth", w.LONG),
        ("biHeight", w.LONG),
        ("biPlanes", w.WORD),
        ("biBitCount", w.WORD),
        ("biCompression", w.DWORD),
        ("biSizeImage", w.DWORD),
        ("biXPelsPerMeter", w.LONG),
        ("biYPelsPerMeter", w.LONG),
        ("biClrUsed", w.DWORD),
        ("biClrImportant", w.DWORD),
    ]


class MONITORINFOEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.DWORD),
        ("rcMonitor", w.RECT),
        ("rcWork", w.RECT),
        ("dwFlags", w.DWORD),
        ("szDevice", w.WCHAR * 32),
    ]


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", w.LONG),
        ("dy", w.LONG),
        ("mouseData", w.DWORD),
        ("dwFlags", w.DWORD),
        ("time", w.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", w.WORD),
        ("wScan", w.WORD),
        ("dwFlags", w.DWORD),
        ("time", w.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", w.DWORD),
        ("wParamL", w.WORD),
        ("wParamH", w.WORD),
    ]


class _INPUT_UNION(ctypes.Union):
    _fields_ = [
        ("mi", MOUSEINPUT),
        ("ki", KEYBDINPUT),
        ("hi", HARDWAREINPUT),
    ]


class INPUT(ctypes.Structure):
    _fields_ = [
        ("type", w.DWORD),
        ("u", _INPUT_UNION),
    ]


# ---------- Tipagem explicita 64-bit ----------
u.GetDC.argtypes = [w.HWND]
u.GetDC.restype = w.HDC
u.ReleaseDC.argtypes = [w.HWND, w.HDC]
u.ReleaseDC.restype = ctypes.c_int
u.GetSystemMetrics.argtypes = [ctypes.c_int]
u.GetSystemMetrics.restype = ctypes.c_int
u.GetCursorPos.argtypes = [ctypes.POINTER(w.POINT)]
u.GetCursorPos.restype = w.BOOL
u.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
u.GetWindowRect.restype = w.BOOL
u.IsWindow.argtypes = [w.HWND]
u.IsWindow.restype = w.BOOL
u.IsWindowVisible.argtypes = [w.HWND]
u.IsWindowVisible.restype = w.BOOL
u.IsIconic.argtypes = [w.HWND]
u.IsIconic.restype = w.BOOL
u.IsZoomed.argtypes = [w.HWND]
u.IsZoomed.restype = w.BOOL
u.GetWindowTextLengthW.argtypes = [w.HWND]
u.GetWindowTextLengthW.restype = ctypes.c_int
u.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u.GetWindowTextW.restype = ctypes.c_int
u.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
u.GetClassNameW.restype = ctypes.c_int
u.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
u.GetWindowThreadProcessId.restype = w.DWORD
u.GetForegroundWindow.argtypes = []
u.GetForegroundWindow.restype = w.HWND
u.WindowFromPoint.argtypes = [w.POINT]
u.WindowFromPoint.restype = w.HWND
u.GetAncestor.argtypes = [w.HWND, w.UINT]
u.GetAncestor.restype = w.HWND
u.SetForegroundWindow.argtypes = [w.HWND]
u.SetForegroundWindow.restype = w.BOOL
u.BringWindowToTop.argtypes = [w.HWND]
u.BringWindowToTop.restype = w.BOOL
u.AttachThreadInput.argtypes = [w.DWORD, w.DWORD, w.BOOL]
u.AttachThreadInput.restype = w.BOOL
u.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
u.ShowWindow.restype = w.BOOL
u.MoveWindow.argtypes = [w.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.BOOL]
u.MoveWindow.restype = w.BOOL
u.SetWindowPos.argtypes = [w.HWND, ctypes.c_void_p, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.UINT]
u.SetWindowPos.restype = w.BOOL
u.PostMessageW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
u.PostMessageW.restype = w.BOOL
u.PrintWindow.argtypes = [w.HWND, w.HDC, w.UINT]
u.PrintWindow.restype = w.BOOL
u.SendInput.argtypes = [w.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
u.SendInput.restype = w.UINT
u.MapVirtualKeyW.argtypes = [w.UINT, w.UINT]
u.MapVirtualKeyW.restype = w.UINT
u.GetMonitorInfoW.argtypes = [w.HANDLE, ctypes.POINTER(MONITORINFOEXW)]
u.GetMonitorInfoW.restype = w.BOOL
u.OpenClipboard.argtypes = [w.HWND]
u.OpenClipboard.restype = w.BOOL
u.CloseClipboard.argtypes = []
u.CloseClipboard.restype = w.BOOL
u.EmptyClipboard.argtypes = []
u.EmptyClipboard.restype = w.BOOL
u.GetClipboardData.argtypes = [w.UINT]
u.GetClipboardData.restype = w.HANDLE
u.SetClipboardData.argtypes = [w.UINT, w.HANDLE]
u.SetClipboardData.restype = w.HANDLE

MONITORENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HANDLE, w.HDC, ctypes.POINTER(w.RECT), w.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
u.EnumDisplayMonitors.argtypes = [w.HDC, ctypes.POINTER(w.RECT), MONITORENUMPROC, w.LPARAM]
u.EnumDisplayMonitors.restype = w.BOOL
u.EnumWindows.argtypes = [WNDENUMPROC, w.LPARAM]
u.EnumWindows.restype = w.BOOL
u.EnumChildWindows.argtypes = [w.HWND, WNDENUMPROC, w.LPARAM]
u.EnumChildWindows.restype = w.BOOL

g.CreateCompatibleDC.argtypes = [w.HDC]
g.CreateCompatibleDC.restype = w.HDC
g.CreateCompatibleBitmap.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int]
g.CreateCompatibleBitmap.restype = w.HBITMAP
g.SelectObject.argtypes = [w.HDC, ctypes.c_void_p]
g.SelectObject.restype = ctypes.c_void_p
g.DeleteObject.argtypes = [ctypes.c_void_p]
g.DeleteObject.restype = w.BOOL
g.DeleteDC.argtypes = [w.HDC]
g.DeleteDC.restype = w.BOOL
g.BitBlt.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HDC, ctypes.c_int, ctypes.c_int, w.DWORD]
g.BitBlt.restype = w.BOOL
g.StretchBlt.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, w.DWORD]
g.StretchBlt.restype = w.BOOL
g.SetStretchBltMode.argtypes = [w.HDC, ctypes.c_int]
g.SetStretchBltMode.restype = ctypes.c_int
g.SetBrushOrgEx.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.POINTER(w.POINT)]
g.SetBrushOrgEx.restype = w.BOOL
g.GetDIBits.argtypes = [w.HDC, w.HBITMAP, w.UINT, w.UINT, ctypes.c_void_p, ctypes.POINTER(BITMAPINFOHEADER), w.UINT]
g.GetDIBits.restype = ctypes.c_int
g.CreatePen.argtypes = [ctypes.c_int, ctypes.c_int, w.DWORD]
g.CreatePen.restype = ctypes.c_void_p
g.MoveToEx.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int, ctypes.POINTER(w.POINT)]
g.MoveToEx.restype = w.BOOL
g.LineTo.argtypes = [w.HDC, ctypes.c_int, ctypes.c_int]
g.LineTo.restype = w.BOOL

k.OpenProcess.argtypes = [w.DWORD, w.BOOL, w.DWORD]
k.OpenProcess.restype = w.HANDLE
k.CloseHandle.argtypes = [w.HANDLE]
k.CloseHandle.restype = w.BOOL
k.QueryFullProcessImageNameW.argtypes = [w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD)]
k.QueryFullProcessImageNameW.restype = w.BOOL
k.GetCurrentThreadId.argtypes = []
k.GetCurrentThreadId.restype = w.DWORD
k.GlobalAlloc.argtypes = [w.UINT, ctypes.c_size_t]
k.GlobalAlloc.restype = w.HGLOBAL
k.GlobalFree.argtypes = [w.HGLOBAL]
k.GlobalFree.restype = w.HGLOBAL
k.GlobalLock.argtypes = [w.HGLOBAL]
k.GlobalLock.restype = ctypes.c_void_p
k.GlobalUnlock.argtypes = [w.HGLOBAL]
k.GlobalUnlock.restype = w.BOOL
k.GlobalSize.argtypes = [w.HGLOBAL]
k.GlobalSize.restype = ctypes.c_size_t

ole.CreateStreamOnHGlobal.argtypes = [w.HGLOBAL, w.BOOL, ctypes.POINTER(ctypes.c_void_p)]
ole.CreateStreamOnHGlobal.restype = ctypes.c_long
ole.GetHGlobalFromStream.argtypes = [ctypes.c_void_p, ctypes.POINTER(w.HGLOBAL)]
ole.GetHGlobalFromStream.restype = ctypes.c_long

gdip.GdiplusStartup.argtypes = [ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(GdiplusStartupInput), ctypes.c_void_p]
gdip.GdiplusStartup.restype = ctypes.c_int
gdip.GdiplusShutdown.argtypes = [ctypes.c_void_p]
gdip.GdiplusShutdown.restype = None
gdip.GdipCreateBitmapFromHBITMAP.argtypes = [w.HBITMAP, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
gdip.GdipCreateBitmapFromHBITMAP.restype = ctypes.c_int
gdip.GdipSaveImageToStream.argtypes = [ctypes.c_void_p, ctypes.c_void_p, ctypes.POINTER(GUID), ctypes.c_void_p]
gdip.GdipSaveImageToStream.restype = ctypes.c_int
gdip.GdipDisposeImage.argtypes = [ctypes.c_void_p]
gdip.GdipDisposeImage.restype = ctypes.c_int

_lock = threading.RLock()  # RLock: macro run chama _dispatch de dentro do próprio lock
_gdip_token = ctypes.c_void_p()
_gdip_ready = False


def _ensure_gdip():
    global _gdip_ready
    if _gdip_ready:
        return
    si = GdiplusStartupInput(1, None, False, False)
    status = gdip.GdiplusStartup(ctypes.byref(_gdip_token), ctypes.byref(si), None)
    if status != 0:
        raise RuntimeError(f"GdiplusStartup falhou (status={status})")
    _gdip_ready = True


def _shutdown_gdip():
    global _gdip_ready
    if _gdip_ready and _gdip_token.value:
        try:
            gdip.GdiplusShutdown(_gdip_token)
        except Exception:
            pass
        _gdip_ready = False


atexit.register(_shutdown_gdip)


def _release_com(ptr):
    if not ptr or not ptr.value:
        return
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    release_fn = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
    release_fn(ptr)


def _encode_hbitmap(hbm, fmt="jpeg", quality=68):
    """Codifica HBITMAP em JPEG ou PNG em memoria via GDI+."""
    _ensure_gdip()
    gp_bmp = ctypes.c_void_p()
    stream = ctypes.c_void_p()
    try:
        st = gdip.GdipCreateBitmapFromHBITMAP(hbm, None, ctypes.byref(gp_bmp))
        if st != 0:
            raise RuntimeError(f"GdipCreateBitmapFromHBITMAP falhou (status={st})")
        hr = ole.CreateStreamOnHGlobal(None, True, ctypes.byref(stream))
        if hr != 0:
            raise RuntimeError(f"CreateStreamOnHGlobal falhou (hr={hr})")

        fmt_low = (fmt or "jpeg").lower()
        if fmt_low == "png":
            clsid = CLSID_PNG
            enc_ptr = None
            mime = "image/png"
        else:
            clsid = CLSID_JPEG
            q_val = ctypes.c_ulong(max(10, min(100, int(quality))))
            ep = EncoderParameters()
            ep.Count = 1
            ep.Parameter[0].Guid = ENCODER_QUALITY
            ep.Parameter[0].NumberOfValues = 1
            ep.Parameter[0].Type = 4  # EncoderParameterValueTypeLong
            ep.Parameter[0].Value = ctypes.cast(ctypes.byref(q_val), ctypes.c_void_p)
            enc_ptr = ctypes.byref(ep)
            mime = "image/jpeg"

        st = gdip.GdipSaveImageToStream(gp_bmp, stream, ctypes.byref(clsid), enc_ptr)
        if st != 0:
            raise RuntimeError(f"GdipSaveImageToStream falhou (status={st})")

        hglobal = w.HGLOBAL()
        hr = ole.GetHGlobalFromStream(stream, ctypes.byref(hglobal))
        if hr != 0 or not hglobal:
            raise RuntimeError(f"GetHGlobalFromStream falhou (hr={hr})")

        size = k.GlobalSize(hglobal)
        ptr = k.GlobalLock(hglobal)
        if not ptr:
            raise RuntimeError("GlobalLock falhou")
        try:
            raw = ctypes.string_at(ptr, size)
        finally:
            k.GlobalUnlock(hglobal)
        return raw, mime
    finally:
        if gp_bmp.value:
            gdip.GdipDisposeImage(gp_bmp)
        if stream.value:
            _release_com(stream)


# ---------- Monitores e Tela ----------
def _virtual_rect():
    return (
        u.GetSystemMetrics(SM_XVIRTUALSCREEN),
        u.GetSystemMetrics(SM_YVIRTUALSCREEN),
        u.GetSystemMetrics(SM_CXVIRTUALSCREEN),
        u.GetSystemMetrics(SM_CYVIRTUALSCREEN),
    )


def _cursor_pos():
    pt = w.POINT(0, 0)
    u.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y


def _list_monitors():
    mons = []

    def cb(hmon, _hdc, _lprc, _lp):
        info = MONITORINFOEXW()
        info.cbSize = ctypes.sizeof(MONITORINFOEXW)
        if u.GetMonitorInfoW(hmon, ctypes.byref(info)):
            rm = info.rcMonitor
            rw = info.rcWork
            mons.append({
                "name": info.szDevice,
                "rect": [rm.left, rm.top, rm.right - rm.left, rm.bottom - rm.top],
                "work_area": [rw.left, rw.top, rw.right - rw.left, rw.bottom - rw.top],
                "primary": bool(info.dwFlags & MONITORINFOF_PRIMARY),
            })
        return True

    u.EnumDisplayMonitors(None, None, MONITORENUMPROC(cb), 0)
    mons.sort(key=lambda m: (not m["primary"], m["rect"][0], m["rect"][1]))
    for idx, m in enumerate(mons):
        m["index"] = idx
    return mons


# ---------- Janelas ----------
def _exe_of(pid):
    h = k.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        n = w.DWORD(1024)
        if k.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(n)):
            return os.path.basename(buf.value)
        return ""
    finally:
        k.CloseHandle(h)


def _window_title(hwnd):
    n = u.GetWindowTextLengthW(hwnd)
    if n <= 0:
        return ""
    buf = ctypes.create_unicode_buffer(n + 1)
    u.GetWindowTextW(hwnd, buf, n + 1)
    return buf.value


def _window_class(hwnd):
    buf = ctypes.create_unicode_buffer(256)
    u.GetClassNameW(hwnd, buf, 256)
    return buf.value


def _window_rect(hwnd):
    r = w.RECT()
    u.GetWindowRect(hwnd, ctypes.byref(r))
    return r.left, r.top, r.right - r.left, r.bottom - r.top


def _window_info(hwnd, fg_hwnd=None):
    title = _window_title(hwnd)
    x, y, ww, hh = _window_rect(hwnd)
    pid = w.DWORD(0)
    u.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if u.IsIconic(hwnd):
        state = "minimized"
    elif u.IsZoomed(hwnd):
        state = "maximized"
    else:
        state = "normal"
    if fg_hwnd is None:
        fg_hwnd = u.GetForegroundWindow()
    return {
        "hwnd": int(hwnd),
        "title": title,
        "exe": _exe_of(pid.value),
        "pid": int(pid.value),
        "rect": [x, y, ww, hh],
        "state": state,
        "active": int(hwnd) == int(fg_hwnd or 0),
    }


def _list_windows(filter_text=""):
    flt = (filter_text or "").strip().lower()
    fg = u.GetForegroundWindow()
    out = []

    def cb(hwnd, _lp):
        if not u.IsWindowVisible(hwnd):
            return True
        title = _window_title(hwnd)
        if not title:
            return True
        x, y, ww, hh = _window_rect(hwnd)
        if not u.IsIconic(hwnd) and (ww <= 0 or hh <= 0):
            return True
        info = _window_info(hwnd, fg)
        if flt and flt not in info["title"].lower() and flt not in info["exe"].lower():
            return True
        out.append(info)
        return True

    u.EnumWindows(WNDENUMPROC(cb), 0)
    return out


def _find_window(hwnd=None, title=""):
    if hwnd is not None:
        h = int(hwnd)
        if not u.IsWindow(h):
            raise RuntimeError(f"hwnd invalido: {h}")
        return h
    q = (title or "").strip().lower()
    if not q:
        fg = u.GetForegroundWindow()
        if not fg:
            raise RuntimeError("nenhuma janela ativa encontrada")
        return int(fg)
    wins = _list_windows(q)
    if not wins:
        raise RuntimeError(f"janela nao encontrada para '{title}'")
    # Prioriza janela ativa e depois correspondencia exata de exe/titulo
    wins.sort(key=lambda d: (
        not d["active"],
        d["title"].lower() != q and d["exe"].lower() != q,
        d["state"] == "minimized",
    ))
    return int(wins[0]["hwnd"])


def _focus_window(hwnd):
    if u.IsIconic(hwnd):
        u.ShowWindow(hwnd, SW_RESTORE)
    fg = u.GetForegroundWindow()
    if int(fg or 0) == int(hwnd):
        return True
    cur_tid = k.GetCurrentThreadId()
    fg_tid = u.GetWindowThreadProcessId(fg, None) if fg else 0
    tgt_tid = u.GetWindowThreadProcessId(hwnd, None)
    attached_fg = False
    attached_tgt = False
    try:
        if fg_tid and fg_tid != cur_tid:
            attached_fg = bool(u.AttachThreadInput(cur_tid, fg_tid, True))
        if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
            attached_tgt = bool(u.AttachThreadInput(cur_tid, tgt_tid, True))
        u.BringWindowToTop(hwnd)
        u.SetForegroundWindow(hwnd)
    finally:
        if attached_tgt:
            u.AttachThreadInput(cur_tid, tgt_tid, False)
        if attached_fg:
            u.AttachThreadInput(cur_tid, fg_tid, False)
    return int(u.GetForegroundWindow() or 0) == int(hwnd)


def _window_control(action, hwnd=None, title="", x=None, y=None, width=None, height=None, topmost=None):
    h = _find_window(hwnd, title)
    act = (action or "").strip().lower()
    if act == "focus":
        ok = _focus_window(h)
        msg = "focada" if ok else "solicitado foco"
    elif act == "minimize":
        u.ShowWindow(h, SW_MINIMIZE)
        msg = "minimizada"
    elif act == "maximize":
        u.ShowWindow(h, SW_MAXIMIZE)
        msg = "maximizada"
    elif act == "restore":
        u.ShowWindow(h, SW_RESTORE)
        msg = "restaurada"
    elif act == "close":
        u.PostMessageW(h, WM_CLOSE, 0, 0)
        msg = "fechamento solicitado"
    elif act == "move":
        cx, cy, cw, ch = _window_rect(h)
        nx = cx if x is None else int(x)
        ny = cy if y is None else int(y)
        nw = cw if width is None else int(width)
        nh = ch if height is None else int(height)
        u.MoveWindow(h, nx, ny, nw, nh, True)
        msg = f"movida para [{nx}, {ny}, {nw}, {nh}]"
    elif act == "topmost":
        flag = HWND_TOPMOST if (True if topmost is None else bool(topmost)) else HWND_NOTOPMOST
        u.SetWindowPos(h, flag, 0, 0, 0, 0, SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE)
        msg = "topmost=on" if flag == HWND_TOPMOST else "topmost=off"
    else:
        raise RuntimeError(f"acao de janela desconhecida: {act}")
    info = _window_info(h) if u.IsWindow(h) else {"hwnd": h}
    return f"{msg} | hwnd={h} title={info.get('title', '')!r}"


# ---------- Captura de tela ----------
def _resolve_region(monitor=None, hwnd=None, crop=None):
    """Retorna (sx, sy, sw, sh, target_hwnd, label)."""
    target_hwnd = None
    if hwnd is not None:
        h = int(hwnd)
        if not u.IsWindow(h):
            raise RuntimeError(f"hwnd invalido: {h}")
        if u.IsIconic(h):
            raise RuntimeError(f"janela minimizada (hwnd={h}); restaure antes de capturar")
        sx, sy, sw, sh = _window_rect(h)
        target_hwnd = h
        label = f"hwnd={h}"
    elif monitor is not None:
        mons = _list_monitors()
        idx = int(monitor)
        if idx < 0 or idx >= len(mons):
            raise RuntimeError(f"monitor invalido: {idx} (disponiveis: 0..{len(mons) - 1})")
        sx, sy, sw, sh = mons[idx]["rect"]
        label = f"monitor={idx}"
    else:
        sx, sy, sw, sh = _virtual_rect()
        label = "virtual"

    if sw <= 0 or sh <= 0:
        raise RuntimeError(f"dimensao de captura invalida: {sw}x{sh}")

    if crop:
        if len(crop) != 4:
            raise RuntimeError("crop deve ser [x0, y0, x1, y1]")
        x0, y0, x1, y1 = [int(v) for v in crop]
        x0 = max(0, min(sw - 1, x0))
        y0 = max(0, min(sh - 1, y0))
        x1 = max(x0 + 1, min(sw, x1))
        y1 = max(y0 + 1, min(sh, y1))
        sx, sy, sw, sh = sx + x0, sy + y0, x1 - x0, y1 - y0
        label += f" crop=[{x0},{y0},{x1},{y1}]"
    return sx, sy, sw, sh, target_hwnd, label


def _capture_bytes(scale=0.5, quality=68, fmt="jpeg", monitor=None, hwnd=None, background=False, crop=None, cursor=True):
    t0 = time.perf_counter()
    scale = max(0.1, min(1.0, float(scale)))
    sx, sy, sw, sh, target_hwnd, label = _resolve_region(monitor=monitor, hwnd=hwnd, crop=crop)
    dw = max(1, int(round(sw * scale)))
    dh = max(1, int(round(sh * scale)))
    cur_x, cur_y = _cursor_pos()

    screen_dc = u.GetDC(None)
    if not screen_dc:
        raise RuntimeError("GetDC(NULL) falhou")
    src_dc = None
    src_bmp = None
    src_old = None
    dst_dc = None
    dst_bmp = None
    dst_old = None
    try:
        use_bg = bool(background and target_hwnd is not None and not crop)
        if use_bg:
            src_dc = g.CreateCompatibleDC(screen_dc)
            src_bmp = g.CreateCompatibleBitmap(screen_dc, sw, sh)
            src_old = g.SelectObject(src_dc, src_bmp)
            if not u.PrintWindow(target_hwnd, src_dc, PW_RENDERFULLCONTENT):
                g.BitBlt(src_dc, 0, 0, sw, sh, screen_dc, sx, sy, SRCCOPY | CAPTUREBLT)
            blt_dc, bx, by = src_dc, 0, 0
        else:
            blt_dc, bx, by = screen_dc, sx, sy

        dst_dc = g.CreateCompatibleDC(screen_dc)
        dst_bmp = g.CreateCompatibleBitmap(screen_dc, dw, dh)
        dst_old = g.SelectObject(dst_dc, dst_bmp)

        if dw == sw and dh == sh:
            ok = g.BitBlt(dst_dc, 0, 0, dw, dh, blt_dc, bx, by, SRCCOPY | CAPTUREBLT)
        else:
            g.SetStretchBltMode(dst_dc, HALFTONE)
            g.SetBrushOrgEx(dst_dc, 0, 0, None)
            ok = g.StretchBlt(dst_dc, 0, 0, dw, dh, blt_dc, bx, by, sw, sh, SRCCOPY | CAPTUREBLT)
        if not ok:
            raise RuntimeError("BitBlt/StretchBlt falhou (sessao sem desktop interativo?)")

        if cursor and sx <= cur_x < sx + sw and sy <= cur_y < sy + sh:
            mx = int((cur_x - sx) * (dw / float(sw)))
            my = int((cur_y - sy) * (dh / float(sh)))
            pen = g.CreatePen(PS_SOLID, 2, 0x0000FF)  # BGR vermelho
            if pen:
                old_pen = g.SelectObject(dst_dc, pen)
                try:
                    arm = 7
                    g.MoveToEx(dst_dc, mx - arm, my, None)
                    g.LineTo(dst_dc, mx + arm + 1, my)
                    g.MoveToEx(dst_dc, mx, my - arm, None)
                    g.LineTo(dst_dc, mx, my + arm + 1)
                finally:
                    g.SelectObject(dst_dc, old_pen)
                    g.DeleteObject(pen)

        raw, mime = _encode_hbitmap(dst_bmp, fmt=fmt, quality=quality)
    finally:
        if dst_old and dst_dc:
            g.SelectObject(dst_dc, dst_old)
        if dst_bmp:
            g.DeleteObject(dst_bmp)
        if dst_dc:
            g.DeleteDC(dst_dc)
        if src_old and src_dc:
            g.SelectObject(src_dc, src_old)
        if src_bmp:
            g.DeleteObject(src_bmp)
        if src_dc:
            g.DeleteDC(src_dc)
        u.ReleaseDC(None, screen_dc)

    ms = (time.perf_counter() - t0) * 1000.0
    meta = (
        f"{label} origem=[{sx},{sy},{sw},{sh}] imagem={dw}x{dh} scale={scale:.2f} "
        f"cursor=({cur_x},{cur_y}) {len(raw)/1024:.1f}KB {ms:.1f}ms"
    )
    return raw, mime, meta, {"rect": [sx, sy, sw, sh], "size": [dw, dh], "ms": round(ms, 1), "kb": round(len(raw) / 1024.0, 1), "cursor": [cur_x, cur_y]}


def _shot_blocks(scale=0.5, quality=68, fmt="jpeg", monitor=None, hwnd=None, background=False, crop=None, cursor=True):
    raw, mime, meta, _ = _capture_bytes(
        scale=scale, quality=quality, fmt=fmt, monitor=monitor, hwnd=hwnd,
        background=background, crop=crop, cursor=cursor,
    )
    return {"type": "image", "data": base64.b64encode(raw).decode("ascii"), "mimeType": mime}, meta


def _frame_signature(hwnd=None, monitor=None):
    W, H = 48, 36
    sx, sy, sw, sh, _, _ = _resolve_region(monitor=monitor, hwnd=hwnd, crop=None)
    screen_dc = u.GetDC(None)
    mdc = g.CreateCompatibleDC(screen_dc)
    bmp = g.CreateCompatibleBitmap(screen_dc, W, H)
    old = g.SelectObject(mdc, bmp)
    try:
        g.SetStretchBltMode(mdc, HALFTONE)
        g.SetBrushOrgEx(mdc, 0, 0, None)
        g.StretchBlt(mdc, 0, 0, W, H, screen_dc, sx, sy, sw, sh, SRCCOPY)
        bi = BITMAPINFOHEADER()
        bi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        bi.biWidth = W
        bi.biHeight = -H
        bi.biPlanes = 1
        bi.biBitCount = 32
        buf = ctypes.create_string_buffer(W * H * 4)
        g.GetDIBits(mdc, bmp, 0, H, buf, ctypes.byref(bi), DIB_RGB_COLORS)
        raw = buf.raw
        return bytes((raw[i] + raw[i + 1] + raw[i + 2]) // 3 for i in range(0, W * H * 4, 4))
    finally:
        g.SelectObject(mdc, old)
        g.DeleteObject(bmp)
        g.DeleteDC(mdc)
        u.ReleaseDC(None, screen_dc)


def _wait_change(timeout_ms=10000, hwnd=None, monitor=None, cells=28, settle_ms=100):
    base = _frame_signature(hwnd=hwnd, monitor=monitor)
    t0 = time.perf_counter()
    deadline = t0 + max(100, min(60000, int(timeout_ms))) / 1000.0
    changed = False
    last_change = None
    last_sig = base
    while time.perf_counter() < deadline:
        time.sleep(0.03)
        cur = _frame_signature(hwnd=hwnd, monitor=monitor)
        if not changed:
            diff = sum(1 for a, b in zip(base, cur) if abs(a - b) > 20)
            if diff >= cells:
                changed = True
                last_change = time.perf_counter()
                last_sig = cur
        else:
            diff = sum(1 for a, b in zip(last_sig, cur) if abs(a - b) > 16)
            if diff >= 12:
                last_change = time.perf_counter()
                last_sig = cur
            elif (time.perf_counter() - last_change) * 1000.0 >= settle_ms:
                return True
    return changed


# ---------- Entrada (Mouse & Teclado via SendInput) ----------
def _send_inputs(*items):
    if not items:
        return
    arr = (INPUT * len(items))(*items)
    sent = u.SendInput(len(items), arr, ctypes.sizeof(INPUT))
    if sent != len(items):
        raise RuntimeError(f"SendInput enviou {sent}/{len(items)} eventos (janela elevada/UAC?)")


def _abs_coords(x, y):
    vx, vy, vw, vh = _virtual_rect()
    if vw <= 1 or vh <= 1:
        return 0, 0
    nx = int(round((float(x) - vx) * 65535.0 / (vw - 1)))
    ny = int(round((float(y) - vy) * 65535.0 / (vh - 1)))
    return max(0, min(65535, nx)), max(0, min(65535, ny))


def _mouse_event(flags, dx=0, dy=0, data=0):
    return INPUT(type=INPUT_MOUSE, u=_INPUT_UNION(mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)))


def _mouse_move(x, y):
    nx, ny = _abs_coords(x, y)
    _send_inputs(_mouse_event(MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK, nx, ny))


def _mouse_click(x=None, y=None, button="left", double=False, triple=False):
    if x is not None and y is not None:
        _mouse_move(x, y)
        time.sleep(0.01)
    btn = (button or "left").lower()
    if btn == "right":
        down, up = MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP
    elif btn == "middle":
        down, up = MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP
    else:
        down, up = MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP
    reps = 3 if triple else (2 if double else 1)
    for i in range(reps):
        _send_inputs(_mouse_event(down), _mouse_event(up))
        if i + 1 < reps:
            time.sleep(0.04)


def _mouse_drag(x1, y1, x2, y2, button="left", steps=10):
    btn = (button or "left").lower()
    down, up = (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) if btn == "right" else (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP)
    steps = max(2, min(40, int(steps)))
    _mouse_move(x1, y1)
    time.sleep(0.02)
    _send_inputs(_mouse_event(down))
    time.sleep(0.03)
    for i in range(1, steps + 1):
        t = i / float(steps)
        _mouse_move(x1 + (x2 - x1) * t, y1 + (y2 - y1) * t)
        time.sleep(0.012)
    _send_inputs(_mouse_event(up))


def _mouse_scroll(amount, at=None, axis="y"):
    if at is not None and len(at) == 2:
        _mouse_move(at[0], at[1])
        time.sleep(0.01)
    flag = MOUSEEVENTF_HWHEEL if (axis or "y").lower() == "x" else MOUSEEVENTF_WHEEL
    _send_inputs(_mouse_event(flag, data=int(amount) * 120))


VK = {
    "backspace": 0x08, "bs": 0x08, "tab": 0x09, "enter": 0x0D, "return": 0x0D,
    "shift": 0x10, "lshift": 0xA0, "rshift": 0xA1,
    "ctrl": 0x11, "control": 0x11, "lctrl": 0xA2, "rctrl": 0xA3,
    "alt": 0x12, "menu": 0x12, "lalt": 0xA4, "ralt": 0xA5,
    "pause": 0x13, "capslock": 0x14, "esc": 0x1B, "escape": 0x1B, "space": 0x20,
    "pgup": 0x21, "pageup": 0x21, "pgdn": 0x22, "pagedown": 0x22,
    "end": 0x23, "home": 0x24,
    "left": 0x25, "up": 0x26, "right": 0x27, "down": 0x28,
    "printscreen": 0x2C, "prtsc": 0x2C, "insert": 0x2D, "ins": 0x2D, "delete": 0x2E, "del": 0x2E,
    "win": 0x5B, "lwin": 0x5B, "super": 0x5B, "rwin": 0x5C, "apps": 0x5D,
    "numlock": 0x90, "scrolllock": 0x91,
    "volume_mute": 0xAD, "mute": 0xAD, "volume_down": 0xAE, "volume_up": 0xAF,
    "media_next": 0xB0, "media_prev": 0xB1, "media_stop": 0xB2, "media_play_pause": 0xB3,
    ";": 0xBA, "=": 0xBB, ",": 0xBC, "-": 0xBD, ".": 0xBE, "/": 0xBF, "`": 0xC0,
    "[": 0xDB, "\\": 0xDC, "]": 0xDD, "'": 0xDE,
}
for _i in range(1, 25):
    VK[f"f{_i}"] = 0x6F + _i
for _c in "abcdefghijklmnopqrstuvwxyz0123456789":
    VK[_c] = ord(_c.upper())

EXTENDED_VKS = {
    0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28,
    0x2C, 0x2D, 0x2E, 0x5B, 0x5C, 0x5D, 0x90, 0xA3, 0xA5,
    0xAD, 0xAE, 0xAF, 0xB0, 0xB1, 0xB2, 0xB3,
}


def _key_event(vk=0, scan=0, flags=0):
    return INPUT(type=INPUT_KEYBOARD, u=_INPUT_UNION(ki=KEYBDINPUT(vk, scan, flags, 0, 0)))


def _press_key(spec, hold_ms=15):
    parts = [p.strip().lower() for p in spec.split("+") if p.strip()]
    if not parts:
        raise RuntimeError("tecla vazia")
    vks = []
    for p in parts:
        if p not in VK:
            raise RuntimeError(f"tecla desconhecida: {p}")
        vks.append(VK[p])
    downs = []
    for v in vks:
        sc = u.MapVirtualKeyW(v, 0)
        fl = KEYEVENTF_EXTENDEDKEY if v in EXTENDED_VKS else 0
        downs.append(_key_event(v, sc, fl))
    _send_inputs(*downs)
    time.sleep(max(1, min(10000, int(hold_ms))) / 1000.0)
    ups = []
    for v in reversed(vks):
        sc = u.MapVirtualKeyW(v, 0)
        fl = KEYEVENTF_KEYUP | (KEYEVENTF_EXTENDEDKEY if v in EXTENDED_VKS else 0)
        ups.append(_key_event(v, sc, fl))
    _send_inputs(*ups)


# ---------- Clipboard ----------
def _clipboard_get():
    for _ in range(5):
        if u.OpenClipboard(None):
            break
        time.sleep(0.01)
    else:
        raise RuntimeError("nao foi possivel abrir a area de transferencia")
    try:
        h = u.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        ptr = k.GlobalLock(h)
        if not ptr:
            return ""
        try:
            return ctypes.wstring_at(ptr)
        finally:
            k.GlobalUnlock(h)
    finally:
        u.CloseClipboard()


def _clipboard_set(text):
    data = (text or "").encode("utf-16-le") + b"\x00\x00"
    for _ in range(5):
        if u.OpenClipboard(None):
            break
        time.sleep(0.01)
    else:
        raise RuntimeError("nao foi possivel abrir a area de transferencia")
    hmem = None
    try:
        u.EmptyClipboard()
        hmem = k.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            raise RuntimeError("GlobalAlloc falhou")
        ptr = k.GlobalLock(hmem)
        if not ptr:
            raise RuntimeError("GlobalLock falhou")
        ctypes.memmove(ptr, data, len(data))
        k.GlobalUnlock(hmem)
        if not u.SetClipboardData(CF_UNICODETEXT, hmem):
            raise RuntimeError("SetClipboardData falhou")
        hmem = None  # Windows assumiu posse
    finally:
        if hmem:
            k.GlobalFree(hmem)
        u.CloseClipboard()


def _type_text(text, paste=False, restore_clipboard=True):
    if not text:
        return
    if paste:
        prev = None
        if restore_clipboard:
            try:
                prev = _clipboard_get()
            except Exception:
                prev = None
        _clipboard_set(text)
        time.sleep(0.015)
        _press_key("ctrl+v", hold_ms=15)
        time.sleep(0.04)
        if restore_clipboard and prev is not None:
            try:
                _clipboard_set(prev)
            except Exception:
                pass
        return

    items = []
    for ch in text:
        if ch == "\r":
            continue
        if ch == "\n":
            sc = u.MapVirtualKeyW(0x0D, 0)
            items.append(_key_event(0x0D, sc, 0))
            items.append(_key_event(0x0D, sc, KEYEVENTF_KEYUP))
        elif ch == "\t":
            sc = u.MapVirtualKeyW(0x09, 0)
            items.append(_key_event(0x09, sc, 0))
            items.append(_key_event(0x09, sc, KEYEVENTF_KEYUP))
        else:
            raw = ch.encode("utf-16-le")
            for i in range(0, len(raw), 2):
                code_unit = raw[i] | (raw[i + 1] << 8)
                items.append(_key_event(0, code_unit, KEYEVENTF_UNICODE))
                items.append(_key_event(0, code_unit, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        if len(items) >= 120:
            _send_inputs(*items)
            items = []
    if items:
        _send_inputs(*items)


# ---------- Abrir aplicativos / URLs / ms-settings ----------
def _wait_window(substr, timeout_ms=8000, focus=True):
    t0 = time.perf_counter()
    deadline = t0 + max(100, min(60000, int(timeout_ms))) / 1000.0
    while time.perf_counter() < deadline:
        wins = _list_windows(substr)
        if wins:
            h = int(wins[0]["hwnd"])
            if focus:
                _focus_window(h)
            return wins[0]
        time.sleep(0.08)
    raise RuntimeError(f"janela '{substr}' nao apareceu em {timeout_ms}ms")


def _open_target(target, args=None, cwd=None, wait_window="", timeout_ms=8000):
    if not target:
        raise RuntimeError("target vazio")
    if args or cwd:
        cmd = [target] + (list(args) if isinstance(args, list) else [str(args)])
        subprocess.Popen(cmd, cwd=cwd or None)
    else:
        os.startfile(target)
    if wait_window:
        w_info = _wait_window(wait_window, timeout_ms=timeout_ms, focus=True)
        return f"aberto '{target}' | janela hwnd={w_info['hwnd']} title={w_info['title']!r}"
    return f"aberto '{target}'"


# ---------- Inspecao UI (uia_helper.exe + fallback Win32) ----------
def _inspect_ui_fallback(hwnd, flt="", max_items=80):
    items = []
    f = (flt or "").strip().lower()

    def cb(ch, _lp):
        if len(items) >= max_items:
            return False
        if not u.IsWindowVisible(ch):
            return True
        name = _window_title(ch)
        cls = _window_class(ch)
        if f and f not in name.lower() and f not in cls.lower():
            return True
        x, y, ww, hh = _window_rect(ch)
        if ww <= 0 or hh <= 0:
            return True
        items.append({
            "name": name[:120],
            "type": cls,
            "auto_id": "",
            "value": "",
            "rect": [x, y, ww, hh],
            "center": [x + ww // 2, y + hh // 2],
        })
        return True

    u.EnumChildWindows(hwnd, WNDENUMPROC(cb), 0)
    return {"engine": "win32-fallback", "hwnd": int(hwnd), "count": len(items), "items": items}


def _page_windows(hwnd):
    """Áreas de página de apps Chromium/Electron: o conteúdo só aparece lendo a partir delas."""
    found = []

    def visit(child, _):
        if u.IsWindowVisible(child) and _window_class(child) == "Chrome_RenderWidgetHostHWND":
            found.append(child)
        return True

    proc = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)(visit)
    ctypes.windll.user32.EnumChildWindows(w.HWND(hwnd), proc, 0)
    return found


def _inspect_ui(hwnd=None, title="", flt="", max_depth=6, max_items=80, interactive_only=True):
    h = _find_window(hwnd, title)
    pages = _page_windows(h)
    if not pages:
        return _inspect_one(h, flt, max_depth, max_items, interactive_only)
    # Página primeiro; a moldura (barra de endereço, botões da janela) completa o que sobrar.
    items, seen, truncated, engine = [], set(), False, "uia"
    for target in pages + [h]:
        last = _inspect_one(target, flt, max(12, int(max_depth)), max_items, interactive_only)
        if last.get("engine") != "uia":
            engine = last.get("engine") or "desconhecido"
        truncated = truncated or bool(last.get("truncated"))
        for it in last.get("items") or []:
            key = (it.get("type"), it.get("name"), tuple(it.get("center") or ()))
            if key not in seen:
                seen.add(key)
                items.append(it)
    limit = max(1, min(300, int(max_items)))
    return {"hwnd": h, "count": min(len(items), limit), "truncated": truncated or len(items) > limit,
            "items": items[:limit], "engine": engine}


def _inspect_one(h, flt, max_depth, max_items, interactive_only):
    if os.path.isfile(UIA_HELPER):
        cmd = [
            UIA_HELPER,
            "--hwnd", str(h),
            "--max-depth", str(max(1, min(12, int(max_depth)))),
            "--max-items", str(max(1, min(300, int(max_items)))),
        ]
        if interactive_only:
            cmd.append("--interactive")
        if flt:
            cmd.extend(["--filter", flt])
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=5,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                data = json.loads(proc.stdout)
                data["engine"] = "uia"
                return data
        except Exception as e:
            fb = _inspect_ui_fallback(h, flt=flt, max_items=max_items)
            fb["uia_error"] = str(e)
            return fb
    return _inspect_ui_fallback(h, flt=flt, max_items=max_items)


# ---------- Passos encadeados ----------
def _read_text(want, h):
    """Uma passada: (candidatos visíveis do melhor para o pior, leitura confiável?)."""
    reliable = True
    for interactive in (True, False):
        data = _inspect_ui(hwnd=h, flt=want, max_depth=20, max_items=60, interactive_only=interactive)
        reliable = reliable and data.get("engine") == "uia"
        wx, wy, ww, wh = _window_rect(h)
        ranked = []
        low = want.casefold()
        for it in data.get("items") or []:
            name = str(it.get("name") or "").strip().casefold()
            x, y = it.get("center") or (None, None)
            if low not in name or x is None or not (wx <= x < wx + ww and wy <= y < wy + wh):
                continue
            rank = 0 if name == low else 1 if name.startswith(low) else 2
            ranked.append((rank, y, x, it.get("name")))
        if ranked:
            top = min(r[0] for r in ranked)
            return sorted(r for r in ranked if r[0] == top), reliable
    return [], reliable


def _wanted(text, hwnd, title, timeout_ms):
    want = str(text).strip()
    if not want:
        raise RuntimeError("texto vazio")
    h = _find_window(hwnd, title)
    return want, h, time.monotonic() + max(0, min(30000, int(timeout_ms))) / 1000.0


def _find_text(text, hwnd=None, title="", timeout_ms=3000):
    """Espera o elemento com esse nome aparecer; devolve (janela, candidatos do melhor para o pior)."""
    want, h, deadline = _wanted(text, hwnd, title, timeout_ms)
    while True:
        best, _ = _read_text(want, h)
        if best:
            return h, best
        if time.monotonic() >= deadline:
            raise RuntimeError(f"nada com o nome '{text}' na janela; para ícone sem nome use screenshot e click [x,y]")
        time.sleep(0.15)


def _wait_gone(text, hwnd=None, title="", timeout_ms=8000):
    """Espera o elemento sumir: duas leituras vazias seguidas, ou a janela fechar."""
    want, h, deadline = _wanted(text, hwnd, title, timeout_ms)
    misses = 0
    while True:
        if not u.IsWindow(h):
            return
        best, reliable = _read_text(want, h)
        misses = misses + 1 if reliable and not best else 0
        if misses >= 2:
            return
        if time.monotonic() >= deadline:
            why = "continua na janela" if best else "não deu para ler a janela com segurança"
            raise RuntimeError(f"'{text}': {why}")
        time.sleep(0.15)


def _wait_stable(timeout_ms=8000, hwnd=None, title="", monitor=None, settle_ms=450):
    """Espera a janela (a em foco, se nenhuma for dada) parar de mudar."""
    if hwnd or title:
        hwnd = _find_window(hwnd, title)
    elif monitor is None:
        hwnd = u.GetForegroundWindow()
    deadline = time.perf_counter() + max(100, min(60000, int(timeout_ms))) / 1000.0
    settle = max(100, min(5000, int(settle_ms))) / 1000.0
    ref = _frame_signature(hwnd=hwnd, monitor=monitor)
    since = time.perf_counter()
    while time.perf_counter() - since < settle:
        if time.perf_counter() >= deadline:
            raise RuntimeError("a tela não parou de mudar no prazo")
        time.sleep(0.05)
        cur = _frame_signature(hwnd=hwnd, monitor=monitor)
        if sum(1 for a, b in zip(ref, cur) if abs(a - b) > 16) >= 12:
            ref, since = cur, time.perf_counter()


def _settle(hwnd=None, monitor=None):
    """Antes de capturar: espera curta até a tela assentar; no limite segue sem erro."""
    try:
        _wait_stable(2000, hwnd=hwnd, monitor=monitor, settle_ms=350)
    except Exception:
        pass  # tela animada ou janela fechada: captura mesmo assim


def _check_point(h, x, y, wait_ms=300):
    """Recusa o clique se outra janela estiver por cima do ponto."""
    owners = {u.GetAncestor(h, 2), u.GetAncestor(h, 3)}  # raiz e dona (menus e dropdowns)
    deadline = time.monotonic() + wait_ms / 1000.0
    while True:
        hit = u.WindowFromPoint(w.POINT(int(x), int(y)))
        if hit and (u.GetAncestor(hit, 2) in owners or u.GetAncestor(hit, 3) in owners):
            return
        if time.monotonic() >= deadline:
            over = u.GetAncestor(hit, 2) if hit else None
            name = (_window_title(over) or _window_class(over)) if over else "fora da tela"
            raise RuntimeError(f"clique recusado em {int(x)},{int(y)}: o ponto está em '{name}', não na janela alvo")
        time.sleep(0.03)


def _click_text(text, hwnd=None, title="", nth=None, timeout_ms=3000, button="left", double=False):
    """Clica no elemento pelo nome (botão, aba, link ou ícone com nome), sem precisar de coordenadas."""
    h, best = _find_text(text, hwnd, title, timeout_ms)
    if nth is None and len(best) > 1:
        options = "; ".join(f"{i}: {r[3][:40]} @{r[2]},{r[1]}" for i, r in enumerate(best[:8], 1))
        raise RuntimeError(f"'{text}' é ambíguo, informe nth ({options})")
    index = int(nth or 1)
    if not 1 <= index <= len(best):
        raise RuntimeError(f"nth={index} fora do intervalo 1..{len(best)}")
    _, y, x, _ = best[index - 1]
    _focus_window(h)
    _check_point(h, x, y)
    _mouse_click(x, y, button, double, False)


def _coerce_steps(steps):
    """Aceita a lista de passos também como texto JSON ou um passo solto."""
    try:
        if isinstance(steps, str):
            steps = json.loads(steps)
        if isinstance(steps, dict):
            steps = [steps]
        if isinstance(steps, list):
            steps = [json.loads(s) if isinstance(s, str) else s for s in steps]
    except json.JSONDecodeError as e:
        raise RuntimeError(f"steps não é um JSON válido: {e}")
    if not isinstance(steps, list) or not steps or not all(isinstance(s, dict) for s in steps):
        raise RuntimeError("steps precisa ser uma lista não vazia de passos (objetos)")
    return steps


def _run_step(s):
    if "click_text" in s:
        _click_text(s["click_text"], hwnd=s.get("hwnd"), title=s.get("title", ""), nth=s.get("nth"),
                    timeout_ms=s.get("timeout_ms", 3000), button=s.get("button", "left"),
                    double=s.get("double", False))
    elif "wait_text" in s:
        _find_text(s["wait_text"], hwnd=s.get("hwnd"), title=s.get("title", ""), timeout_ms=s.get("timeout_ms", 8000))
    elif "wait_gone" in s:
        _wait_gone(s["wait_gone"], hwnd=s.get("hwnd"), title=s.get("title", ""), timeout_ms=s.get("timeout_ms", 8000))
    elif "wait_stable" in s:
        _wait_stable(s["wait_stable"], hwnd=s.get("hwnd"), title=s.get("title", ""), monitor=s.get("monitor"),
                     settle_ms=s.get("settle_ms", 450))
    elif "click" in s:
        x, y = s["click"]
        if s.get("hwnd") or s.get("title"):
            _check_point(_find_window(s.get("hwnd"), s.get("title", "")), x, y)
        _mouse_click(x, y, s.get("button", "left"), s.get("double", False), s.get("triple", False))
    elif "move" in s:
        _mouse_move(*s["move"])
    elif "drag" in s:
        x1, y1, x2, y2 = s["drag"]
        _mouse_drag(x1, y1, x2, y2, s.get("button", "left"), s.get("steps", 10))
    elif "scroll" in s:
        _mouse_scroll(s["scroll"], at=s.get("at"), axis=s.get("axis", "y"))
    elif "type" in s:
        _type_text(s["type"], paste=bool(s.get("paste", False)), restore_clipboard=bool(s.get("restore_clipboard", True)))
    elif "key" in s:
        _press_key(s["key"], hold_ms=s.get("hold_ms", 15))
    elif "focus" in s:
        val = s["focus"]
        h = _find_window(hwnd=val) if isinstance(val, int) else _find_window(title=str(val))
        _focus_window(h)
    elif "window" in s:
        ws = s["window"]
        _window_control(
            ws.get("action", "focus"),
            hwnd=ws.get("hwnd"),
            title=ws.get("title", ""),
            x=ws.get("x"),
            y=ws.get("y"),
            width=ws.get("w"),
            height=ws.get("h"),
            topmost=ws.get("topmost"),
        )
    elif "open" in s:
        op = s["open"]
        if isinstance(op, dict):
            _open_target(op["target"], args=op.get("args"), cwd=op.get("cwd"),
                         wait_window=op.get("wait_window", ""), timeout_ms=op.get("timeout_ms", 8000))
        else:
            _open_target(str(op))
    elif "clipboard_set" in s:
        _clipboard_set(str(s["clipboard_set"]))
    elif "wait" in s:
        time.sleep(max(0, min(30000, int(s["wait"]))) / 1000.0)
    elif "wait_change" in s:
        _wait_change(
            timeout_ms=int(s["wait_change"]),
            hwnd=s.get("hwnd"),
            monitor=s.get("monitor"),
            cells=int(s.get("cells", 28)),
            settle_ms=int(s.get("settle_ms", 100)),
        )
    elif "wait_window" in s:
        _wait_window(str(s["wait_window"]), timeout_ms=int(s.get("timeout_ms", 8000)), focus=bool(s.get("focus", True)))
    else:
        raise RuntimeError("passo desconhecido: " + json.dumps(s, ensure_ascii=False))


def _system_info():
    vx, vy, vw, vh = _virtual_rect()
    cx, cy = _cursor_pos()
    fg = u.GetForegroundWindow()
    return {
        "virtual_screen": [vx, vy, vw, vh],
        "monitors": _list_monitors(),
        "cursor": [cx, cy],
        "active_window": _window_info(fg, fg) if fg else None,
        "uia_helper": os.path.isfile(UIA_HELPER),
        "input_struct_size": ctypes.sizeof(INPUT),
    }


def _ui_text(data):
    """Uma linha por elemento: gasta uma fração do JSON completo."""
    items = data.get("items") or []
    if not items:
        return "nenhum elemento legível nesta janela: use screenshot"
    lines = []
    for it in items:
        name = " ".join(str(it.get("name") or "").split())[:80]
        value = " ".join(str(it.get("value") or "").split())[:80]
        center = it.get("center") or ["?", "?"]
        lines.append(f'{it.get("type", "?")} "{name}"' + (f" ={value}" if value and value != name else "")
                     + f" @{center[0]},{center[1]}")
    if data.get("truncated") or len(items) >= data.get("max_items", 10**9):
        lines.append("(lista cortada: use filter ou aumente max_items)")
    return "\n".join(lines)


# ---------- Schema MCP ----------
INSTRUCTIONS = (
    "Cada ida e volta com o modelo é o que mais demora: mande a tarefa inteira num act só (click_text, type, key, "
    "wait_text) e peça ui no mesmo act para conferir, em vez de olhar a tela entre um passo e outro. "
    "Teste que você decidiu fazer e que mexe no mouse ou teclado: avise antes e espere o usuário liberar. "
    "Mouse, teclado e foco são um só no computador. Se o usuário pedir algo que usa esses recursos "
    "enquanto outra tarefa ainda os usa, avise antes e execute uma de cada vez. "
    "Tarefas que não usam mouse, teclado nem foco podem rodar ao mesmo tempo. "
    "Um pedido direto do usuário na interface tem prioridade absoluta: execute na hora e deixe trabalho "
    "longo em segundo plano. Se o pedido já tem um comando salvo (macro list), use macro run. "
    "Caso contrário, se o cliente tiver subagentes, delegue cada pedido de interface a um agente leve "
    "(ex.: Haiku) que executa com act e responde só 'concluído' ou o erro, e você segue ouvindo o próximo pedido. "
    "Sem subagentes, execute direto. "
    "Para fechar abas, não use ctrl+w em sequência por posição: leia as abas pelo nome com inspect_ui e feche "
    "cada uma pelo botão de fechar, conferindo o nome antes; ctrl+w na última aba fecha a janela inteira. "
    "Para ver a tela, use texto primeiro: windows lista as janelas e inspect_ui (com filter) lê botões, campos "
    "e textos com a posição. Só peça screenshot quando o texto não bastar (imagem, desenho, jogo, programa "
    "sem elementos legíveis), de preferência com hwnd ou crop e scale 0.35 a 0.5."
)

STEP_DOC = (
    'Lista ordenada de passos. Exemplos: '
    '{"click_text":"nome do botao, aba, link ou icone","nth":N,"title":"janela","timeout_ms":3000} (preferir a coordenadas) | '
    '{"wait_text":"nome","title":"janela","timeout_ms":8000} (esperar aparecer antes do proximo passo) | '
    '{"wait_gone":"nome","title":"janela","timeout_ms":8000} (esperar sumir) | '
    '{"wait_stable":8000,"settle_ms":450,"title":"janela"} (esperar parar de mudar; padrao janela em foco; '
    'prefira wait_text quando souber o que vai aparecer) | '
    '{"click":[x,y],"button":"left|right|middle","double":bool,"triple":bool,"title":"janela"} '
    '(com title ou hwnd, recusa se outra janela cobrir o ponto) | '
    '{"move":[x,y]} | {"drag":[x1,y1,x2,y2]} | {"scroll":N,"at":[x,y],"axis":"y|x"} | '
    '{"type":"texto","paste":bool} | {"key":"win+shift+s|ctrl+c|alt+tab|enter"} | '
    '{"focus":"titulo|exe" ou hwnd} | {"window":{"action":"minimize|maximize|restore|focus|close|move|topmost","title":"...","hwnd":N,"x":N,"y":N,"w":N,"h":N,"topmost":bool}} | '
    '{"open":"app|url|ms-settings:...|caminho"} | {"clipboard_set":"texto"} | '
    '{"wait_window":"substr","timeout_ms":8000,"focus":true} | {"wait_change":5000} | {"wait":ms}. '
    'Nao termine com wait: antes de shot/ui o act ja espera a tela assentar (ate 2s). Para carregamento de pagina ou app use wait_text.'
)

TOOLS = [
    {
        "name": "screenshot",
        "description": "Captura tela virtual, monitor especifico ou janela (hwnd) em JPEG/PNG em memoria via GDI+ (muito rapido). scale padrao 0.5.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scale": {"type": "number", "description": "0.1 a 1.0 (padrao 0.5)"},
                "quality": {"type": "integer", "description": "Qualidade JPEG 10-100 (padrao 68)"},
                "format": {"type": "string", "enum": ["jpeg", "png"]},
                "monitor": {"type": "integer", "description": "Indice do monitor (0 = principal)"},
                "hwnd": {"type": "integer", "description": "Capturar apenas esta janela"},
                "background": {"type": "boolean", "description": "true = PrintWindow em segundo plano quando hwnd informado"},
                "crop": {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4, "description": "[x0,y0,x1,y1] relativo a origem"},
                "cursor": {"type": "boolean", "description": "Desenha mira no cursor e reporta coordenadas (padrao true)"},
            },
        },
    },
    {
        "name": "windows",
        "description": "Lista janelas visiveis (hwnd, title, exe, pid, rect, state, active). Opcionalmente inclui monitores.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "filter": {"type": "string", "description": "Filtro case-insensitive por titulo ou exe"},
                "include_monitors": {"type": "boolean"},
            },
        },
    },
    {
        "name": "window_control",
        "description": "Controla uma janela: focus, minimize, maximize, restore, close, move, topmost.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["focus", "minimize", "maximize", "restore", "close", "move", "topmost"]},
                "hwnd": {"type": "integer"},
                "title": {"type": "string", "description": "Substring de titulo ou exe"},
                "x": {"type": "integer"},
                "y": {"type": "integer"},
                "w": {"type": "integer"},
                "h": {"type": "integer"},
                "topmost": {"type": "boolean"},
            },
            "required": ["action"],
        },
    },
    {
        "name": "inspect_ui",
        "description": "Ler a tela em texto (preferir a screenshot): botoes, campos e textos da janela, uma linha cada, com @x,y para clicar. Use filter para gastar menos.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "hwnd": {"type": "integer"},
                "title": {"type": "string"},
                "filter": {"type": "string"},
                "max_depth": {"type": "integer"},
                "max_items": {"type": "integer"},
                "interactive_only": {"type": "boolean"},
            },
        },
    },
    {
        "name": "act",
        "description": "Executa varios passos numa unica chamada (baixa latencia) Com shot=true devolve um screenshot ao final. " + STEP_DOC,
        "inputSchema": {
            "type": "object",
            "properties": {
                "steps": {"type": "array", "items": {"type": "object"}},
                "shot": {"type": "boolean", "description": "Padrao false. Use true apenas quando precisar conferir a tela"},
                "ui": {"description": "Devolve em texto os elementos da janela ativa apos os passos: true ou um filtro por nome"},
                "scale": {"type": "number"},
                "quality": {"type": "integer"},
                "monitor": {"type": "integer"},
                "hwnd": {"type": "integer"},
                "crop": {"type": "array", "items": {"type": "integer"}, "minItems": 4, "maxItems": 4},
            },
            "required": ["steps"],
        },
    },
    {
        "name": "open_target",
        "description": "Abre aplicativo, arquivo, pasta, URL ou configuracao do Windows (ex.: ms-settings:display). Pode aguardar e focar a janela.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "target": {"type": "string"},
                "args": {"type": "array", "items": {"type": "string"}},
                "cwd": {"type": "string"},
                "wait_window": {"type": "string"},
                "timeout_ms": {"type": "integer"},
                "shot": {"type": "boolean"},
                "scale": {"type": "number"},
            },
            "required": ["target"],
        },
    },
    {
        "name": "clipboard",
        "description": "Le (get) ou escreve (set) texto Unicode na area de transferencia do Windows.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["get", "set"]},
                "text": {"type": "string"},
            },
        },
    },
    {
        "name": "system_info",
        "description": "Retorna resolucao virtual, monitores, posicao do cursor, janela ativa e status do uia_helper.",
        "inputSchema": {"type": "object", "properties": {}},
    },
    {
        "name": "enqueue",
        "description": "Coloca um pedido de outra ferramenta (ex.: act, macro) na fila e volta na hora com o número do job. A fila executa um pedido depois do outro, em segundo plano. Use job para ver o resultado.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Nome da ferramenta: act, macro, window_control, open_target, clipboard"},
                "arguments": {"type": "object"},
            },
            "required": ["name", "arguments"],
        },
    },
    {
        "name": "job",
        "description": "Mostra o estado e o resultado de um job da fila (na fila, rodando, concluido ou erro). Sem id, lista os jobs recentes.",
        "inputSchema": {"type": "object", "properties": {"id": {"type": "integer"}}},
    },
    {
        "name": "macro",
        "description": "Memoria de comandos: salva uma sequencia de passos do act com um nome (save), executa pelo nome (run), lista (list) ou apaga (delete). Use depois que um pedido ja funcionou, para repetir sem redescobrir a tela. Nao salve senhas em passos type.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["save", "run", "list", "delete"]},
                "name": {"type": "string"},
                "steps": {"type": "array", "items": {"type": "object"}},
                "description": {"type": "string"},
                "shot": {"type": "boolean"},
                "ui": {"description": "Igual ao act: devolve texto da janela apos executar"},
            },
            "required": ["action"],
        },
    },
]

# sem isto o cliente adia as ferramentas e gasta uma ida ao modelo só para carregá-las
for _tool in TOOLS:
    _tool["_meta"] = {"anthropic/alwaysLoad": True}


# Memoria de comandos fica fora do repositorio (pode conter caminhos pessoais).
MACROS_PATH = os.path.join(os.environ.get("LOCALAPPDATA", os.path.expanduser("~")), "windows-desktop-mcp", "macros.json")


def _macros_load():
    try:
        with open(MACROS_PATH, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _macros_save(data):
    os.makedirs(os.path.dirname(MACROS_PATH), exist_ok=True)
    tmp = MACROS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp, MACROS_PATH)


# Mouse, teclado e foco são um só: a trava vale entre processos (vários clientes ao mesmo tempo).
_INPUT_WAIT_MS = 5000


def _call_tool(name, a):
    uses_input = name in ("act", "window_control", "open_target") or (
        name == "clipboard" and (a.get("action") or "").lower() == "set") or (
        name == "macro" and (a.get("action") or "").lower() == "run")
    if not uses_input:
        return _dispatch(name, a)
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = w.HANDLE
    k32.CreateMutexW.argtypes = [ctypes.c_void_p, w.BOOL, w.LPCWSTR]
    k32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    k32.ReleaseMutex.argtypes = k32.CloseHandle.argtypes = [w.HANDLE]
    mutex = k32.CreateMutexW(None, False, "Local\\windows_desktop_input")
    if not mutex:
        raise RuntimeError("não foi possível criar a trava de mouse e teclado")
    try:
        # 0 = livre; 0x80 = o dono anterior morreu sem soltar (também é nosso)
        if k32.WaitForSingleObject(mutex, _INPUT_WAIT_MS) not in (0, 0x80):
            raise RuntimeError("outra tarefa está usando mouse e teclado; avise o usuário e tente depois")
        try:
            return _dispatch(name, a)
        finally:
            k32.ReleaseMutex(mutex)
    finally:
        k32.CloseHandle(mutex)


def _dispatch(name, a):
    with _lock:
        if name == "screenshot":
            img, meta = _shot_blocks(
                scale=a.get("scale", 0.5),
                quality=a.get("quality", 68),
                fmt=a.get("format", "jpeg"),
                monitor=a.get("monitor"),
                hwnd=a.get("hwnd"),
                background=a.get("background", False),
                crop=a.get("crop"),
                cursor=a.get("cursor", True),
            )
            return [img, {"type": "text", "text": meta}]
        if name == "windows":
            res = {"windows": _list_windows(a.get("filter", ""))}
            if a.get("include_monitors"):
                res["monitors"] = _list_monitors()
            return [{"type": "text", "text": json.dumps(res, ensure_ascii=False)}]
        if name == "window_control":
            msg = _window_control(
                a["action"],
                hwnd=a.get("hwnd"),
                title=a.get("title", ""),
                x=a.get("x"),
                y=a.get("y"),
                width=a.get("w"),
                height=a.get("h"),
                topmost=a.get("topmost"),
            )
            return [{"type": "text", "text": msg}]
        if name == "inspect_ui":
            data = _inspect_ui(
                hwnd=a.get("hwnd"),
                title=a.get("title", ""),
                flt=a.get("filter", ""),
                max_depth=a.get("max_depth", 6),
                max_items=a.get("max_items", 80),
                interactive_only=a.get("interactive_only", True),
            )
            if a.get("format") == "json":
                return [{"type": "text", "text": json.dumps(data, ensure_ascii=False)}]
            return [{"type": "text", "text": _ui_text(data)}]
        if name == "act":
            t0 = time.perf_counter()
            steps = _coerce_steps(a.get("steps"))
            for i, s in enumerate(steps, 1):
                try:
                    _run_step(s)
                except Exception as e:
                    raise RuntimeError(f"passo {i} ({next(iter(s), '?')}): {e}")
            if a.get("shot", False) or a.get("ui"):
                _settle(a.get("hwnd"), a.get("monitor"))
            dt_ms = (time.perf_counter() - t0) * 1000.0
            summary = f"{len(steps)} passo(s) em {dt_ms:.0f}ms"
            if a.get("shot", False):
                img, meta = _shot_blocks(
                    scale=a.get("scale", 0.5),
                    quality=a.get("quality", 68),
                    monitor=a.get("monitor"),
                    hwnd=a.get("hwnd"),
                    crop=a.get("crop"),
                )
                return [img, {"type": "text", "text": f"{summary} | {meta}"}]
            ui = a.get("ui")
            if ui:
                data = _inspect_ui(hwnd=a.get("hwnd"), flt=ui if isinstance(ui, str) else "", max_depth=20)
                return [{"type": "text", "text": f"ok ({summary})\n{_ui_text(data)}"}]
            return [{"type": "text", "text": f"ok ({summary})"}]
        if name == "open_target":
            msg = _open_target(
                a["target"],
                args=a.get("args"),
                cwd=a.get("cwd"),
                wait_window=a.get("wait_window", ""),
                timeout_ms=a.get("timeout_ms", 8000),
            )
            if a.get("shot", False):
                img, meta = _shot_blocks(scale=a.get("scale", 0.5))
                return [img, {"type": "text", "text": f"{msg} | {meta}"}]
            return [{"type": "text", "text": msg}]
        if name == "clipboard":
            act = (a.get("action") or "get").lower()
            if act == "set":
                _clipboard_set(a.get("text", ""))
                return [{"type": "text", "text": f"ok ({len(a.get('text', ''))} chars)"}]
            return [{"type": "text", "text": _clipboard_get()}]
        if name == "system_info":
            return [{"type": "text", "text": json.dumps(_system_info(), ensure_ascii=False)}]
        if name == "enqueue":
            tool = a.get("name", "")
            if tool not in ("act", "macro", "window_control", "open_target", "clipboard"):
                raise RuntimeError("enqueue aceita só act, macro, window_control, open_target ou clipboard")
            jid = _enqueue(tool, a.get("arguments") or {})
            return [{"type": "text", "text": f"job {jid} na fila ({tool}); use job com id {jid} para ver o resultado"}]
        if name == "job":
            with _job_lock:
                if a.get("id") is not None:
                    st = _job_state.get(int(a["id"]))
                    if st is None:
                        raise RuntimeError(f"job {a['id']} não existe")
                    return [{"type": "text", "text": json.dumps(st, ensure_ascii=False)}]
                recent = {k: {"name": v["name"], "status": v["status"]} for k, v in sorted(_job_state.items())[-20:]}
            return [{"type": "text", "text": json.dumps(recent, ensure_ascii=False)}]
        if name == "macro":
            act_name = (a.get("action") or "").lower()
            key = (a.get("name") or "").strip()
            data = _macros_load()
            if act_name == "list":
                lines = [f"{k}: {v.get('description', '')} ({len(v.get('steps', []))} passos)" for k, v in sorted(data.items())]
                return [{"type": "text", "text": "\n".join(lines) or "nenhum comando salvo"}]
            if not key:
                raise RuntimeError("informe o nome do comando")
            if act_name == "save":
                steps = _coerce_steps(a.get("steps"))
                data[key] = {"description": a.get("description", ""), "steps": steps}
                _macros_save(data)
                return [{"type": "text", "text": f"comando '{key}' salvo ({len(steps)} passos)"}]
            if act_name == "delete":
                if data.pop(key, None) is None:
                    return [{"type": "text", "text": f"'{key}' não existe"}]
                _macros_save(data)
                return [{"type": "text", "text": f"comando '{key}' apagado"}]
            if act_name == "run":
                if key not in data:
                    raise RuntimeError(f"comando '{key}' não existe; use list para ver os salvos")
                return _dispatch("act", {"steps": data[key]["steps"], "shot": a.get("shot", False),
                                         "ui": a.get("ui"), "hwnd": a.get("hwnd")})
            raise RuntimeError("action precisa ser save, run, list ou delete")
        raise RuntimeError(f"ferramenta desconhecida: {name}")


def _selftest(save_shot=None):
    assert ctypes.sizeof(INPUT) == 40, f"INPUT sizeof esperado 40, obtido {ctypes.sizeof(INPUT)}"
    info = _system_info()
    wins = _list_windows()
    raw, mime, meta, stats = _capture_bytes(scale=0.5, quality=68, fmt="jpeg", cursor=True)
    assert raw[:3] == b"\xff\xd8\xff", "cabecalho JPEG invalido"
    if save_shot:
        os.makedirs(os.path.dirname(os.path.abspath(save_shot)), exist_ok=True)
        with open(save_shot, "wb") as f:
            f.write(raw)
    ui_res = None
    if info.get("active_window"):
        ui_res = _inspect_ui(hwnd=info["active_window"]["hwnd"], max_depth=4, max_items=15)
    clip_ok = True
    clip_len = 0
    clip_err = None
    try:
        clip_len = len(_clipboard_get())
    except Exception as e:
        clip_ok = False
        clip_err = str(e)
    report = {
        "ok": True,
        "input_struct_size": ctypes.sizeof(INPUT),
        "virtual_screen": info["virtual_screen"],
        "monitors_count": len(info["monitors"]),
        "windows_count": len(wins),
        "active_window": info["active_window"],
        "screenshot": {"mime": mime, "meta": meta, "stats": stats, "saved": save_shot},
        "uia_helper": info["uia_helper"],
        "inspect_ui_sample": {
            "engine": ui_res.get("engine") if ui_res else None,
            "count": ui_res.get("count") if ui_res else 0,
            "error": ui_res.get("uia_error") if ui_res else None,
        },
        "clipboard_get": {"ok": clip_ok, "len": clip_len, "error": clip_err},
        "tools_count": len(TOOLS),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))


_jobs = queue.Queue()
_job_state = {}
_job_seq = [0]
_job_lock = threading.Lock()


def _job_worker():
    # Executa os pedidos enfileirados um depois do outro, sem bloquear o recebimento de novos.
    while True:
        jid, name, args = _jobs.get()
        with _job_lock:
            _job_state[jid]["status"] = "rodando"
        try:
            blocks = _call_tool(name, args)
            text = "\n".join(b.get("text", "[imagem]") for b in blocks if isinstance(b, dict))
            with _job_lock:
                _job_state[jid].update(status="concluido", result=text[:4000])
        except Exception as e:
            with _job_lock:
                _job_state[jid].update(status="erro", result=str(e)[:4000])
        finally:
            _jobs.task_done()


def _enqueue(name, args):
    with _job_lock:
        _job_seq[0] += 1
        jid = _job_seq[0]
        _job_state[jid] = {"name": name, "status": "na fila", "result": ""}
    _jobs.put((jid, name, args))
    return jid


def main():
    threading.Thread(target=_job_worker, daemon=True).start()
    if "--selftest" in sys.argv:
        save_path = None
        if "--save-shot" in sys.argv:
            idx = sys.argv.index("--save-shot")
            if idx + 1 < len(sys.argv):
                save_path = sys.argv[idx + 1]
        _selftest(save_shot=save_path)
        return

    for line in sys.stdin:
        line = line.strip()
        if not line:
            continue
        try:
            m = json.loads(line)
        except ValueError:
            continue
        mid = m.get("id")
        method = m.get("method", "")
        if mid is None:
            continue
        try:
            if method == "initialize":
                res = {
                    "protocolVersion": (m.get("params") or {}).get("protocolVersion", "2024-11-05"),
                    "capabilities": {"tools": {}},
                    "instructions": INSTRUCTIONS,
                    "serverInfo": {"name": "windows_desktop", "version": "1.0.0"},
                }
            elif method == "tools/list":
                res = {"tools": TOOLS}
            elif method == "tools/call":
                params = m.get("params") or {}
                try:
                    res = {"content": _call_tool(params["name"], params.get("arguments") or {})}
                except Exception as e:
                    res = {"content": [{"type": "text", "text": f"erro: {e}"}], "isError": True}
            elif method == "ping":
                res = {}
            else:
                sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32601, "message": method}}) + "\n")
                sys.stdout.flush()
                continue
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "result": res}, ensure_ascii=False) + "\n")
            sys.stdout.flush()
        except Exception as e:
            sys.stdout.write(json.dumps({"jsonrpc": "2.0", "id": mid, "error": {"code": -32603, "message": str(e)}}, ensure_ascii=False) + "\n")
            sys.stdout.flush()


if __name__ == "__main__":
    main()
