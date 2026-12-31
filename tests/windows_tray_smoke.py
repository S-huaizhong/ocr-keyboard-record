"""Isolated Win32 popup menu test. Does not add a tray icon or launch the app."""
import ctypes
from ctypes import wintypes as wt
import queue
import threading

import screen_search as s


def main():
    app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
    app.event_queue = queue.Queue()
    tray = s.NativeTray("test", app._on_tray_click, app._build_tray_menu_spec(),
                        app._on_tray_quit)
    user = s._user32
    user.SendMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
    user.SendMessageW.restype = ctypes.c_ssize_t
    if not tray._register_class():
        raise ctypes.WinError()
    hwnd = tray._create_hidden_window()
    if not hwnd:
        raise ctypes.WinError()
    try:
        for downs, expected in [(0, None), (4, "show_settings"), (1, "toggle_ocr"),
                                (2, "show_keylog"), (3, "new_text"), (5, "quit")]:
            s._monitor_bounds_at_cursor()
            work_area, dpi = s._monitor_work_area(None)
            assert dpi >= 96 and work_area[2] > work_area[0]
            # Queue navigation only for our own test window, never send system input.
            for key in [0x28] * downs + [0x0D if downs else 0x1B]:
                if not user.PostMessageW(hwnd, 0x0100, key, 1):  # WM_KEYDOWN
                    raise ctypes.WinError()
            # WM_CANCELMODE prevents an unattended modal menu if navigation fails.
            cancel = threading.Timer(2, user.PostMessageW, args=(hwnd, 0x001F, 0, 0))
            cancel.daemon = True
            cancel.start()
            try:
                user.SendMessageW(hwnd, s._WM_TRAYICON, 1, s._WM_RBUTTONUP)
            finally:
                timed_out = not cancel.is_alive()
                cancel.cancel()
                cancel.join()
            assert not timed_out, "Popup timed out"
            event = app.event_queue.get_nowait() if not app.event_queue.empty() else None
            assert event == expected and app.event_queue.empty(), (expected, event)
            print("PASS", expected or "cancel", flush=True)
    finally:
        user.DestroyWindow(hwnd)
        user.UnregisterClassW(tray._class_name, s._kernel32.GetModuleHandleW(None))


if __name__ == "__main__":
    main()
