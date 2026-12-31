"""Run with python -B -m tests.windows_ui_smoke [--screenshots] [--models].

Isolated, transparent Tk windows only. No ScreenSearchApp constructor, screen capture,
keyboard registration, system clipboard, startup changes or real history.
"""
import argparse
import contextlib
import ctypes
import json
import pathlib
import tempfile
import threading
import time
import tkinter as tk
import traceback
from types import SimpleNamespace
from unittest.mock import Mock, patch

from PIL import Image, ImageDraw, ImageFont

import screen_search as s


def print_client(win, target):
    """Ask our own test window to paint its client area. Never read the desktop."""
    user, gdi = ctypes.windll.user32, ctypes.windll.gdi32
    ptr = ctypes.c_void_p
    hwnd = ptr(win.winfo_id())
    width, height = win.winfo_width(), win.winfo_height()
    gdi.CreateCompatibleDC.restype = ptr
    gdi.CreateDIBSection.restype = ptr
    gdi.SelectObject.restype = ptr
    dc = ptr(gdi.CreateCompatibleDC(None))
    info = (ctypes.c_int32 * 11)(40, width, -height, 0x00200001)
    bits = ptr()
    bitmap = ptr(gdi.CreateDIBSection(dc, ctypes.byref(info), 0, ctypes.byref(bits), None, 0))
    old = ptr(gdi.SelectObject(dc, bitmap))
    try:
        assert bits.value and user.PrintWindow(hwnd, dc, 3)  # client only + full content
        gdi.GdiFlush()
        pixels = ctypes.string_at(bits, width * height * 4)
        image = Image.frombytes("RGB", (width, height), pixels, "raw", "BGRX")
        assert image.getbbox() and len(image.getcolors(1000000)) > 12, "Blank print"
        assert image.histogram()[0] < width * height * .4, "Incomplete render"
        image.save(target)
    finally:
        gdi.SelectObject(dc, old)
        gdi.DeleteObject(bitmap)
        gdi.DeleteDC(dc)


def make_app(root):
    app = s.ScreenSearchApp.__new__(s.ScreenSearchApp)
    app.root = root
    app.settings = s._normalize_app_settings({})
    app._settings_window = app._keylog_viewer = app._tray_icon = None
    app._region_capture = app._region_outline = app._region_toast = app.overlay = None
    app._registered_ids = {1, 2, 3}
    app._failed_hotkeys = {}
    app._ocr_generation = 0
    app._ocr_stuck_threads = {}
    app._ocr_lock = threading.Lock()
    app._busy = False
    app._splash = None
    return app


def fixture(lang, short):
    image = Image.new("RGB", (850, 410), "#ffffff")
    draw = ImageDraw.Draw(image)
    face = "C:/Windows/Fonts/msyh.ttc"
    font = ImageFont.truetype(face, 22)
    title = ImageFont.truetype(face, 26)
    small = ImageFont.truetype(face, 17)
    draw.rectangle((0, 0, 850, 51), fill="#f0f3f7")
    draw.text((28, 12), "拍摄计划.txt" if lang == "zh" else "Shoot plan.txt",
              fill="#3c4d65", font=small)
    draw.text((45, 70), "海岸系列 · 外景拍摄" if lang == "zh" else "On location · Coastal series",
              fill="#1f324b", font=title)
    if short:
        draw.text((47, 201), "项目编号" if lang == "zh" else "Project ID",
                  fill="#485a70", font=font)
        strings = ["CX-2048-B7"]
        x, y = 190, 202
    else:
        strings = (["周一    确定拍摄场地和时间", "周三    检查设备，完成试拍",
                    "周五    拍摄样片，整理拍摄素材"] if lang == "zh" else
                   ["Mon    Confirm the shoot location", "Wed    Test the equipment",
                    "Fri       Shoot and sort sample footage"])
        x, y = 58, 185
    boxes = []
    for i, text in enumerate(strings):
        yy = y + i * 45
        draw.text((x, yy), text, fill="#1b293b", font=font)
        length = int(draw.textlength(text, font=font))
        boxes.append((x, yy + 4, length, 23, text))
    draw.text((46, 347), "交付内容    样片与分镜稿" if lang == "zh" else "Delivery    Samples and storyboard",
              fill="#53677e", font=small)
    region = x - 10, y - 3, max(b[2] for b in boxes) + 20, len(strings) * 45 - 8
    return image, region, boxes


def run(args, root, stack):
    directory = pathlib.Path(stack.enter_context(tempfile.TemporaryDirectory()))
    app = make_app(root)
    store = s.KeyLogStore(str(directory / "demo.jsonl"), str(directory / "prefs.json"))
    app.keylog_store = store
    errors = []
    def report(t, exc, tb):
        traceback.print_exception(t, exc, tb)
        errors.append(exc)
    root.report_callback_exception = report
    original = tk.Toplevel

    def transparent(*a, **kw):
        w = original(*a, **kw)
        w.attributes("-alpha", 0.0)
        w.focus_force = lambda: None
        return w

    def pump(ms=30):
        until = time.monotonic() + ms/1000
        while time.monotonic() < until:
            root.update()
            time.sleep(.005)
        assert not errors, errors

    def save(win, name):
        if args.screenshots:
            pump(55)
            target = pathlib.Path(__file__).resolve().parents[1]/"docs"/"screenshots"
            print_client(win, target / f"v130-{name}-{s.LANG}.png")

    for module, name, replacement in (
        (tk, "Toplevel", transparent),
        (s, "_monitor_work_area", lambda *a: ((0, 0, 1920, 1080), dpi)),
        (s, "_save_editor_state", Mock()), (s, "_load_editor_state", lambda: None),
        (s, "_save_lang", Mock()), (s, "autostart_exists", lambda *_: False),
        (s, "autostart_install", Mock(side_effect=AssertionError)),
        (s, "autostart_remove", Mock(side_effect=AssertionError)),
        (s, "uia_available", lambda: True),
        (s, "_write_clipboard", Mock(side_effect=OSError)),
        (s, "_save_app_settings", lambda obj: s._normalize_app_settings(obj)),
        (s.ImageGrab, "grab", Mock(side_effect=AssertionError)),
    ):
        stack.enter_context(patch.object(module, name, replacement))

    for dpi in (96,120,144,192):
        root.tk.call("tk", "scaling", dpi/72)
        for lang in ("zh","en"):
            s.LANG = lang
            ui = s.SettingsWindow(root, store, app)
            app._settings_window = ui
            pump(50)
            if dpi == 96:
                save(ui.win, "settings")
                ui._show(1)
                save(ui.win, "privacy")
                ui._show(0)
            for minimum in (False,True):
                if minimum:
                    w,h = ui.win.minsize()
                    ui.win.geometry(f"{w}x{h}")
                pump()
                for button in [ui._settings_apply, *ui._tabs]:
                    assert button.winfo_ismapped() and button.winfo_width() == button.winfo_reqwidth()
            ui._change_engine("winocr")
            ui._draft["history"].set("Ctrl+Alt+F8")
            ui._change_language("en" if lang == "zh" else "zh")
            for i in (1, 2, 0):
                ui._show(i)
                pump(15)
            assert ui._engine == "winocr" and ui._draft["history"].get() == "Ctrl+Alt+F8"
            ui._apply_general_settings()
            assert app.settings["hotkeys"]["history"] == "ctrl+alt+f8"
            ui._close()
            s.LANG = lang
            app.settings = s._normalize_app_settings({})
            for width, height in [(130,30),(149,40),(260,33),(240,48),(460,140)]:
                o = s.OverlayWindow(root, [], [{"text":"sample","char_to_word":[]}],
                                    -1000, -800, 1000, 760, region=(-1000,-800,width,height))
                pump(12)
                for mode in ("short","find","pick"):
                    if mode=="find":
                        o._show_find()
                    if mode=="pick":
                        o._enter_select_mode()
                    pump(12)
                    assert o.close_btn.winfo_ismapped() and o.copy_btn.winfo_ismapped()
                    assert o.close_btn.winfo_width() == o.close_btn.winfo_reqwidth()
                    assert o.copy_btn.winfo_width() == o.copy_btn.winfo_reqwidth()
                    for control in (o.copy_btn, o.close_btn, o.select_btn):
                        left = control.winfo_rootx() - o.win.winfo_rootx()
                        top = control.winfo_rooty() - o.win.winfo_rooty()
                        assert 0 <= left <= o.vw - control.winfo_width()
                        assert 0 <= top <= o.vh - control.winfo_height()
                    if mode=="find":
                        assert o.entry.winfo_ismapped() and o.entry.winfo_width() > 45
                o.close()
            print("Layout OK",dpi,lang,flush=True)
    dpi = 96
    root.tk.call("tk", "scaling", dpi/72)
    app._capture_bounds = bounds = (-850,-410,850,410)
    for lang in ("zh","en"):
        s.LANG = lang
        viewer = s.KeyLogViewer(root, store, app)
        pump(80)
        assert viewer.text["state"]=="disabled" and viewer._empty.winfo_ismapped()
        save(viewer.win, "history")
        with open(store.path, "w", encoding="utf-8") as f:
            for n in range(150):
                f.write(json.dumps({"ts": time.time(), "kind":"key", "text":f"Demo text {n:05} "})+"\n")
        viewer._reload()
        pump(80)
        assert viewer.text["state"]=="disabled" and viewer._has_older
        viewer._load_older()
        pump(80)
        assert len(viewer._recs) == 150 and viewer.text["state"]=="disabled"
        viewer._close()
        store.clear_all()

        path = directory / "sample.txt"
        path.write_text("拍摄计划\n\n周五  拍摄样片" if lang=="zh" else
                        "Shoot plan\n\nFriday   Shoot sample footage",encoding="utf-8-sig")
        doc = s.TextDocumentWindow(root)
        pump()
        doc.text.insert("end","old")
        pump()
        with patch.object(s.messagebox, "askyesnocancel", return_value=False), \
                patch.object(s.filedialog, "askopenfilename", return_value=str(path)):
            assert doc._open()
        pump()
        assert not doc._dirty
        save(doc.win, "editor")
        try:
            doc.text.edit_undo()
        except tk.TclError:
            pass
        assert "old" not in doc._content()
        doc._close(confirmed=True)

        for short in (True, False):
            image, region, boxes = fixture(lang, short)
            capture = s.RegionCaptureWindow(root, image, *bounds, Mock(), Mock(), Mock())
            x,y,w,h = region
            capture._on_press(SimpleNamespace(x=x,y=y))
            capture._on_release(SimpleNamespace(x=x+15,y=y+12))
            assert not capture._selection and capture._toolbar
            capture._on_press(SimpleNamespace(x=x,y=y))
            capture._on_release(SimpleNamespace(x=x+w,y=y+h))
            pump()
            assert capture._toolbar.winfo_ismapped()
            if short:
                save(capture.win, "capture")
            absolute = capture._region()
            capture.close()
            outline = s.RegionOutlineWindow(root, absolute)
            pump()
            assert all(edge.winfo_ismapped() for edge in outline._edges)
            outline.close()
            words, lines = [], []
            face = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc", 22)
            for index,(bx,by,bw,bh,body) in enumerate(boxes):
                ids=[]
                for j,letter in enumerate(body):
                    ids.append(len(words))
                    offset = face.getlength(body[:j])
                    advance = face.getlength(body[:j+1]) - offset
                    words.append(dict(x=bounds[0]+bx+offset, y=bounds[1]+by,
                                      w=advance,h=bh,text=letter,line_id=index))
                lines.append(dict(text=body, char_to_word=ids, word_ids=ids))
            o=s.OverlayWindow(root, words, lines, *bounds, bg_image=image,region=absolute)
            app.overlay=o
            # In production the desktop and outline live in separate HWNDs.
            # Paint the same fixture and outline into this isolated test surface.
            o._install_screenshot_backdrop()
            o.canvas.create_rectangle(x,y,x+w,y+h,outline="#00c8ff",width=3)
            if short:
                save(o.win, "short")
                o.copy_btn.invoke()
                assert o._sel_toast["text"]==s.t("copy_failed")
                save(o.win, "copy-error")
            else:
                o.entry_var.set("拍摄" if lang=="zh" else "shoot")
                assert len(o.matches)==(3 if lang=="zh" else 2)
                save(o.win, "search")
            o._enter_select_mode()
            o._on_press(SimpleNamespace(x=boxes[0][0]+3,y=boxes[0][1]+4))
            o._on_release(SimpleNamespace(x=boxes[-1][0]+boxes[-1][2]-2,y=boxes[-1][1]+4))
            assert str(len(o._full_text)) in o.copy_btn["text"]
            if not short:
                save(o.win, "selection")
            app._dismiss_ocr(o)
            assert o.alive and not o._select_mode_on
            app._dismiss_ocr(o)
            assert not o.alive
            app.overlay=None
            pump(20)

    words = [dict(x=-800+12*(i%50),y=-260+30*(i//50),w=11,h=20) for i in range(100)]
    lines = [dict(text="A"*50, char_to_word=list(range(i,i+50))) for i in (0,50)]
    overlay = s.OverlayWindow(root, words, lines, *bounds)
    overlay.entry_var.set("a")
    assert len(overlay.match_boxes)==100
    pump()
    started=time.perf_counter()
    for i in range(100):
        overlay.active_index=i
        overlay._highlight_active()
        root.update_idletasks()
    print("Tk mean highlight switch (ms)", round((time.perf_counter()-started)*10,3))
    overlay.close()
    if args.models:
        image = Image.new("RGB", (640,172), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.truetype("C:/Windows/Fonts/msyh.ttc",29)
        for i, line in enumerate(["拍摄计划   CX-2048-B7","周三   检查设备","周五   整理拍摄素材"]):
            draw.text((18,6+50*i),line,fill="#16212d",font=font)
        app._rapid_ocr = s.RapidOCR()
        for engine, sample in [("rapid",image), ("rapid",image.crop((5,0,325,50))), ("winocr",image)]:
            app.settings["ocr_engine"]=engine
            region = (-800, -260, sample.width, sample.height)
            app._show_region_outline(region)
            app._begin_region_ocr(region,sample,image,bounds)
            start = time.monotonic()
            while app._busy and time.monotonic()-start < 18:
                pump(40)
            assert app.overlay and app.overlay.alive, engine
            o = app.overlay
            print(engine, ascii(o._full_text), round(time.monotonic()-start,2), flush=True)
            if engine=="rapid":
                assert "CX-2048-B7" in o._full_text
                assert o._short == (sample.height==50)
            o.close()
            assert app._region_outline is None
        app._begin_region_ocr(region, image, image, bounds)
        app._cancel_active_ocr()
        pump(150)
        assert not app._busy and app.overlay is None and app._splash is None
    assert not errors
    print("Windows UI checks passed")


if __name__ == "__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--screenshots",action="store_true")
    parser.add_argument("--models",action="store_true")
    args=parser.parse_args()
    root=tk.Tk()
    root.withdraw()
    with contextlib.ExitStack() as stack:
        stack.callback(root.destroy)
        run(args,root,stack)
