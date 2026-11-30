"""Read window images on Windows."""

import ctypes
from ctypes import wintypes
import sys

from PIL import Image, ImageGrab

from .fixture_layout import HUNT_WINDOW_TITLE, WINDOW_TITLE


def _find_test_window(user32, widget_id: int | None) -> int:
    if widget_id is None:
        user32.FindWindowW.argtypes = (wintypes.LPCWSTR, wintypes.LPCWSTR)
        user32.FindWindowW.restype = wintypes.HWND
        window = user32.FindWindowW("TkTopLevel", WINDOW_TITLE)
    else:
        # Keep each instance bound to its own window even when two fixtures are open.
        user32.GetAncestor.argtypes = (wintypes.HWND, wintypes.UINT)
        user32.GetAncestor.restype = wintypes.HWND
        user32.GetWindowTextW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
        window = user32.GetAncestor(widget_id, 2)  # GA_ROOT
        titles = (WINDOW_TITLE, HUNT_WINDOW_TITLE)
        title = ctypes.create_unicode_buffer(max(map(len, titles)) + 2)
        if not window or not user32.GetWindowTextW(window, title, len(title)) or title.value not in titles:
            raise RuntimeError("操作中のローカルテスト画面を特定できませんでした。")

    if not window:
        raise RuntimeError("ローカルテスト画面を起動してください。")
    return window


def capture_test_window(*, widget_id: int | None = None) -> Image.Image:
    if sys.platform != "win32":
        raise RuntimeError("ライブ取得にはWindowsが必要です。")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.IsIconic.argtypes = (wintypes.HWND,)
    user32.IsIconic.restype = wintypes.BOOL
    user32.IsWindowEnabled.argtypes = (wintypes.HWND,)
    user32.IsWindowEnabled.restype = wintypes.BOOL

    window = _find_test_window(user32, widget_id)
    if user32.IsIconic(window):
        raise RuntimeError("ローカルテスト画面の最小化を解除してください。")
    if not user32.IsWindowEnabled(window):
        raise RuntimeError("ローカルテスト画面の確認ダイアログを閉じてください。")

    return ImageGrab.grab(window=window)


def require_test_window_focus(widget_id: int) -> None:
    if sys.platform != "win32":
        raise RuntimeError("自動移動にはWindowsが必要です。")

    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.argtypes = ()
    user32.GetForegroundWindow.restype = wintypes.HWND

    if _find_test_window(user32, widget_id) != user32.GetForegroundWindow():
        raise RuntimeError("テスト画面がフォーカスを失いました。")
