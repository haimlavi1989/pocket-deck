import ctypes
import logging
import time
from typing import Any, cast

from pocket_deck.state import LanguageState

logger = logging.getLogger(__name__)

WM_INPUTLANGCHANGEREQUEST = 0x0050
LOCALE_SISO639LANGNAME = 0x0059


class _RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long),
        ("top", ctypes.c_long),
        ("right", ctypes.c_long),
        ("bottom", ctypes.c_long),
    ]


class _GUITHREADINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", ctypes.c_ulong),
        ("flags", ctypes.c_ulong),
        ("hwndActive", ctypes.c_void_p),
        ("hwndFocus", ctypes.c_void_p),
        ("hwndCapture", ctypes.c_void_p),
        ("hwndMenuOwner", ctypes.c_void_p),
        ("hwndMoveSize", ctypes.c_void_p),
        ("hwndCaret", ctypes.c_void_p),
        ("rcCaret", _RECT),
    ]


def _configure_win32_lang_signatures() -> tuple[Any, Any]:
    dll_loader: Any = cast(Any, ctypes).windll
    user32: Any = dll_loader.user32
    kernel32: Any = dll_loader.kernel32

    user32.GetForegroundWindow.argtypes = []
    user32.GetForegroundWindow.restype = ctypes.c_void_p

    user32.GetWindowThreadProcessId.argtypes = [
        ctypes.c_void_p,
        ctypes.POINTER(ctypes.c_ulong),
    ]
    user32.GetWindowThreadProcessId.restype = ctypes.c_ulong

    user32.GetKeyboardLayout.argtypes = [ctypes.c_ulong]
    user32.GetKeyboardLayout.restype = ctypes.c_void_p

    user32.GetKeyboardLayoutList.argtypes = [
        ctypes.c_int,
        ctypes.POINTER(ctypes.c_void_p),
    ]
    user32.GetKeyboardLayoutList.restype = ctypes.c_int

    user32.GetGUIThreadInfo.argtypes = [
        ctypes.c_ulong,
        ctypes.POINTER(_GUITHREADINFO),
    ]
    user32.GetGUIThreadInfo.restype = ctypes.c_int

    user32.PostMessageW.argtypes = [
        ctypes.c_void_p,
        ctypes.c_uint,
        ctypes.c_size_t,
        ctypes.c_void_p,
    ]
    user32.PostMessageW.restype = ctypes.c_int

    kernel32.GetLocaleInfoW.argtypes = [
        ctypes.c_ulong,
        ctypes.c_ulong,
        ctypes.c_wchar_p,
        ctypes.c_int,
    ]
    kernel32.GetLocaleInfoW.restype = ctypes.c_int

    return user32, kernel32


def _lang_id_to_iso(lang_id: int) -> str:
    _, kernel32 = _configure_win32_lang_signatures()
    buf = ctypes.create_unicode_buffer(16)
    length = int(kernel32.GetLocaleInfoW(lang_id & 0xFFFF, LOCALE_SISO639LANGNAME, buf, 16))
    code = str(buf.value).strip().upper() if length > 0 else ""
    return code if code else f"{lang_id & 0xFFFF:04X}"


class WindowsLanguageBackend:
    """Windows 64-bit HKL keyboard layout inspector and switcher."""

    def _get_win_layouts(self) -> tuple[list[tuple[int, str]], int, int]:
        user32, _ = _configure_win32_lang_signatures()
        fg_hwnd = int(user32.GetForegroundWindow() or 0)
        thread_id = int(user32.GetWindowThreadProcessId(fg_hwnd, None)) if fg_hwnd else 0
        active_hkl = int(user32.GetKeyboardLayout(thread_id) or 0)

        count = int(user32.GetKeyboardLayoutList(0, None))
        if count <= 0:
            return [(active_hkl, _lang_id_to_iso(active_hkl))], active_hkl, fg_hwnd

        arr_type = ctypes.c_void_p * count
        hkls = arr_type()
        user32.GetKeyboardLayoutList(count, hkls)

        layouts: list[tuple[int, str]] = []
        seen_codes: set[str] = set()
        for raw_hkl in hkls:
            if raw_hkl is None:
                continue
            hkl_val = int(raw_hkl)
            code = _lang_id_to_iso(hkl_val)
            if code not in seen_codes:
                seen_codes.add(code)
                layouts.append((hkl_val, code))

        if not layouts:
            layouts.append((active_hkl, _lang_id_to_iso(active_hkl)))
        return layouts, active_hkl, fg_hwnd

    def _post_win_layout(self, fg_hwnd: int, target_hkl: int) -> None:
        user32, _ = _configure_win32_lang_signatures()
        targets: list[int] = []

        if fg_hwnd:
            thread_id = int(user32.GetWindowThreadProcessId(fg_hwnd, None))
            info = _GUITHREADINFO(cbSize=ctypes.sizeof(_GUITHREADINFO))
            if user32.GetGUIThreadInfo(thread_id, ctypes.byref(info)):
                focus_hwnd = int(info.hwndFocus or info.hwndActive or 0)
                if focus_hwnd:
                    targets.append(focus_hwnd)
            if fg_hwnd not in targets:
                targets.append(fg_hwnd)

        for hwnd in targets:
            user32.PostMessageW(hwnd, WM_INPUTLANGCHANGEREQUEST, 0, target_hkl)

        if targets:
            time.sleep(0.04)

    def get_state(self) -> LanguageState:
        try:
            layouts, active_hkl, _ = self._get_win_layouts()
            current_code = _lang_id_to_iso(active_hkl)
            codes = [code for _, code in layouts]
            if current_code not in codes:
                codes.insert(0, current_code)
            return LanguageState(supported=True, current=current_code, layouts=codes)
        except Exception:
            logger.debug("Failed reading Windows keyboard layouts", exc_info=True)
            return LanguageState(supported=True)

    def cycle_language(self) -> LanguageState:
        try:
            layouts, active_hkl, fg_hwnd = self._get_win_layouts()
            if len(layouts) <= 1:
                return self.get_state()

            current_code = _lang_id_to_iso(active_hkl)
            codes = [code for _, code in layouts]
            idx = codes.index(current_code) if current_code in codes else 0
            next_hkl, next_code = layouts[(idx + 1) % len(layouts)]
            self._post_win_layout(fg_hwnd, next_hkl)
            return LanguageState(supported=True, current=next_code, layouts=codes)
        except Exception:
            logger.warning("Failed cycling Windows keyboard layout", exc_info=True)
            return self.get_state()

    def set_language(self, target_code: str) -> LanguageState:
        wanted = target_code.strip().upper()
        if not wanted:
            return self.get_state()

        try:
            layouts, active_hkl, fg_hwnd = self._get_win_layouts()
            codes = [code for _, code in layouts]
            if _lang_id_to_iso(active_hkl) == wanted:
                return LanguageState(supported=True, current=wanted, layouts=codes)

            for hkl_val, code in layouts:
                if code == wanted:
                    self._post_win_layout(fg_hwnd, hkl_val)
                    return LanguageState(supported=True, current=wanted, layouts=codes)
            return LanguageState(
                supported=True,
                current=_lang_id_to_iso(active_hkl),
                layouts=codes,
            )
        except Exception:
            logger.warning("Failed setting Windows keyboard layout to %s", wanted, exc_info=True)
            return self.get_state()
