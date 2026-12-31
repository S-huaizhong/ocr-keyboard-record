"""Regression cases with temporary files, synthetic records and mock UI only."""

import codecs
import ctypes
import ctypes.wintypes as wt
import queue
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import screen_search as s


class TrayMenuTests(unittest.TestCase):
    def setUp(self):
        self.app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
        self.app.event_queue = queue.Queue()
        self.tray = s.NativeTray("test", self.app._on_tray_click,
                                 self.app._build_tray_menu_spec(), self.app._on_tray_quit)
        self.tray.hwnd = 123
        # A plain Mock would accept incompatible POINT pointers and hide the bug.
        @ctypes.WINFUNCTYPE(wt.BOOL, ctypes.POINTER(wt.POINT))
        def cursor(point):
            point.contents.x, point.contents.y = -800, -45
            return True

        self.user = Mock(GetCursorPos=cursor)
        self.user.CreatePopupMenu.return_value = 456
        self.user.MonitorFromPoint.return_value = 1
        for obj, attr in ((s, "_user32"), (s.ctypes.windll, "user32")):
            replacement = patch.object(obj, attr, self.user)
            replacement.start()
            self.addCleanup(replacement.stop)

    def right_click(self, command):
        self.user.TrackPopupMenu.return_value = command
        self.tray._wnd_proc(self.tray.hwnd, s._WM_TRAYICON, 1, s._WM_RBUTTONUP)

    def test_right_click_after_ocr_dispatches_each_item_and_reopens(self):
        s._monitor_bounds_at_cursor()
        for command, event in ((100, "toggle_ocr"), (101, "show_keylog"),
                               (102, "new_text"), (103, "show_settings"), (999, "quit")):
            with self.subTest(command=command):
                self.right_click(command)
                self.assertEqual(self.user.TrackPopupMenu.call_args.args[2:4], (-800, -45))
                self.assertEqual(self.app.event_queue.get_nowait(), event)
                self.assertTrue(self.app.event_queue.empty())
        self.assertEqual(self.user.DestroyMenu.call_count, 5)

    def test_cancel_menu_then_left_click_and_reopen(self):
        self.right_click(0)
        self.assertTrue(self.app.event_queue.empty())
        self.user.DestroyMenu.assert_called_once_with(456)
        self.user.PostMessageW.assert_called_once_with(123, 0, 0, 0)
        self.tray._wnd_proc(123, s._WM_TRAYICON, 1, s._WM_LBUTTONUP)
        self.assertEqual(self.app.event_queue.get_nowait(), "toggle_ocr")
        self.right_click(103)
        self.assertEqual(self.app.event_queue.get_nowait(), "show_settings")

    def test_menu_handle_released_on_popup_error(self):
        self.user.TrackPopupMenu.side_effect = OSError("popup unavailable")
        with self.assertRaises(OSError):
            self.tray._show_menu()
        self.user.DestroyMenu.assert_called_once_with(456)
        self.assertTrue(self.app.event_queue.empty())

    def test_missing_cursor_uses_signed_message_position(self):
        self.user.GetCursorPos = Mock(return_value=False)
        self.user.GetMessagePos.return_value = ((-350 & 0xffff) << 16) | (-1950 & 0xffff)
        self.right_click(103)
        self.assertEqual(self.user.TrackPopupMenu.call_args.args[2:4], (-1950, -350))
        self.assertEqual(self.app.event_queue.get_nowait(), "show_settings")


class DocumentTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "note.txt"
        self.path.write_bytes(b"original")

    def test_unrepresentable_text_does_not_truncate(self):
        with self.assertRaises(UnicodeEncodeError):
            s._write_text_document(self.path, "abc😀", "cp1252")
        self.assertEqual(self.path.read_bytes(), b"original")

    def test_failed_replace_and_flush_leave_no_temp(self):
        for failure in ("replace", "fsync"):
            with patch.object(s.os, failure, side_effect=PermissionError), self.assertRaises(OSError):
                s._write_text_document(self.path, "abc")
            self.assertEqual(self.path.read_bytes(), b"original")
            self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_encoding_and_bom_roundtrip(self):
        original = "中文 abc\r\n"
        for payload in [original.encode(enc) for enc in ("utf-8", "utf-8-sig", "utf-16")] + [
            codecs.BOM_UTF16_BE + original.encode("utf-16-be")]:
            self.path.write_bytes(payload)
            text, encoding = s._read_text_document(self.path)
            self.assertEqual(text, original)
            s._write_text_document(self.path, text, encoding)
            self.assertEqual(self.path.read_bytes(), payload)

    def test_utf8_alternative_can_be_cancelled_or_saved(self):
        doc = s.TextDocumentWindow.__new__(s.TextDocumentWindow)
        doc._dirty = True
        doc._encoding = "cp1252"
        doc.file_path = self.path
        doc.win = Mock()
        doc._content = Mock(return_value="中文")
        doc._update_title = Mock()
        dest = self.path.with_suffix(".utf8")
        with patch.object(s.messagebox, "askyesno", return_value=True), \
                patch.object(s.filedialog, "asksaveasfilename", side_effect=["", dest]):
            self.assertFalse(doc._save())
            self.assertEqual((doc.file_path, doc._encoding, doc._dirty), (self.path, "cp1252", True))
            self.assertTrue(doc._save())
            self.assertEqual((doc.file_path, doc._encoding, doc._dirty), (dest, "utf-8", False))
        self.assertEqual(self.path.read_bytes(), b"original")
        self.assertEqual(dest.read_text(encoding="utf-8"), "中文")

    def test_cancel_tray_exit_preserves_editors_and_event_pump(self):
        app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
        app.root = Mock()
        app._quit_requested = False
        app.event_queue = queue.Queue()
        app.event_queue.put("quit")
        a, b = Mock(), Mock()
        app._text_editors = [a, b]
        b._confirm_save_changes.return_value = False
        app._pump_events()
        self.assertFalse(app._quit_requested)
        a._close.assert_not_called()
        b._close.assert_not_called()
        app.root.after.assert_called_once_with(50, app._pump_events)
        app.root.quit.assert_not_called()

    def test_tray_quit_closes_only_after_all_editors_confirm(self):
        app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
        app._splash = app.overlay = app._region_capture = None
        app.clip_watcher, app.uia_watcher, app._tray_icon, app.root = [Mock() for _ in range(4)]
        a, b = Mock(), Mock()
        app._text_editors = [a, b]
        def confirm_last():
            a._close.assert_not_called()
            return True
        b._confirm_save_changes.side_effect = confirm_last
        with patch.object(s.keyboard, "unhook_all"):
            self.assertTrue(app._shutdown())
        for editor in (a, b):
            editor._close.assert_called_once_with(confirmed=True)
        app.root.quit.assert_called_once()


class PreferencesTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        base = Path(folder.name)
        self.store = s.KeyLogStore(str(base / "sample"), str(base / "prefs"))

    def test_off_stays_off_if_persistence_fails_and_can_retry(self):
        self.store.set_clipboard_enabled(True)
        with patch.object(s, "_atomic_write_json", side_effect=PermissionError):
            with self.assertRaises(OSError):
                self.store.set_clipboard_enabled(False)
            self.assertFalse(self.store.clipboard_enabled)
            self.assertTrue(self.store.privacy_unsaved)
            with self.assertRaises(OSError):
                self.store.set_clipboard_enabled(True)
            self.assertFalse(self.store.clipboard_enabled)
        self.store._save_config()
        self.assertFalse(self.store.privacy_unsaved)
        self.assertFalse(self.store._load_config()["clipboard_enabled"])

    def test_cannot_clear_or_read_is_not_empty(self):
        with patch.object(s.os, "remove", side_effect=PermissionError), self.assertRaises(OSError):
            self.store.clear_all()
        with patch("builtins.open", side_effect=PermissionError), self.assertRaises(OSError):
            self.store.load_page_before()

    def test_failed_retention_change_cannot_trigger_cleanup(self):
        self.store.retention_days = 15
        with patch.object(s, "_atomic_write_json", side_effect=OSError), \
                patch.object(s.threading, "Thread") as thread, self.assertRaises(OSError):
            self.store.set_retention_days(3)
        thread.assert_not_called()
        self.assertEqual(self.store.retention_days, 15)

    def test_declining_retention_change_keeps_settings(self):
        win = s.SettingsWindow.__new__(s.SettingsWindow)
        win.store, win.win, win._show = self.store, Mock(), Mock()
        self.store.retention_days = 7
        with patch.object(s.messagebox, "askyesno", return_value=False):
            win._retention_changed(3)
        self.assertEqual(self.store.retention_days, 7)

    def test_alias_duplicates_and_invalid_keys(self):
        _, errors = s._validate_shortcuts({"ocr": "Control+Shift+f", "history": "shift+ctrl+F",
                                           "new_text": "ctrl+文"})
        self.assertEqual(errors, {"ocr": "settings_dup", "history": "settings_dup",
                                  "new_text": "settings_invalid"})

    def test_ime_alone_is_not_shown_as_active(self):
        self.store.uia_enabled = True
        self.assertEqual(s._privacy_status(self.store), s.t("privacy_none"))

    def test_localization_is_complete(self):
        self.assertEqual(s._I18N["zh"].keys(), s._I18N["en"].keys())

    def test_quit_can_return_to_failed_privacy_preference(self):
        app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
        app.keylog_store = self.store
        self.store.privacy_unsaved = True
        app.root = Mock()
        app._show_settings, app._settings_window = Mock(), Mock()
        with patch.object(s.messagebox, "askyesno", return_value=False):
            self.assertFalse(app._shutdown())
        app._settings_window._show.assert_called_once_with(1)
        app.root.quit.assert_not_called()

    def test_preference_write_failure_does_not_rebind_hotkeys(self):
        app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
        app.settings = s._normalize_app_settings({})
        app._tray_icon = Mock()
        with patch.object(s, "_save_app_settings", side_effect=PermissionError), self.assertRaises(OSError):
            app.apply_app_settings(app.settings["hotkeys"], "winocr")
        self.assertEqual(app.settings["ocr_engine"], "auto")
        app._tray_icon.set_hotkeys.assert_not_called()


class OcrInteractionTests(unittest.TestCase):
    def test_busy_engine_respects_fallback_and_timeout_guard(self):
        app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
        app._rapid_ocr = Mock()
        app.settings = {"ocr_engine":"auto"}
        app._ocr_stuck_threads = {}
        self.assertEqual(app._choose_ocr_engine(), "rapid")
        worker = Mock()
        worker.is_alive.return_value = True
        app._ocr_stuck_threads["rapid"] = worker
        self.assertEqual(app._choose_ocr_engine(), "winocr")
        app._ocr_stuck_threads["winocr"] = worker
        self.assertIsNone(app._choose_ocr_engine())

    def test_clipboard_ownership_transfers_only_on_success(self):
        # Exercise actual serialization and handle cleanup without touching Windows' clipboard.
        for success in (True, False):
            api, memory = Mock(), Mock()
            owner = Mock()
            owner.winfo_id.return_value = 42
            buf = ctypes.create_string_buffer(256)
            memory.GlobalAlloc.return_value = 100
            memory.GlobalLock.return_value = ctypes.addressof(buf)
            api.SetClipboardData.return_value = success
            with patch.object(s.ctypes, "windll", SimpleNamespace(user32=api, kernel32=memory)):
                if success:
                    self.assertTrue(s._copy_text_to_clipboard(owner, "中\nA"))
                    self.assertTrue(buf.raw.startswith("中\r\nA\0".encode("utf-16-le")))
                    memory.GlobalFree.assert_not_called()
                else:
                    with self.assertRaises(OSError):
                        s._copy_text_to_clipboard(owner, "中\nA")
                    memory.GlobalFree.assert_called_once_with(100)
            api.OpenClipboard.assert_called_once_with(42)
            api.CloseClipboard.assert_called_once()

    def test_selection_draws_by_line(self):
        o = s.OverlayWindow.__new__(s.OverlayWindow)
        o._sel_hit_boxes = []
        o.vx = o.vy = 0
        o.words = [dict(x=10*i, y=10, w=8, h=10, line_id=i//3) for i in range(6)]
        o.canvas = Mock()
        o._draw_selection_highlight(range(6))
        self.assertEqual(o.canvas.create_rectangle.call_count, 2)

    def test_toolbar_positions_at_monitor_edges(self):
        for left, top in ((0, 0), (-1920, 0), (0, -1080)):
            bounds = left, top, 1920, 1080
            for w, h in [(45,24),(130,30),(149,40),(260,33),(240,60),(460,100)]:
                for x in (left, left+1920-w):
                    for y in (top, top+1080-h):
                        bx, by = s._float_position((x, y, w, h), bounds, 540, 70)
                        self.assertTrue(left <= bx <= left + 1380)
                        self.assertTrue(top <= by <= top + 1010)
                        self.assertTrue(by + 70 <= y or by >= y+h)

    def test_full_screen_avoids_top_hit(self):
        bounds = (0, 0, 1920, 1080)
        _, y = s._float_position(bounds, bounds, 540, 70, avoid=(910, 20, 40, 20))
        self.assertGreater(y, 900)

    def test_merge_nearby_boxes_only(self):
        boxes = [dict(x=x, cy=y, h=20, w=70, text=body)
                 for x, y, body in [(10, 30, "拍摄"), (105, 29, "安排"), (600, 30, "A"), (0, 80, "A")]]
        rows = list(s._rapid_lines(boxes))
        self.assertEqual([r[0]["text"] for r in rows], ["拍摄", "安排", "A", "A"])
        self.assertEqual([r[1] for r in rows], [True, False, True, True])
        self.assertTrue(rows[1][2])

    def test_match_jump_reuses_boxes(self):
        o = s.OverlayWindow.__new__(s.OverlayWindow)
        o.entry_var = Mock()
        o.entry_var.get.return_value = "a"
        o.lines_index = [{"text": "a"*100, "char_to_word": list(range(100))}]
        o.words = [dict(x=i*10, y=0, w=9, h=12) for i in range(100)]
        o.match_boxes, o.matches = [], []
        o.canvas, o.status, o._next, o._previous = Mock(), Mock(), Mock(), Mock()
        o._position_bar = Mock()
        o.vx = o.vy = 0
        o._on_query_changed()
        self.assertEqual(o.canvas.create_rectangle.call_count, 100)
        o.active_index = 1
        o._highlight_active()
        self.assertEqual(o.canvas.itemconfigure.call_count, 2)
        o.canvas.delete.assert_not_called()
        self.assertEqual(o.canvas.create_rectangle.call_count, 100)

    def test_failed_copy_keeps_selection_and_reports_failure(self):
        o = s.OverlayWindow.__new__(s.OverlayWindow)
        o.win = Mock()
        o._show_sel_toast = Mock()
        o._select_mode_on = True
        o._sel_word_ids = [0,1]
        o.lines_index = [dict(text="a b",char_to_word=[0,-1,1])]
        with patch.object(s, "_write_clipboard", side_effect=OSError):
            o._do_copy_selection()
        o._show_sel_toast.assert_called_once_with(s.t("copy_failed"), error=True)
        self.assertEqual(o._sel_word_ids, [0,1])
        with patch.object(s, "_write_clipboard") as put:
            o._do_copy_selection()
        self.assertEqual(put.call_args.args[-1], "a b\0".encode("utf-16-le"))
        o._show_sel_toast.assert_called_with(s.t("sel_toast_copied", n=3))

    def test_old_poll_cannot_finish_a_new_capture(self):
        app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
        app._busy, app._ocr_generation = True, 7
        app._finish_capture = Mock()
        app._poll_ocr(6)
        app._finish_capture.assert_not_called()

    def test_escape_targets_one_layer_and_ignores_stale_events(self):
        app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
        app.overlay = s.OverlayWindow.__new__(s.OverlayWindow)
        o = app.overlay
        app._region_capture = app._splash = app._region_toast = None
        o.alive = o._select_mode_on = True
        o._exit_select_mode = Mock(side_effect=lambda: setattr(o, "_select_mode_on", False))
        o.close = Mock()
        app._dismiss_ocr(o)
        o.close.assert_not_called()
        app._dismiss_ocr(o)
        o.close.assert_called_once()
        app.overlay = Mock()
        app._dismiss_ocr(o)
        app.overlay._on_escape.assert_not_called()

    def test_timeout_and_empty_have_reselect_action(self):
        for timeout in (True, False):
            app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
            app._splash = Mock()
            app._toast = Mock()
            app._ocr_ctx = {"region":(0,0,100,40)}
            app._ocr_result = {"rapid":[]}
            app._finish_capture(timeout=timeout)
            self.assertEqual(app._toast.call_args.kwargs["retry"], app._start_capture)
            self.assertFalse(app._busy)
