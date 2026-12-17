"""Freefall-derived Windows SendInput batch injector: Unicode typing, 120Hz human cursor glide & fast clicks."""

from __future__ import annotations

import ctypes
import math
import os
import sys
import time
from contextlib import contextmanager
from ctypes import wintypes
from typing import Callable, Iterator

INPUT_MOUSE = 0
INPUT_KEYBOARD = 1

MOUSEEVENTF_MOVE = 0x0001
MOUSEEVENTF_LEFTDOWN = 0x0002
MOUSEEVENTF_LEFTUP = 0x0004
MOUSEEVENTF_RIGHTDOWN = 0x0008
MOUSEEVENTF_RIGHTUP = 0x0010
MOUSEEVENTF_MIDDLEDOWN = 0x0020
MOUSEEVENTF_MIDDLEUP = 0x0040
MOUSEEVENTF_VIRTUALDESK = 0x4000
MOUSEEVENTF_ABSOLUTE = 0x8000

SM_XVIRTUALSCREEN = 76
SM_YVIRTUALSCREEN = 77
SM_CXVIRTUALSCREEN = 78
SM_CYVIRTUALSCREEN = 79

KEYEVENTF_KEYUP = 0x0002
KEYEVENTF_UNICODE = 0x0004
VK_RETURN = 0x0D
VK_TAB = 0x09

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
TOKEN_QUERY = 0x0008
TOKEN_INTEGRITY_LEVEL = 25
TOKEN_UIACCESS = 26
ERROR_ACCESS_DENIED = 5

ULONG_PTR = ctypes.c_size_t

_BUTTON_FLAGS = {
    "left": (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP),
    "right": (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP),
    "middle": (MOUSEEVENTF_MIDDLEDOWN, MOUSEEVENTF_MIDDLEUP),
}


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class HARDWAREINPUT(ctypes.Structure):
    _fields_ = [
        ("uMsg", wintypes.DWORD),
        ("wParamL", wintypes.WORD),
        ("wParamH", wintypes.WORD),
    ]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT), ("hi", HARDWAREINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


class _SID_AND_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("Sid", ctypes.c_void_p), ("Attributes", wintypes.DWORD)]


class _TOKEN_MANDATORY_LABEL(ctypes.Structure):
    _fields_ = [("Label", _SID_AND_ATTRIBUTES)]


if sys.platform == "win32":
    _user32 = ctypes.WinDLL("user32", use_last_error=True)
    _user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(INPUT), ctypes.c_int]
    _user32.SendInput.restype = wintypes.UINT
    _user32.MapVirtualKeyW.argtypes = [wintypes.UINT, wintypes.UINT]
    _user32.MapVirtualKeyW.restype = wintypes.UINT
    _user32.GetForegroundWindow.argtypes = []
    _user32.GetForegroundWindow.restype = wintypes.HWND
    _user32.WindowFromPoint.argtypes = [wintypes.POINT]
    _user32.WindowFromPoint.restype = wintypes.HWND
    _user32.GetCursorPos.argtypes = [ctypes.POINTER(wintypes.POINT)]
    _user32.GetCursorPos.restype = wintypes.BOOL
    _user32.GetSystemMetrics.argtypes = [ctypes.c_int]
    _user32.GetSystemMetrics.restype = ctypes.c_int
    _user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    _user32.GetWindowThreadProcessId.restype = wintypes.DWORD

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.GetCurrentProcess.argtypes = []
    _kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _advapi32.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
    _advapi32.OpenProcessToken.restype = wintypes.BOOL
    _advapi32.GetTokenInformation.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(wintypes.DWORD),
    ]
    _advapi32.GetTokenInformation.restype = wintypes.BOOL
    _advapi32.GetSidSubAuthorityCount.argtypes = [ctypes.c_void_p]
    _advapi32.GetSidSubAuthorityCount.restype = ctypes.POINTER(ctypes.c_ubyte)
    _advapi32.GetSidSubAuthority.argtypes = [ctypes.c_void_p, wintypes.DWORD]
    _advapi32.GetSidSubAuthority.restype = ctypes.POINTER(wintypes.DWORD)

    try:
        _winmm = ctypes.WinDLL("winmm", use_last_error=False)
        _winmm.timeBeginPeriod.argtypes = [wintypes.UINT]
        _winmm.timeBeginPeriod.restype = wintypes.UINT
        _winmm.timeEndPeriod.argtypes = [wintypes.UINT]
        _winmm.timeEndPeriod.restype = wintypes.UINT
    except OSError:
        _winmm = None

    _SCAN_RETURN = int(_user32.MapVirtualKeyW(VK_RETURN, 0)) & 0xFF
    _SCAN_TAB = int(_user32.MapVirtualKeyW(VK_TAB, 0)) & 0xFF
else:  # pragma: no cover
    _user32 = _kernel32 = _advapi32 = _winmm = None
    _SCAN_RETURN = 0
    _SCAN_TAB = 0


def _mouse_input(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_MOUSE
    inp.mi = MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, 0)
    return inp


def _key_input(vk: int = 0, scan: int = 0, flags: int = 0) -> INPUT:
    inp = INPUT()
    inp.type = INPUT_KEYBOARD
    inp.ki = KEYBDINPUT(vk, scan, flags, 0, 0)
    return inp


@contextmanager
def _high_res_timer() -> Iterator[None]:
    """Request 1ms Windows scheduler resolution during smooth cursor glides."""
    if _winmm is None:
        yield
        return
    _winmm.timeBeginPeriod(1)
    try:
        yield
    finally:
        _winmm.timeEndPeriod(1)


def _send_inputs(inputs: list[INPUT]) -> int:
    if not inputs:
        return 0
    array = (INPUT * len(inputs))(*inputs)
    sent = int(_user32.SendInput(len(inputs), array, ctypes.sizeof(INPUT)))
    if sent != len(inputs):
        err = ctypes.get_last_error()
        raise OSError(
            err or 1,
            f"SendInput failed ({sent}/{len(inputs)} events); target may be elevated (UIPI)",
        )
    return sent


def _normalize_absolute(x: float, y: float, left: int, top: int, width: int, height: int) -> tuple[int, int]:
    def axis(val: float, origin: int, span: int) -> int:
        if span <= 1:
            return 0
        scaled = round((val - origin) * 65535 / (span - 1))
        return max(0, min(65535, int(scaled)))

    return axis(x, left, width), axis(y, top, height)


def minimum_jerk_points(
    x0: int,
    y0: int,
    x1: int,
    y1: int,
    steps: int,
) -> list[tuple[int, int]]:
    """Generate human-like minimum-jerk (10t^3 - 15t^4 + 6t^5) trajectory points."""
    if steps <= 1 or (x0 == x1 and y0 == y1):
        return [(int(x1), int(y1))]
    pts: list[tuple[int, int]] = []
    dx = x1 - x0
    dy = y1 - y0
    for i in range(1, steps + 1):
        t = i / steps
        s = (10.0 * t**3) - (15.0 * t**4) + (6.0 * t**5)
        pts.append((round(x0 + dx * s), round(y0 + dy * s)))
    pts[-1] = (int(x1), int(y1))
    return pts


def smooth_move_mouse(
    x: int,
    y: int,
    *,
    duration: float | None = None,
    checkpoint_cb: Callable[[], None] | None = None,
) -> tuple[int, int]:
    """Glide cursor smoothly at ~120Hz via SendInput without 15.6ms Windows timer stutter."""
    if sys.platform != "win32" or _user32 is None:
        return int(x), int(y)

    pt = wintypes.POINT()
    if _user32.GetCursorPos(ctypes.byref(pt)):
        cx, cy = int(pt.x), int(pt.y)
    else:
        cx, cy = int(x), int(y)

    left = int(_user32.GetSystemMetrics(SM_XVIRTUALSCREEN))
    top = int(_user32.GetSystemMetrics(SM_YVIRTUALSCREEN))
    width = int(_user32.GetSystemMetrics(SM_CXVIRTUALSCREEN))
    height = int(_user32.GetSystemMetrics(SM_CYVIRTUALSCREEN))

    dist = math.hypot(x - cx, y - cy)
    if duration is None:
        duration = 0.0 if dist < 3 else max(0.06, min(0.20, 0.055 + (dist / 2400.0) * 0.145))

    steps = 1 if duration <= 0.0 else max(6, min(28, round(duration * 120)))
    points = minimum_jerk_points(cx, cy, x, y, steps)
    step_dt = duration / len(points) if duration > 0 else 0.0

    move_flags = MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK
    with _high_res_timer():
        t_start = time.perf_counter()
        for idx, (px, py) in enumerate(points, 1):
            if checkpoint_cb is not None:
                checkpoint_cb()
            nx, ny = _normalize_absolute(px, py, left, top, width, height)
            _send_inputs([_mouse_input(move_flags, nx, ny)])
            if step_dt > 0 and idx < len(points):
                target_t = t_start + idx * step_dt
                rem = target_t - time.perf_counter()
                if rem > 0.001:
                    time.sleep(rem)
    return int(x), int(y)


def fast_click_mouse(
    x: int,
    y: int,
    *,
    button: str = "left",
    clicks: int = 1,
    smooth: bool = True,
    hover_settle_s: float = 0.015,
    checkpoint_cb: Callable[[], None] | None = None,
) -> tuple[int, int]:
    """Smoothly glide (optional), settle 15ms for hover, and click via SendInput."""
    if button not in _BUTTON_FLAGS:
        raise ValueError(f"Unsupported button {button!r}")
    if clicks < 1:
        smooth_move_mouse(x, y, checkpoint_cb=checkpoint_cb)
        return int(x), int(y)

    check_foreground_uipi(window_at_point(x, y))
    if smooth:
        smooth_move_mouse(x, y, checkpoint_cb=checkpoint_cb)
        if hover_settle_s > 0:
            time.sleep(hover_settle_s)
    else:
        smooth_move_mouse(x, y, duration=0.0, checkpoint_cb=checkpoint_cb)

    down_flag, up_flag = _BUTTON_FLAGS[button]
    for i in range(clicks):
        if checkpoint_cb is not None:
            checkpoint_cb()
        _send_inputs([_mouse_input(down_flag), _mouse_input(up_flag)])
        if i < clicks - 1:
            time.sleep(0.035)
    return int(x), int(y)


def _token_integrity_and_uiaccess(process_handle: int) -> tuple[int | None, bool]:
    token = wintypes.HANDLE()
    if not _advapi32.OpenProcessToken(process_handle, TOKEN_QUERY, ctypes.byref(token)):
        return None, False
    try:
        needed = wintypes.DWORD(0)
        _advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(needed))
        if needed.value == 0:
            return None, False
        buf = (ctypes.c_ubyte * needed.value)()
        if not _advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, buf, needed.value, ctypes.byref(needed)):
            return None, False
        tml = ctypes.cast(buf, ctypes.POINTER(_TOKEN_MANDATORY_LABEL)).contents
        cnt_ptr = _advapi32.GetSidSubAuthorityCount(tml.Label.Sid)
        if not cnt_ptr or cnt_ptr.contents.value == 0:
            return None, False
        rid_ptr = _advapi32.GetSidSubAuthority(tml.Label.Sid, cnt_ptr.contents.value - 1)
        il = int(rid_ptr.contents.value)

        ui_val = wintypes.DWORD(0)
        ui_needed = wintypes.DWORD(0)
        ui_ok = _advapi32.GetTokenInformation(
            token, TOKEN_UIACCESS, ctypes.byref(ui_val), ctypes.sizeof(ui_val), ctypes.byref(ui_needed)
        )
        return il, bool(ui_ok and ui_val.value)
    finally:
        _kernel32.CloseHandle(token)


def window_at_point(x: int, y: int) -> int | None:
    if sys.platform != "win32" or _user32 is None:
        return None
    hwnd = int(_user32.WindowFromPoint(wintypes.POINT(int(x), int(y))) or 0)
    return hwnd or None


def check_foreground_uipi(hwnd: int | None = None) -> None:
    """Raise PermissionError if target window runs at higher integrity (UIPI-blocked)."""
    if sys.platform != "win32" or _user32 is None:
        return
    target = int(hwnd if hwnd is not None else (_user32.GetForegroundWindow() or 0))
    if not target:
        return
    pid = wintypes.DWORD(0)
    _user32.GetWindowThreadProcessId(target, ctypes.byref(pid))
    if not pid.value or pid.value == os.getpid():
        return

    src_il, src_uiaccess = _token_integrity_and_uiaccess(_kernel32.GetCurrentProcess())
    if src_il is None or src_uiaccess:
        return

    h_proc = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h_proc:
        if ctypes.get_last_error() == ERROR_ACCESS_DENIED:
            raise PermissionError(
                "Target window is elevated/protected (UIPI denied access); run AI Controller elevated."
            )
        return
    try:
        dst_il, _ = _token_integrity_and_uiaccess(h_proc)
        if dst_il is None:
            if ctypes.get_last_error() == ERROR_ACCESS_DENIED:
                raise PermissionError(
                    "Target window is elevated/protected (UIPI token denied); run AI Controller elevated."
                )
            return
        if src_il < dst_il:
            raise PermissionError(
                f"Target window runs at higher integrity level ({dst_il:#x} > {src_il:#x}); "
                "SendInput would be dropped by Windows UIPI."
            )
    finally:
        _kernel32.CloseHandle(h_proc)


def build_unicode_chunks(
    text: str,
    *,
    press_enter: bool = False,
    chunk_chars: int = 64,
) -> list[list[INPUT]]:
    """Build SendInput batches without ever splitting a character or surrogate pair."""
    normalized = text.replace("\r\n", "\n")
    chunks: list[list[INPUT]] = []
    current: list[INPUT] = []
    char_count = 0

    def flush() -> None:
        nonlocal current, char_count
        if current:
            chunks.append(current)
            current = []
            char_count = 0

    for ch in normalized:
        if ch in ("\n", "\r"):
            current.append(_key_input(vk=VK_RETURN, scan=_SCAN_RETURN))
            current.append(_key_input(vk=VK_RETURN, scan=_SCAN_RETURN, flags=KEYEVENTF_KEYUP))
        elif ch == "\t":
            current.append(_key_input(vk=VK_TAB, scan=_SCAN_TAB))
            current.append(_key_input(vk=VK_TAB, scan=_SCAN_TAB, flags=KEYEVENTF_KEYUP))
        else:
            units = ch.encode("utf-16-le")
            for i in range(0, len(units), 2):
                code_unit = units[i] | (units[i + 1] << 8)
                current.append(_key_input(scan=code_unit, flags=KEYEVENTF_UNICODE))
                current.append(_key_input(scan=code_unit, flags=KEYEVENTF_UNICODE | KEYEVENTF_KEYUP))
        char_count += 1
        if chunk_chars > 0 and char_count >= chunk_chars:
            flush()

    if press_enter:
        current.append(_key_input(vk=VK_RETURN, scan=_SCAN_RETURN))
        current.append(_key_input(vk=VK_RETURN, scan=_SCAN_RETURN, flags=KEYEVENTF_KEYUP))
    flush()
    return chunks


def build_unicode_inputs(text: str, *, press_enter: bool = False) -> list[INPUT]:
    """Return a flat list of SendInput events for ASCII, Unicode, newline, and tab."""
    flat: list[INPUT] = []
    for chunk in build_unicode_chunks(text, press_enter=press_enter, chunk_chars=0):
        flat.extend(chunk)
    return flat


def fast_type_unicode(text: str, *, press_enter: bool = False, chunk_chars: int = 64) -> int:
    """Inject text via chunked Win32 SendInput after UIPI check. Returns total events sent."""
    chunks = build_unicode_chunks(text, press_enter=press_enter, chunk_chars=chunk_chars)
    if not chunks:
        return 0
    check_foreground_uipi()
    total_sent = 0
    for idx, chunk in enumerate(chunks):
        total_sent += _send_inputs(chunk)
        if idx < len(chunks) - 1:
            time.sleep(0.002)
    time.sleep(0.004)
    return total_sent
