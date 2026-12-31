# -*- coding: utf-8 -*-
# SPDX-License-Identifier: MIT
# Copyright (c) 2026 S.huaizhong & LaoXia(ark-code-latest)
"""
全局屏幕文本搜索 + 输入记录插件
- Ctrl+Shift+F : 框选屏幕区域 → OCR → 覆盖层搜索高亮
- Ctrl+Alt+X : 打开输入记录
- Ctrl+Alt+N : 打开内置轻量文本编辑器
- 托盘图标   : 左键 OCR；右键菜单可打开输入记录 / 新建文本 / 退出

输入记录规则（n天保留，按本地 0 点滚动清理）：
- 键盘输入：一坨接在一起，不分行
- 特殊键 / 快捷键：写成 [*退格] [*Enter] [*Ctrl+C] 之类的标签（`[*` 前缀避免与源代码里的普通 `[xxx]` 语法混淆）
- IME 中文/词组：走 UI Automation Value diff，记录 IME 提交后的最终文本
  （拼音码 nihao1 不进日志）
- 剪贴板：文本项作为分隔块夹在中间
"""

import codecs
import ctypes
import ctypes.wintypes as wt
import io
import json
import os
import queue
import re
import subprocess
import sys
import tempfile
import threading
import time
import tkinter as tk
from datetime import datetime, timedelta
from tkinter import filedialog, messagebox

# ---- DPI 感知：确保 PIL 截图与 Tk 坐标一致 ----
try:
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    try:
        ctypes.windll.user32.SetProcessDPIAware()
    except Exception:
        pass

from PIL import ImageGrab, Image, ImageDraw, ImageTk
import numpy as np

try:
    from rapidocr_onnxruntime import RapidOCR
    _RAPIDOCR_AVAILABLE = True
except Exception as _e_rapid:
    RapidOCR = None
    _RAPIDOCR_AVAILABLE = False
import winocr
import keyboard

HOTKEY = "ctrl+shift+f"
ESC_HOTKEY = "esc"
HISTORY_HOTKEY = "ctrl+alt+x"
KEYLOG_HOTKEY = HISTORY_HOTKEY
NEW_TEXT_HOTKEY = "ctrl+alt+n"
APP_VERSION = "1.3.1"
TEXT_EDITOR_FONT_SIZE = 14
TEXT_EDITOR_WRAP = "word"
TEXT_EDITOR_WIDTH = 600
TEXT_EDITOR_HEIGHT = 600
TEXT_EDITOR_RIGHT = 2500
TEXT_EDITOR_Y = 50
TEXT_EDITOR_REFERENCE_HEIGHT = 1440
TEXT_EDITOR_SCROLL_OPACITY = 0.70
OCR_LANG = "zh-CN"
OCR_TIMEOUT_SEC = 15
TRANSPARENT_COLOR = "#010203"
HIGHLIGHT_ACTIVE = "#ff5c5c"
HIGHLIGHT_OUTLINE = "#ffd93d"

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
KEYLOG_DIR = os.path.join(_SCRIPT_DIR, "memory", "keylog")
KEYLOG_FILE = os.path.join(KEYLOG_DIR, "log.jsonl")
KEYLOG_CONFIG_FILE = os.path.join(KEYLOG_DIR, "config.json")
EDITOR_STATE_FILE = os.path.join(KEYLOG_DIR, "editor.json")
APP_CONFIG_FILE = os.path.join(KEYLOG_DIR, "app.json")
KEYLOG_RETENTION_DAYS_DEFAULT = 3
KEYLOG_RETENTION_CHOICES = (3, 7, 15)

# 输入记录面板：分段加载参数
# - 打开时先只装最后 2000 字符（按 rec 边界向前拼，避免切在剪贴板块中间）
# - 视口滚到顶部后，每次追加 ~1000 字符
KEYLOG_INITIAL_CHARS = 2000
KEYLOG_CHUNK_CHARS = 1000
KEYLOG_PAGE_MAX_RECORDS = 8000
KEYLOG_COPY_MAX_CHARS = 2_000_000
CLIPBOARD_MAX_CHARS = 16_384

# 中日韩 IME 语言 ID（HKL 低 16 位）
_CJK_IME_LANG_IDS = {0x0804, 0x0404, 0x0411, 0x0412}


# ============================================================
#                    i18n（中/英 双语）
# ============================================================
LANG_CONFIG_FILE = os.path.join(_SCRIPT_DIR, "memory", "keylog", "lang.json")


def _atomic_write_json(path, data):
    """Write JSON beside the destination and atomically replace the target."""
    directory = os.path.dirname(os.path.abspath(path))
    os.makedirs(directory, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=os.path.basename(path) + ".", suffix=".tmp", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.write("\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, path)
    except Exception:
        try:
            os.close(fd)
        except Exception:
            pass
        try:
            os.remove(tmp)
        except Exception:
            pass
        raise


DEFAULT_APP_SETTINGS = {
    "hotkeys": {
        "ocr": HOTKEY,
        "history": HISTORY_HOTKEY,
        "new_text": NEW_TEXT_HOTKEY,
    },
    "ocr_engine": "auto",
}


def _normalize_app_settings(raw):
    raw = raw if isinstance(raw, dict) else {}
    raw_hotkeys = raw.get("hotkeys")
    raw_hotkeys = raw_hotkeys if isinstance(raw_hotkeys, dict) else {}
    hotkeys = {}
    for name, default in DEFAULT_APP_SETTINGS["hotkeys"].items():
        # 早期 1.2.0 预览版曾把 Ctrl+Alt+X 写在 settings 字段；
        # 正式拆分窗口后自动迁移为 history，避免覆盖用户改过的快捷键。
        legacy_name = "settings" if name == "history" else name
        value = raw_hotkeys.get(name, raw_hotkeys.get(legacy_name, default))
        hotkeys[name] = str(value).strip().lower() or default
    engine = str(raw.get("ocr_engine", "auto")).strip().lower()
    if engine not in {"auto", "rapid", "winocr"}:
        engine = "auto"
    return {"hotkeys": hotkeys, "ocr_engine": engine}


def _load_app_settings(path=APP_CONFIG_FILE):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            settings = _normalize_app_settings(json.load(handle))
    except Exception:
        settings = _normalize_app_settings({})
    canonical = {}
    for name, default in DEFAULT_APP_SETTINGS["hotkeys"].items():
        try:
            canonical[name] = _parse_hotkey(settings["hotkeys"][name])[2]
        except Exception:
            canonical[name] = default
    if len(set(canonical.values())) != len(canonical):
        canonical = dict(DEFAULT_APP_SETTINGS["hotkeys"])
    settings["hotkeys"] = canonical
    return settings


def _save_app_settings(settings, path=APP_CONFIG_FILE):
    normalized = _normalize_app_settings(settings)
    _atomic_write_json(path, normalized)
    return normalized

_I18N = {
    "zh": {
        # 托盘
        "tray_tooltip": "区域 OCR · 左键框选，右键菜单",
        "tray_ocr": "区域 OCR ({hotkey})",
        "tray_settings": "设置",
        "tray_history": "输入记录 ({hotkey})",
        "tray_new_text": "新建文本文档 ({hotkey})",
        "tray_quit": "退出",
        "hotkey_register_failed_title": "快捷键注册失败",
        "hotkey_register_failed": "以下快捷键暂不可用，将每 30 秒重试。{hotkeys}",
        "settings_title": "设置",
        "settings_general": "通用与快捷键",
        "settings_input": "隐私与保留",
        "settings_autostart": "开机启动",
        "settings_language": "语言",
        "settings_ocr_engine": "OCR 引擎",
        "settings_hotkeys": "快捷键",
        "settings_hotkey_ocr": "区域 OCR",
        "settings_hotkey_history": "输入记录",
        "settings_hotkey_new_text": "新建文本",
        "settings_apply": "应用更改",
        "settings_saved": "设置已保存",
        "region_ocr": "识别文字",
        "region_copy": "复制图片",
        "region_close": "关闭",
        "region_too_small": "区域太小，请重新框选",
        "region_copy_ok": "图片已复制",
        # 内置文本编辑器
        "text_editor_untitled": "无标题",
        "text_editor_suffix": "文本文档",
        "text_editor_file": "文件",
        "text_editor_open": "打开…",
        "text_editor_save": "保存",
        "text_editor_save_as": "另存为…",
        "text_editor_close": "关闭",
        "text_editor_chars": "字数: {count}",
        "text_editor_save_error_title": "保存失败",
        "text_editor_save_error": "无法保存文件:\n{err}",
        "text_editor_open_error_title": "打开失败",
        "text_editor_open_error": "无法打开文件:\n{err}",
        "text_editor_close_title": "保存更改",
        "text_editor_close_msg": "“{name}”有未保存的更改。是否保存？",
        "text_editor_filetype": "文本文档",
        "text_editor_all_files": "所有文件",
        # 输入记录面板
        "win_title": "输入记录",
        "header_title": "输入记录",
        "btn_reload": "刷新",
        "btn_copy_all": "全选复制",
        "btn_clear": "清空",
        "cb_keylog": "键盘记录",
        "cb_clipboard": "剪贴板监听",
        "cb_uia": "中文输入法",
        "privacy_hint": "记录仅保存在本机，可能包含密码、验证码或私人消息。关闭记录不会删除已有内容。",
        "label_retention": "保留时间",
        "days_suffix": "天",
        "loading": "加载中…",
        "count_full": "共 {total} 条 · {chars} 字符（已全部加载）",
        "count_paged": "已显示 {loaded} 条 / {chars} 字符（↑ 滚动加载更早）",
        "copy_too_large": "记录过大（超过 {limit} 字符），请分段选择复制",
        "toast_autostart_install_fail": "开机启动安装失败",
        "toast_autostart_remove_fail": "删除开机启动失败（需管理员）",
        "toast_uac_fail": "启动 UAC 失败或被拒绝",
        # 确认框
        "dlg_autostart_title": "确认开机自启",
        "dlg_autostart_msg": "设置管理员启动需要 Windows 授权。是否继续？",
        "btn_cancel": "取消",
        "dlg_clear_title": "确认清空",
        "dlg_clear_msg": "将永久删除本机的全部输入记录，包括尚未加载的部分。继续吗？",
        # OCR / overlay
        "ocr_loading": "正在识别文字…",
        "ocr_screencap_fail": "截屏失败: {err}",
        "ocr_no_text": "没有识别到文字，请扩大选区",
        "ocr_timeout": "识别超过 {sec} 秒，已停止等待",
        "ocr_fail": "识别失败，请检查引擎或语言包",
        "overlay_no_match": "无匹配",
        "btn_select": "选词",
        "btn_select_exit": "返回查找",
        "btn_rescan": "重新框选",
        "sel_btn_copy": "复制选中（{n}）",
        "sel_toast_copied": "已复制 {n} 字",
        "sel_toast_empty": "选区内无文字",
        "startup_line": "[screen_search] 已启动: OCR={ocr} · History={history} · NewText={nt}",
        "encoding_fallback": "当前编码无法保存部分字符。原文件未更改。是否另存为 UTF-8？",
        "copy_failed": "剪贴板正忙或不可用，请重试",
        "copy_empty": "没有可复制的文字",
        "save_failed": "无法保存设置，请检查文件权限后重试",
        "privacy_unsaved": "本次已关闭，保存失败，重启后可能恢复。请重试。",
        "retry": "重试",
        "read_failed": "记录读取失败，请检查文件权限并刷新",
        "clear_failed": "清空失败，记录仍保留，请检查文件权限",
        "clear_ok": "已清空历史记录",
        "retention_warn": "将立即删除 {days} 天以前的记录，无法恢复。继续吗？",
        "privacy_none": "记录已关闭",
        "history_empty_off": "记录已关闭，暂无历史",
        "history_empty": "暂无记录",
        "history_scope": "全选复制包含保留期内全部记录",
        "privacy_live": "记录中 · {parts}",
        "discard": "放弃修改",
        "settings_unsaved": "有尚未应用的修改",
        "settings_discard": "放弃尚未应用的引擎和快捷键修改？",
        "settings_live": "立即生效",
        "settings_invalid": "格式无效",
        "settings_dup": "快捷键重复",
        "settings_ready": "已生效",
        "settings_wait": "等待注册",
        "settings_error": "注册失败，正在重试",
        "settings_busy": "已被占用，正在重试",
        "settings_changed": "待应用",
        "settings_guide": "输入组合键名称，例如 Ctrl+Shift+F。支持字母、数字或 F1–F24。",
        "engine_auto": "自动 · 优先 RapidOCR",
        "privacy_note": "隐私设置立即生效。首次启动时全部关闭。",
        "ime_missing": "输入法组件不可用，原偏好保留。",
        "ime_dep": "仅在键盘记录开启时生效。",
        "start_off": "关闭",
        "start_standard": "普通启动",
        "start_admin": "管理员启动",
        "start_hint": "登录 Windows 时启动。管理员模式需系统授权。",
        "start_check": "已请求系统授权，请稍后重新打开此页核对。",
        "start_conflict": "检测到两项启动设置，请选择保留的方式。",
        "ocr_busy": "引擎仍在处理上次请求，请稍后再试",
        "btn_find": "查找",
        "btn_copy_text": "复制文字",
        "btn_copy_full": "复制全文",
        "btn_previous": "上一项",
        "btn_next": "下一项",
        "sel_drag": "拖动选择文字",
        "close_unsaved": "关闭记录的偏好尚未保存。重启后可能恢复记录。仍要关闭设置吗？",
        "quit_unsaved": "关闭记录的偏好未能保存。下次启动可能恢复记录。仍要退出吗？选“否”可返回隐私页重试。",
    },
    "en": {
        "tray_tooltip": "Region OCR · Left click to capture, right click for menu",
        "tray_ocr": "Region OCR ({hotkey})",
        "tray_settings": "Settings",
        "tray_history": "Input History ({hotkey})",
        "tray_new_text": "New Text Document ({hotkey})",
        "tray_quit": "Quit",
        "hotkey_register_failed_title": "Hotkey Registration Failed",
        "hotkey_register_failed": "These shortcuts are unavailable. Retrying every 30 seconds. {hotkeys}",
        "settings_title": "Settings",
        "settings_general": "General & shortcuts",
        "settings_input": "Privacy & retention",
        "settings_autostart": "Startup",
        "settings_language": "Language",
        "settings_ocr_engine": "OCR Engine",
        "settings_hotkeys": "Hotkeys",
        "settings_hotkey_ocr": "Region OCR",
        "settings_hotkey_history": "Input History",
        "settings_hotkey_new_text": "New Text",
        "settings_apply": "Apply changes",
        "settings_saved": "Settings saved",
        "region_ocr": "Recognize",
        "region_copy": "Copy image",
        "region_close": "Close",
        "region_too_small": "Too small. Drag a larger area.",
        "region_copy_ok": "Image copied",
        # Built-in text editor
        "text_editor_untitled": "Untitled",
        "text_editor_suffix": "Text Document",
        "text_editor_file": "File",
        "text_editor_open": "Open…",
        "text_editor_save": "Save",
        "text_editor_save_as": "Save As…",
        "text_editor_close": "Close",
        "text_editor_chars": "Characters: {count}",
        "text_editor_save_error_title": "Save Failed",
        "text_editor_save_error": "Could not save the file:\n{err}",
        "text_editor_open_error_title": "Open Failed",
        "text_editor_open_error": "Could not open the file:\n{err}",
        "text_editor_close_title": "Save Changes",
        "text_editor_close_msg": "Save changes to “{name}”?",
        "text_editor_filetype": "Text documents",
        "text_editor_all_files": "All files",
        "win_title": "Input history",
        "header_title": "Input history",
        "btn_reload": "Refresh",
        "btn_copy_all": "Copy all",
        "btn_clear": "Clear",
        "cb_keylog": "Keyboard",
        "cb_clipboard": "Clipboard",
        "cb_uia": "Chinese IME",
        "privacy_hint": "Local history can include passwords, codes and private messages. Turning recording off does not delete existing entries.",
        "label_retention": "Keep history",
        "days_suffix": "d",
        "loading": "Loading…",
        "count_full": "{total} entries · {chars} chars (fully loaded)",
        "count_paged": "Shown {loaded} entries / {chars} chars (↑ scroll to load older)",
        "copy_too_large": "History exceeds {limit} chars; copy it in smaller selections",
        "toast_autostart_install_fail": "Failed to install autostart",
        "toast_autostart_remove_fail": "Failed to remove autostart (needs admin)",
        "toast_uac_fail": "UAC failed or was declined",
        "dlg_autostart_title": "Confirm Autostart",
        "dlg_autostart_msg": "Windows approval is required for administrator startup. Continue?",
        "btn_cancel": "Cancel",
        "dlg_clear_title": "Confirm Clear",
        "dlg_clear_msg": "Permanently delete all local input history, including entries not loaded here?",
        "ocr_loading": "Recognizing text…",
        "ocr_screencap_fail": "Screenshot failed: {err}",
        "ocr_no_text": "No text detected. Select a larger area.",
        "ocr_timeout": "No response after {sec} seconds",
        "ocr_fail": "Recognition failed. Check the engine or language pack.",
        "overlay_no_match": "No match",
        "btn_select": "Select",
        "btn_select_exit": "Back to search",
        "btn_rescan": "Select again",
        "sel_btn_copy": "Copy selection ({n})",
        "sel_toast_copied": "Copied {n} characters",
        "sel_toast_empty": "No text in selection",
        "startup_line": "[screen_search] started: OCR={ocr} · History={history} · NewText={nt}",
        "encoding_fallback": "This encoding cannot represent some characters. The original is unchanged. Save a UTF-8 copy?",
        "copy_failed": "Clipboard unavailable. Please retry.",
        "copy_empty": "No text to copy",
        "save_failed": "Could not save settings. Check file permissions and retry.",
        "privacy_unsaved": "Off for this session. Saving failed. Retry before restarting.",
        "retry": "Retry",
        "read_failed": "Could not read history. Check permissions and refresh.",
        "clear_failed": "Could not clear history. Check permissions and retry.",
        "clear_ok": "History cleared",
        "retention_warn": "Records older than {days} days will be permanently deleted. Continue?",
        "privacy_none": "Recording off",
        "history_empty_off": "Recording is off. No history.",
        "history_empty": "No records yet",
        "history_scope": "Copy all includes all retained entries",
        "privacy_live": "Recording · {parts}",
        "discard": "Discard",
        "settings_unsaved": "Unapplied changes",
        "settings_discard": "Discard unapplied engine and shortcut changes?",
        "settings_live": "Applies immediately",
        "settings_invalid": "Invalid shortcut",
        "settings_dup": "Duplicate",
        "settings_ready": "Active",
        "settings_wait": "Pending",
        "settings_error": "Unavailable · retrying",
        "settings_busy": "In use · retrying",
        "settings_changed": "Edited",
        "settings_guide": "Type a combination such as Ctrl+Shift+F. Use A–Z, 0–9 or F1–F24.",
        "engine_auto": "Auto · prefer RapidOCR",
        "privacy_note": "Privacy changes take effect immediately. All sources default to off.",
        "ime_missing": "IME support unavailable. Your preference is preserved.",
        "ime_dep": "Only active when keyboard recording is on.",
        "start_off": "Off",
        "start_standard": "Standard",
        "start_admin": "Administrator",
        "start_hint": "Launch at sign-in. Administrator mode requires system approval.",
        "start_check": "Approval requested. Reopen this tab to check the result.",
        "start_conflict": "Two startup options are set. Choose one.",
        "ocr_busy": "The engine is still busy. Try again shortly.",
        "btn_find": "Find",
        "btn_copy_text": "Copy text",
        "btn_copy_full": "Copy all",
        "btn_previous": "Previous",
        "btn_next": "Next",
        "sel_drag": "Drag to select",
        "close_unsaved": "Some off switches could not be saved. Recording may resume after restarting. Close Settings anyway?",
        "quit_unsaved": "Some off switches were not saved. Recording may resume on restart. Quit anyway? Choose No to retry from Privacy.",
    },
}


def _load_lang():
    try:
        with open(LANG_CONFIG_FILE, "r", encoding="utf-8") as f:
            v = json.load(f).get("lang", "zh")
            return v if v in _I18N else "zh"
    except Exception:
        return "zh"


def _save_lang(lang):
    _atomic_write_json(LANG_CONFIG_FILE, {"lang": lang})


LANG = _load_lang()

_lang_listeners = []  # 切语言时需刷新的回调


def t(key, **kw):
    txt = _I18N.get(LANG, _I18N["zh"]).get(key)
    if txt is None:
        txt = _I18N["zh"].get(key, key)
    if kw:
        try:
            return txt.format(**kw)
        except Exception:
            return txt
    return txt


def set_lang(new_lang):
    global LANG
    if new_lang not in _I18N or new_lang == LANG:
        return
    _save_lang(new_lang)
    LANG = new_lang
    for cb in list(_lang_listeners):
        try:
            cb()
        except Exception:
            pass


def register_lang_listener(cb):
    _lang_listeners.append(cb)


def unregister_lang_listener(cb):
    try:
        _lang_listeners.remove(cb)
    except ValueError:
        pass


# ============================================================
#                   工具：IME 状态检测
# ============================================================
def _get_ime_active():
    """判断前景窗口是否处于 CJK IME 输入模式（开状态）"""
    try:
        user32 = ctypes.windll.user32
        imm32 = ctypes.windll.imm32
        hwnd = user32.GetForegroundWindow()
        if not hwnd:
            return False
        tid = user32.GetWindowThreadProcessId(hwnd, None)
        hkl = user32.GetKeyboardLayout(tid)
        lang = hkl & 0xFFFF
        if lang not in _CJK_IME_LANG_IDS:
            return False
        himc = imm32.ImmGetContext(hwnd)
        if not himc:
            return False
        try:
            status = imm32.ImmGetOpenStatus(himc)
        finally:
            imm32.ImmReleaseContext(hwnd, himc)
        return bool(status)
    except Exception:
        return False


# ============================================================
#                     KeyLog 存储层
# ============================================================
class KeyLogStore:
    """输入记录持久化。使用 JSONL 追加；按本地日 0 点保留最近 N 天。"""

    def __init__(self, path=KEYLOG_FILE, config_path=KEYLOG_CONFIG_FILE):
        self.path = path
        self.config_path = config_path
        self._lock = threading.Lock()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        self._last_cleanup_day = None
        self.privacy_unsaved = False
        cfg = self._load_config()
        self.retention_days = cfg.get("retention_days", KEYLOG_RETENTION_DAYS_DEFAULT)
        # 隐私 opt-in：默认关闭，仅在设置中主动启用
        self.keylog_enabled = bool(cfg.get("keylog_enabled", False))
        self.clipboard_enabled = bool(cfg.get("clipboard_enabled", False))
        self.uia_enabled = bool(cfg.get("uia_enabled", False))

    # ---- config 读写：保留老字段，新字段渐进式追加 ----
    def _load_config(self):
        try:
            if os.path.exists(self.config_path):
                with open(self.config_path, "r", encoding="utf-8") as f:
                    raw = json.load(f)
                if isinstance(raw, dict):
                    d = int(raw.get("retention_days", KEYLOG_RETENTION_DAYS_DEFAULT))
                    if d not in KEYLOG_RETENTION_CHOICES:
                        d = KEYLOG_RETENTION_DAYS_DEFAULT
                    return {
                        "retention_days": d,
                        "keylog_enabled": raw.get("keylog_enabled") is True,
                        "clipboard_enabled": raw.get("clipboard_enabled") is True,
                        "uia_enabled": raw.get("uia_enabled") is True,
                    }
        except Exception:
            pass
        return {
            "retention_days": KEYLOG_RETENTION_DAYS_DEFAULT,
            "keylog_enabled": False,
            "clipboard_enabled": False,
            "uia_enabled": False,
        }

    def _save_config(self, **changes):
        data = {
            "retention_days": self.retention_days,
            "keylog_enabled": self.keylog_enabled,
            "clipboard_enabled": self.clipboard_enabled,
            "uia_enabled": self.uia_enabled,
        }
        data.update(changes)
        _atomic_write_json(self.config_path, data)
        self.privacy_unsaved = False

    def _set_privacy(self, field, on):
        # Stop immediately. Never start a new source when consent cannot be saved.
        if not on:
            setattr(self, field, False)
        try:
            self._save_config(**{field: bool(on)})
        except OSError:
            if not on:
                self.privacy_unsaved = True
            raise
        setattr(self, field, bool(on))

    def set_keylog_enabled(self, on):
        self._set_privacy("keylog_enabled", on)

    def set_clipboard_enabled(self, on):
        self._set_privacy("clipboard_enabled", on)

    def set_uia_enabled(self, on):
        self._set_privacy("uia_enabled", on)

    def set_retention_days(self, days):
        if days not in KEYLOG_RETENTION_CHOICES or days == self.retention_days:
            return
        self._save_config(retention_days=days)
        self.retention_days = days
        threading.Thread(target=self.cleanup, daemon=True).start()

    def clear_all(self):
        with self._lock:
            try:
                os.remove(self.path)
            except FileNotFoundError:
                pass

    def _cutoff_ts(self):
        # 保留：从今日 0 点往前 retention_days 天起算
        now = datetime.now()
        today0 = now.replace(hour=0, minute=0, second=0, microsecond=0)
        cutoff = today0 - timedelta(days=self.retention_days)
        return cutoff.timestamp()

    def append(self, kind, text):
        if not text and kind != "clip":
            return
        # 默认关闭，仅在独立设置页主动启用。
        if kind in ("key", "ime") and not self.keylog_enabled:
            return
        if kind == "ime" and not self.uia_enabled:
            return
        if kind == "clip" and not self.clipboard_enabled:
            return
        rec = {"ts": time.time(), "kind": kind, "text": text}
        with self._lock:
            try:
                with open(self.path, "a", encoding="utf-8", newline="") as f:
                    f.write(json.dumps(rec, ensure_ascii=False) + "\n")
            except Exception:
                pass
        # 每小时最多整理一次（按日切）
        today = datetime.now().date()
        if self._last_cleanup_day != today:
            self._last_cleanup_day = today
            threading.Thread(target=self.cleanup, daemon=True).start()

    def cleanup(self):
        """就地重写日志文件，剔除过期记录。"""
        cutoff = self._cutoff_ts()
        with self._lock:
            if not os.path.exists(self.path):
                return
            tmp = None
            kept = 0
            try:
                fd, tmp = tempfile.mkstemp(
                    prefix=os.path.basename(self.path) + ".cleanup.",
                    suffix=".tmp",
                    dir=os.path.dirname(os.path.abspath(self.path)),
                )
                os.close(fd)
                with open(self.path, "r", encoding="utf-8") as fi, \
                     open(tmp, "w", encoding="utf-8", newline="") as fo:
                    for line in fi:
                        line = line.strip()
                        if not line:
                            continue
                        try:
                            r = json.loads(line)
                        except Exception:
                            continue
                        if r.get("ts", 0) >= cutoff:
                            fo.write(json.dumps(r, ensure_ascii=False) + "\n")
                            kept += 1
                os.replace(tmp, self.path)
            except Exception:
                try:
                    if tmp and os.path.exists(tmp):
                        os.remove(tmp)
                except Exception:
                    pass

    @staticmethod
    def _approx_record_len(rec):
        text = rec.get("text", "") or ""
        if rec.get("kind") == "clip":
            return len(text) + 60
        if rec.get("kind") == "key" and text.startswith("[*") and text.endswith("]"):
            return 0
        return len(text)

    def load_page_before(self, end_offset=None, target_chars=KEYLOG_CHUNK_CHARS,
                         max_records=KEYLOG_PAGE_MAX_RECORDS):
        """Read one bounded page ending before *end_offset* without loading all JSONL."""
        cutoff = self._cutoff_ts()
        with self._lock:
            try:
                with open(self.path, "rb") as f:
                    file_size = f.seek(0, os.SEEK_END)
                    end = file_size if end_offset is None else max(0, min(int(end_offset), file_size))
                    pos = end
                    data = b""
                    parsed = []
                    while pos > 0:
                        start = max(0, pos - 65536)
                        f.seek(start)
                        data = f.read(pos - start) + data
                        pos = start
                        lines = data.splitlines(keepends=True)
                        if pos > 0 and lines:
                            lines = lines[1:]
                        parsed = []
                        newest_ts = None
                        cursor = len(data) - sum(len(x) for x in lines)
                        for raw in lines:
                            line_start = pos + cursor
                            cursor += len(raw)
                            try:
                                rec = json.loads(raw.decode("utf-8").strip())
                            except Exception:
                                continue
                            rec_ts = rec.get("ts", 0)
                            newest_ts = rec_ts if newest_ts is None else max(newest_ts, rec_ts)
                            if rec_ts >= cutoff:
                                parsed.append((line_start, rec))
                        if newest_ts is not None and newest_ts < cutoff:
                            return [], 0, False
                        visible = 0
                        used = 0
                        for _, rec in reversed(parsed):
                            visible += self._approx_record_len(rec)
                            used += 1
                            if visible >= target_chars or used >= max_records:
                                break
                        if visible >= target_chars or used >= max_records or pos == 0:
                            break
                    selected = []
                    visible = 0
                    for line_start, rec in reversed(parsed):
                        if selected and (visible >= target_chars or len(selected) >= max_records):
                            break
                        selected.append((line_start, rec))
                        visible += self._approx_record_len(rec)
                    selected.reverse()
                    if not selected:
                        return [], 0, False
                    before = selected[0][0]
                    return [rec for _, rec in selected], before, before > 0
            except FileNotFoundError:
                return [], 0, False

    @staticmethod
    def format_records(recs):
        """
        - 连续 key/ime → 首尾相接一坨字符串
        - clip → 单独一段
        - 同一 token 连续 >= 5 次 → 压缩为 TOKEN*n（包括单字符 token，
          如 aaaaa → a*5）
        """
        RUN_THRESHOLD = 5

        def flush_buf(tokens):
            if not tokens:
                return ""
            out = []
            i = 0
            n = len(tokens)
            while i < n:
                j = i + 1
                while j < n and tokens[j] == tokens[i]:
                    j += 1
                run = j - i
                tok = tokens[i]
                if run >= RUN_THRESHOLD:
                    out.append(f"{tok}*{run}")
                else:
                    out.append(tok * run)
                i = j
            return "".join(out)

        out_parts = []
        buf = []
        for r in recs:
            kind = r.get("kind")
            text = r.get("text", "") or ""
            if kind in ("key", "ime"):
                buf.append(text)
            elif kind == "clip":
                if buf:
                    out_parts.append(flush_buf(buf))
                    buf = []
                ts = r.get("ts", 0)
                try:
                    if LANG == "en":
                        # 英文标准：月日时分秒 (e.g. Jul 12 22:20:33)
                        hh = datetime.fromtimestamp(ts).strftime("%b %d %H:%M:%S")
                    else:
                        hh = datetime.fromtimestamp(ts).strftime("%m-%d %H:%M:%S")
                except Exception:
                    hh = "?"
                clip_label = "Clipboard" if LANG == "en" else "剪贴板"
                out_parts.append(
                    f"\n\n───[{clip_label} {hh}]───\n{text}\n───[/{clip_label}]───\n\n"
                )
        if buf:
            out_parts.append(flush_buf(buf))
        return "".join(out_parts)

    def build_copy_text(self, max_chars=KEYLOG_COPY_MAX_CHARS):
        """Stream JSONL into bounded copy text without retaining record objects."""
        cutoff = self._cutoff_ts()
        parts = []
        char_count = 0
        run_token = None
        run_count = 0

        def emit(value):
            nonlocal char_count
            if not value:
                return
            char_count += len(value)
            if char_count > max_chars:
                raise ValueError("copy text too large")
            parts.append(value)

        def flush_run():
            nonlocal run_token, run_count
            if run_token is None:
                return
            if run_count >= 5:
                emit(f"{run_token}*{run_count}")
            else:
                emit(run_token * run_count)
            run_token = None
            run_count = 0

        with self._lock:
            if not os.path.exists(self.path):
                return ""
            with open(self.path, "r", encoding="utf-8") as f:
                for line in f:
                    try:
                        rec = json.loads(line)
                    except Exception:
                        continue
                    if rec.get("ts", 0) < cutoff:
                        continue
                    kind = rec.get("kind")
                    text = rec.get("text", "") or ""
                    if kind in ("key", "ime"):
                        if kind == "key" and text.startswith("[*") and text.endswith("]"):
                            continue
                        if text == run_token:
                            run_count += 1
                        else:
                            flush_run()
                            run_token = text
                            run_count = 1
                    elif kind == "clip":
                        flush_run()
                        try:
                            stamp = datetime.fromtimestamp(rec.get("ts", 0)).strftime(
                                "%b %d %H:%M:%S" if LANG == "en" else "%m-%d %H:%M:%S"
                            )
                        except Exception:
                            stamp = "?"
                        label = "Clipboard" if LANG == "en" else "剪贴板"
                        emit(f"\n\n───[{label} {stamp}]───\n{text}\n───[/{label}]───\n\n")
                flush_run()
        return "".join(parts)


# ============================================================
#              KeyHooker（键盘 + 快捷键 → key 事件）
# ============================================================
# 特殊键映射：keyboard 库返回的 name → 标签
# 注意：所有标签统一 `[*xxx]` 前缀，避免和源代码/终端里的普通 `[xxx]` 语法碰撞
_SPECIAL_KEY_LABELS = {
    "backspace": "[*退格]",
    "delete": "[*Del]",
    "enter": "[*Enter]",
    "tab": "[*Tab]",
    "esc": "[*Esc]",
    "space": " ",
    "up": "[*↑]",
    "down": "[*↓]",
    "left": "[*←]",
    "right": "[*→]",
    "home": "[*Home]",
    "end": "[*End]",
    "page up": "[*PgUp]",
    "page down": "[*PgDn]",
    "insert": "[*Ins]",
    "print screen": "[*PrtSc]",
    "caps lock": "[*CapsLock]",
    "num lock": "[*NumLock]",
    "scroll lock": "[*ScrLk]",
    "pause": "[*Pause]",
    "menu": "[*Menu]",
}
# 修饰键集合（判断快捷键组合）
_MOD_KEYS = {
    "ctrl", "left ctrl", "right ctrl",
    "alt", "left alt", "right alt", "alt gr",
    "shift", "left shift", "right shift",
    "windows", "left windows", "right windows",
    "cmd", "left cmd", "right cmd",
}


def _is_cjk(s):
    """列中的字符全部为 CJK / 中日韩全角标点时返回 True。空串返回 False。"""
    return bool(s) and all(
        '\u3000' <= c <= '\u9fff' or
        '\uff00' <= c <= '\uffef' or
        '\u3400' <= c <= '\u4dbf'
        for c in s
    )


def _canonical_mod(name):
    n = name.lower()
    if n in ("ctrl", "left ctrl", "right ctrl"):
        return "ctrl"
    if n in ("alt", "left alt", "right alt", "alt gr"):
        return "alt"
    if n in ("shift", "left shift", "right shift"):
        return "shift"
    if n in ("windows", "left windows", "right windows", "cmd",
             "left cmd", "right cmd"):
        return "win"
    return None


class KeyHooker:
    ASCII_FLUSH_DELAY = 1.5   # IME 关闭时字母/数字入 log 的延迟（真英文输入）
    IME_DROP_TIMEOUT = 8.0    # IME 活跃时入 buf 的字符，超时未被 UIA discard 则丢弃（拼音码）
    IME_STATE_CACHE_SEC = 0.25

    def __init__(self, store, app):
        self.store = store
        self.app = app
        self._active_mods = set()
        # buf entries: (ts, ch, ime_active_at_press)
        self._ascii_buf = []
        self._ascii_lock = threading.Lock()
        self._flush_stop = threading.Event()
        self._flush_thread = None
        self._ime_cache = False
        self._ime_cache_ts = 0.0
        # 单调递增的按键计数器：供 UIAWatcher 判断“真的有人在敊键”（只统计非修饰键的 down）
        self._press_count = 0
        self._last_press_monotonic = 0.0

    def get_press_count(self):
        return self._press_count

    def had_recent_press(self, max_age=3.0):
        return (time.monotonic() - self._last_press_monotonic) <= max_age

    def _cached_ime_state(self):
        now = time.time()
        if now - self._ime_cache_ts < self.IME_STATE_CACHE_SEC:
            return self._ime_cache
        try:
            self._ime_cache = _get_ime_active()
        except Exception:
            self._ime_cache = False
        self._ime_cache_ts = now
        return self._ime_cache

    def start(self):
        keyboard.hook(self._on_event, suppress=False)
        self._flush_thread = threading.Thread(target=self._flush_loop, daemon=True)
        self._flush_thread.start()

    def stop(self):
        self._flush_stop.set()
        # 退出时将缓冲全部刷入
        self._flush_pending(force=True)

    def discard_ascii_buffer(self):
        """UIA 捕获到 IME 提交时调用：丢弃尚未刷入的拼音码"""
        with self._ascii_lock:
            self._ascii_buf.clear()

    def _flush_pending(self, force=False):
        now = time.time()
        to_flush = []
        with self._ascii_lock:
            keep = []
            for item in self._ascii_buf:
                ts, ch, ime_on = item
                age = now - ts
                if force:
                    # 退出/需要强制 flush：非 IME 写入，IME 时丢弃
                    if not ime_on:
                        to_flush.append((ts, ch))
                    continue
                if ime_on:
                    # IME 活跃期待到 UIA discard；超时则当拼音码丢弃
                    if age >= self.IME_DROP_TIMEOUT:
                        continue  # drop
                    keep.append(item)
                else:
                    if age >= self.ASCII_FLUSH_DELAY:
                        to_flush.append((ts, ch))
                    else:
                        keep.append(item)
            self._ascii_buf = keep
        for ts, ch in to_flush:
            self.store.append("key", ch)

    def _flush_loop(self):
        while not self._flush_stop.wait(0.2):
            try:
                self._flush_pending(force=False)
            except Exception:
                pass

    def _on_event(self, event):
        if not self.store.keylog_enabled:
            with self._ascii_lock:
                self._ascii_buf.clear()
            self._active_mods.clear()
            return
        try:
            name = (event.name or "").lower()
        except Exception:
            return
        etype = event.event_type

        # 维护修饰键状态
        mod = _canonical_mod(name)
        if mod is not None:
            if etype == "down":
                self._active_mods.add(mod)
            elif etype == "up":
                self._active_mods.discard(mod)
            return

        if etype != "down":
            return

        # 非修饰键的 keydown → 计数 +1（供 UIAWatcher 作“输入人证”）
        self._press_count += 1
        self._last_press_monotonic = time.monotonic()

        # 任何非 ascii 事件到达：先把 buffer 里的字母/数字刷到磁盘，保证时序
        # （仅当下一行将写入非 ascii 标签时才需要）
        modifier_no_shift = {m for m in self._active_mods if m != "shift"}

        # 快捷键组合：Ctrl / Alt / Win 与主键一起按下
        if modifier_no_shift:
            key_repr = self._pretty_main_key(name)
            if key_repr is None:
                return
            parts = []
            if "ctrl" in self._active_mods:
                parts.append("Ctrl")
            if "alt" in self._active_mods:
                parts.append("Alt")
            if "shift" in self._active_mods:
                parts.append("Shift")
            if "win" in self._active_mods:
                parts.append("Win")
            parts.append(key_repr)
            self._flush_pending(force=True)
            self.store.append("key", "[*" + "+".join(parts) + "]")
            return

        # 特殊键标签
        if name in _SPECIAL_KEY_LABELS:
            self._flush_pending(force=True)
            self.store.append("key", _SPECIAL_KEY_LABELS[name])
            return

        # 功能键 F1-F24
        if re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", name):
            self._flush_pending(force=True)
            self.store.append("key", f"[*{name.upper()}]")
            return

        # 打印字符
        ch = event.name
        if ch and len(ch) == 1 and ch.isprintable():
            if ch.isalpha() and "shift" in self._active_mods:
                ch = ch.upper()
            if ch.isalpha() or ch.isdigit():
                # 可能是 IME 拼音码/选词：先入缓冲，同时记录此刻 IME 状态
                ime_on = self._cached_ime_state()
                with self._ascii_lock:
                    self._ascii_buf.append((time.time(), ch, ime_on))
                return
            # 标点/符号——直接写入，先 flush 保证序
            self._flush_pending(force=True)
            self.store.append("key", ch)
            return
        # 其他未识别键 —— 忽略

    def _pretty_main_key(self, name):
        if not name:
            return None
        if name in _SPECIAL_KEY_LABELS:
            # 用去掉方括号 + 前缀 * 的可读名
            return _SPECIAL_KEY_LABELS[name].strip("[]*") or name
        if re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", name):
            return name.upper()
        if len(name) == 1:
            return name.upper() if name.isalpha() else name
        # 例如 "num 0" 之类
        return name


# ============================================================
#          ClipboardWatcher（轮询 sequence number）
# ============================================================
# 全局只有一个 ClipboardWatcher（由 ScreenSearchApp 创建），
# 任意位置要写剪贴板时，先调 suppress_clipboard(text) 告诉它 "这块内容不要记入日志"。
_CLIP_WATCHER_REF = None


def suppress_clipboard(text):
    """告诉全局剪贴板监听器下一次自己写入的 text 不要记入日志。未启动时静默忽略。"""
    w = _CLIP_WATCHER_REF
    if w is not None:
        try:
            w.suppress_next(text)
        except Exception:
            pass


class ClipboardWatcher(threading.Thread):
    CF_UNICODETEXT = 13

    def __init__(self, store):
        super().__init__(daemon=True)
        self.store = store
        self._stop = threading.Event()
        self._last_seq = None
        # 自记录抑制：当本程序自己写入剪贴板（复制日志/选区）时，先记下预期文本，
        # 下一次 sequence 变化如果内容匹配则丢弃，避免 “复制全部” 后又把自己再记一次。
        self._suppress_lock = threading.Lock()
        self._suppress_texts = []  # list[tuple[float, str]]：(expires_at, text)
        # 64 位下 HANDLE/LPVOID 必须显式声明，否则被截为 32 位 0
        u32 = ctypes.windll.user32
        k32 = ctypes.windll.kernel32
        u32.OpenClipboard.argtypes = [wt.HWND]
        u32.OpenClipboard.restype = wt.BOOL
        u32.CloseClipboard.argtypes = []
        u32.CloseClipboard.restype = wt.BOOL
        u32.GetClipboardData.argtypes = [wt.UINT]
        u32.GetClipboardData.restype = wt.HANDLE
        u32.GetClipboardSequenceNumber.argtypes = []
        u32.GetClipboardSequenceNumber.restype = wt.DWORD
        k32.GlobalLock.argtypes = [wt.HANDLE]
        k32.GlobalLock.restype = ctypes.c_void_p
        k32.GlobalUnlock.argtypes = [wt.HANDLE]
        k32.GlobalUnlock.restype = wt.BOOL
        k32.GlobalSize.argtypes = [wt.HANDLE]
        k32.GlobalSize.restype = ctypes.c_size_t

    def stop(self):
        self._stop.set()

    def suppress_next(self, text):
        """告诉 watcher：接下来会有一次剪贴板变化，内容就是 text，不要记入日志。
        有效期 3 秒，避免卡住真人后续复制。"""
        if not text:
            return
        # 归一化：Windows 剪贴板往返可能把 \n 换成 \r\n，比较时统一去 \r
        expected = text.replace("\r\n", "\n").replace("\r", "\n")
        now = time.monotonic()
        with self._suppress_lock:
            self._suppress_texts = [(t, s) for (t, s) in self._suppress_texts if t > now]
            self._suppress_texts.append((now + 3.0, expected))

    def _consume_suppress(self, text):
        if not text:
            return False
        # 归一化：与 suppress_next 一致，去掉 \r 后再比较
        norm = text.replace("\r\n", "\n").replace("\r", "\n")
        now = time.monotonic()
        with self._suppress_lock:
            new_list = []
            hit = False
            for expires, expected in self._suppress_texts:
                if expires <= now:
                    continue
                if not hit and expected == norm:
                    hit = True
                    continue
                new_list.append((expires, expected))
            self._suppress_texts = new_list
            return hit

    def _read_text(self):
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        opened = False
        try:
            if not user32.OpenClipboard(None):
                return None
            opened = True
            handle = user32.GetClipboardData(self.CF_UNICODETEXT)
            if not handle:
                return None
            ptr = kernel32.GlobalLock(handle)
            if not ptr:
                return None
            try:
                size_bytes = int(kernel32.GlobalSize(handle))
                if size_bytes <= 0:
                    return None
                max_chars = min(
                    CLIPBOARD_MAX_CHARS,
                    max(0, size_bytes // ctypes.sizeof(ctypes.c_wchar)),
                )
                text = ctypes.wstring_at(ptr, max_chars).split("\x00", 1)[0]
            finally:
                kernel32.GlobalUnlock(handle)
            return text
        except Exception:
            return None
        finally:
            if opened:
                try:
                    user32.CloseClipboard()
                except Exception:
                    pass

    def run(self):
        user32 = ctypes.windll.user32
        try:
            self._last_seq = user32.GetClipboardSequenceNumber()
        except Exception:
            self._last_seq = 0
        while not self._stop.is_set():
            try:
                seq = user32.GetClipboardSequenceNumber()
                if seq != self._last_seq:
                    self._last_seq = seq
                    if not self.store.clipboard_enabled:
                        self._stop.wait(0.25)
                        continue
                    text = self._read_text()
                    if text:
                        # 本程序自己写的剪贴板（复制日志/选区）不记入，避免自循环
                        if self._consume_suppress(text):
                            continue
                        if len(text) >= CLIPBOARD_MAX_CHARS:
                            text = text[:CLIPBOARD_MAX_CHARS] + "…（截断）"
                        self.store.append("clip", text)
            except Exception:
                pass
            self._stop.wait(0.25)


# ============================================================
#      UIAWatcher（焦点控件 Value diff → 抓 IME 中文提交）
# ============================================================
# UIA 依赖探测（comtypes + uiautomation），惰性缓存一次
_UIA_AVAILABLE = None


def uia_available():
    global _UIA_AVAILABLE
    if _UIA_AVAILABLE is not None:
        return _UIA_AVAILABLE
    try:
        import comtypes  # noqa: F401
        import uiautomation  # noqa: F401
        _UIA_AVAILABLE = True
    except Exception:
        _UIA_AVAILABLE = False
    return _UIA_AVAILABLE


class UIAWatcher(threading.Thread):
    """
    低频轮询前台焦点控件的 Value / Text，若新增内容里包含 CJK 段落，
    把这些 CJK 段追加到日志。避开把普通英文重复记录。
    """
    CJK_RE = re.compile(
        r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff\U00020000-\U0002ffff"
        r"\u3040-\u309f\u30a0-\u30ff\uff00-\uffef]+"
    )

    def __init__(self, store, key_hooker=None):
        super().__init__(daemon=True)
        self.store = store
        self.key_hooker = key_hooker
        self._stop = threading.Event()

    def stop(self):
        self._stop.set()

    def _get_value(self, ctrl):
        # 尝试多种模式取当前文本
        try:
            vp = ctrl.GetValuePattern()
            v = vp.Value
            if v is not None:
                return v
        except Exception:
            pass
        try:
            tp = ctrl.GetTextPattern()
            v = tp.DocumentRange.GetText(-1)
            if v is not None:
                return v
        except Exception:
            pass
        try:
            lp = ctrl.GetLegacyIAccessiblePattern()
            v = lp.Value
            if v is not None:
                return v
        except Exception:
            pass
        return None

    def _get_placeholder(self, ctrl):
        """尝试拿控件的 placeholder / help text（若有）。"""
        try:
            v = getattr(ctrl, "HelpText", None)
            if v:
                return v
        except Exception:
            pass
        return None

    def run(self):
        # COM 初始化（STA）
        try:
            import comtypes
            try:
                comtypes.CoInitializeEx(0)  # 0 = STA
            except Exception:
                pass
        except Exception:
            pass

        try:
            import uiautomation as auto
        except Exception:
            return

        last_ctrl_key = None
        last_value = ""
        last_press_count = 0
        # 以控件 RuntimeId 为键的最近提交去重：{(rid, seg_text): expires_at}
        recent_commits = {}
        get_press = self.key_hooker.get_press_count if self.key_hooker else (lambda: 0)
        had_recent_press = self.key_hooker.had_recent_press if self.key_hooker else (lambda max_age=3.0: False)

        while not self._stop.is_set():
            if not (self.store.keylog_enabled and self.store.uia_enabled):
                last_ctrl_key = None
                last_value = ""
                last_press_count = get_press()
                recent_commits.clear()
                self._stop.wait(0.4)
                continue
            try:
                ctrl = auto.GetFocusedControl()
                if ctrl is None:
                    self._stop.wait(0.4)
                    continue
                try:
                    # RuntimeId 是 UIA 对控件实例的唯一标识（tuple[int]），
                    # 比 hwnd/name 更稳：同一控件在编辑时 Name 会变，但 RuntimeId 不变。
                    rid = None
                    try:
                        rid = tuple(ctrl.GetRuntimeId() or ())
                    except Exception:
                        rid = None
                    ck = rid if rid else (
                        ctrl.ControlTypeName,
                        ctrl.AutomationId or "",
                        ctrl.Name or "",
                        ctrl.NativeWindowHandle,
                    )
                except Exception:
                    ck = None
                val = self._get_value(ctrl) or ""

                if ck != last_ctrl_key:
                    last_ctrl_key = ck
                    last_value = val
                    last_press_count = get_press()
                    self._stop.wait(0.35)
                    continue

                if val != last_value:
                    cur_press = get_press()
                    press_advanced = cur_press > last_press_count
                    # Programmatic updates and incoming messages must not be logged.
                    # A short recent-key window still permits mouse-selected IME candidates.
                    if not press_advanced and not had_recent_press(3.0):
                        last_value = val
                        last_press_count = cur_press
                        self._stop.wait(0.35)
                        continue

                    # 找共同前缀（增量 diff）
                    n = 0
                    m = min(len(val), len(last_value))
                    while n < m and val[n] == last_value[n]:
                        n += 1
                    # [2026-07-13 diag] 二号嫌犯 len<rebase 暂时关闭。
                    # 本意：网页自动填充撤销回退 val 变短，不当新输入。
                    # 副作用：IME 上屏 "baizheshichen"(13)→"白折时辰"(4)，
                    # 4<13 直接 rebase，"白折时辰"永远不进 log。这是本次主凶。
                    # if len(val) < len(last_value):
                    #     last_value = val
                    #     last_press_count = cur_press
                    #     self._stop.wait(0.35)
                    #     continue
                    added = val[n:]
                    last_value = val
                    last_press_count = cur_press

                    if added:
                        # 防御：新增内容恰好等于 placeholder / HelpText → 略过
                        placeholder = self._get_placeholder(ctrl)
                        if placeholder and added.strip() == placeholder.strip():
                            self._stop.wait(0.35)
                            continue

                        # 只吸收其中的 CJK / 假名 / 全角段
                        cjk_segs = self.CJK_RE.findall(added)
                        # 只要新增内容非纯拉丁字母数字（含 CJK/假名/全角标点/emoji）
                        # 都当作 IME 提交信号，丢掉 ascii buf 里的拼音码
                        has_non_ascii = any(ord(c) > 127 for c in added)
                        if (cjk_segs or has_non_ascii) and self.key_hooker is not None:
                            try:
                                self.key_hooker.discard_ascii_buffer()
                            except Exception:
                                pass
                        for seg in cjk_segs:
                            if not seg:
                                continue
                            # 去重：同一控件上 2 秒内重复提交同一段 CJK 文本 → 丢弃
                            rid_key = (ck, seg)
                            now = time.monotonic()
                            # 清理过期
                            recent_commits = {k: exp for k, exp in recent_commits.items() if exp > now}
                            if rid_key in recent_commits:
                                continue
                            recent_commits[rid_key] = now + 2.0
                            self.store.append("ime", seg)
            except Exception:
                pass
            self._stop.wait(0.35)


# ============================================================
#                 内置文本编辑器
# ============================================================
def _count_document_characters(content):
    """统计非空白字符，作为中英文通用的字数。"""
    return sum(1 for char in content if not char.isspace())


def _write_text_document(path, content, encoding="utf-8"):
    """Encode completely before touching the destination, even on Save As."""
    payload = content.encode(encoding)
    if encoding == "utf-16-be":
        payload = codecs.BOM_UTF16_BE + payload
    target = os.path.realpath(path)
    directory = os.path.dirname(target)
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=directory, prefix=".note-", suffix=".tmp",
                                         delete=False) as handle:
            temp = handle.name
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp, target)
        temp = None
    finally:
        if temp:
            try:
                os.unlink(temp)
            except FileNotFoundError:
                pass


def _read_text_document(path):
    """读取常见 Windows 文本编码，返回 (content, encoding)。"""
    with open(path, "rb") as handle:
        raw = handle.read()

    if raw.startswith(codecs.BOM_UTF8):
        return raw.decode("utf-8-sig"), "utf-8-sig"
    if raw.startswith(codecs.BOM_UTF16_BE):
        return raw[2:].decode("utf-16-be"), "utf-16-be"
    if raw.startswith(codecs.BOM_UTF16_LE):
        return raw.decode("utf-16"), "utf-16"

    candidates = ["utf-8"]
    if os.name == "nt":
        candidates.append("mbcs")
    candidates.append("gb18030")
    last_error = None
    for encoding in candidates:
        try:
            return raw.decode(encoding), encoding
        except (LookupError, UnicodeDecodeError) as exc:
            last_error = exc
    raise UnicodeError(str(last_error or "unsupported text encoding"))


def _load_editor_state(path=EDITOR_STATE_FILE):
    try:
        with open(path, "r", encoding="utf-8") as handle:
            state = json.load(handle)
        geometry = state.get("geometry", {})
        keys = ("x", "y", "width", "height")
        if all(isinstance(geometry.get(key), int) for key in keys):
            result = {key: int(geometry[key]) for key in keys}
            if isinstance(geometry.get("dpi"), int):
                result["dpi"] = max(48, int(geometry["dpi"]))
            return result
    except Exception:
        pass
    return None


def _save_editor_state(geometry, path=EDITOR_STATE_FILE):
    data = {"geometry": {
        key: int(geometry[key]) for key in ("x", "y", "width", "height")
    }}
    if "dpi" in geometry:
        data["geometry"]["dpi"] = max(48, int(geometry["dpi"]))
    _atomic_write_json(path, data)


def _scaled_editor_metrics(screen_height):
    """以 2560×1440 为基准，按右上角锚点等比缩放窗口。"""
    scale = max(0.25, float(screen_height) / TEXT_EDITOR_REFERENCE_HEIGHT)
    width = max(1, round(TEXT_EDITOR_WIDTH * scale))
    height = max(1, round(TEXT_EDITOR_HEIGHT * scale))
    right = round(TEXT_EDITOR_RIGHT * scale)
    return {
        "scale": scale,
        "right": right,
        "x": right - width,
        "y": round(TEXT_EDITOR_Y * scale),
        "width": width,
        "height": height,
    }


def _scaled_editor_geometry(virtual_bounds, screen_height):
    """计算缩放后的 Tk geometry，严格保留指定的虚拟桌面坐标。"""
    del virtual_bounds  # 坐标可指向当前会话不可见的右侧副屏，不做单屏夹取。
    metrics = _scaled_editor_metrics(screen_height)
    return (
        f"{metrics['width']}x{metrics['height']}"
        f"{metrics['x']:+d}{metrics['y']:+d}",
        metrics["scale"],
    )


def _scroll_thumb_color(opacity=TEXT_EDITOR_SCROLL_OPACITY):
    """将深灰滑块按指定不透明度与白色背景预混合。"""
    opacity = min(1.0, max(0.0, float(opacity)))
    channel = round(90 * opacity + 255 * (1.0 - opacity))
    return f"#{channel:02x}{channel:02x}{channel:02x}"


def _virtual_screen_metrics(win):
    """返回虚拟桌面边界和主屏物理高度。"""
    try:
        user32 = ctypes.windll.user32
        left = int(user32.GetSystemMetrics(76))
        top = int(user32.GetSystemMetrics(77))
        width = int(user32.GetSystemMetrics(78))
        height = int(user32.GetSystemMetrics(79))
        primary_height = int(user32.GetSystemMetrics(1))
        if width <= 0 or height <= 0 or primary_height <= 0:
            raise OSError("GetSystemMetrics failed")
        return (left, top, left + width, top + height), primary_height
    except Exception:
        width = win.winfo_screenwidth()
        height = win.winfo_screenheight()
        return (0, 0, width, height), height


class _EDITOR_RECT(ctypes.Structure):
    _fields_ = [
        ("left", ctypes.c_long), ("top", ctypes.c_long),
        ("right", ctypes.c_long), ("bottom", ctypes.c_long),
    ]


class _EDITOR_MONITORINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD), ("rcMonitor", _EDITOR_RECT),
        ("rcWork", _EDITOR_RECT), ("dwFlags", wt.DWORD),
    ]


def _monitor_bounds_at_cursor():
    """Return the physical bounds of the display containing the cursor."""
    user32 = ctypes.windll.user32
    point = wt.POINT()
    if not user32.GetCursorPos(ctypes.byref(point)):
        raise OSError("GetCursorPos failed")
    monitor = user32.MonitorFromPoint(point, 2)
    if not monitor:
        raise OSError("MonitorFromPoint failed")
    info = _EDITOR_MONITORINFO()
    info.cbSize = ctypes.sizeof(_EDITOR_MONITORINFO)
    if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        raise OSError("GetMonitorInfoW failed")
    rect = info.rcMonitor
    return rect.left, rect.top, rect.right, rect.bottom


def _place_ocr_window(win, x, y, width, height):
    """Place a Tk top-level at absolute virtual-desktop coordinates."""
    win.geometry(f"{width}x{height}+0+0")
    win.update_idletasks()
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
    user32.SetWindowPos.argtypes = [
        wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wt.UINT,
    ]
    user32.SetWindowPos.restype = wt.BOOL
    hwnd = user32.GetAncestor(win.winfo_id(), 2)
    if not hwnd or not user32.SetWindowPos(hwnd, None, x, y, width, height, 0x0014):
        raise OSError("SetWindowPos failed")


def _monitor_work_area(win, saved_geometry=None):
    """返回目标显示器工作区和有效 DPI；优先使用已保存窗口所在屏。"""
    try:
        user32 = ctypes.windll.user32
        user32.MonitorFromRect.argtypes = [ctypes.POINTER(_EDITOR_RECT), wt.DWORD]
        user32.MonitorFromRect.restype = wt.HANDLE
        monitor = None
        if saved_geometry:
            rect = _EDITOR_RECT(
                saved_geometry["x"], saved_geometry["y"],
                saved_geometry["x"] + saved_geometry["width"],
                saved_geometry["y"] + saved_geometry["height"],
            )
            monitor = user32.MonitorFromRect(ctypes.byref(rect), 2)
        if not monitor:
            point = wt.POINT()
            if not user32.GetCursorPos(ctypes.byref(point)):
                raise OSError("GetCursorPos failed")
            monitor = user32.MonitorFromPoint(point, 2)
        if not monitor:
            raise OSError("MonitorFromPoint failed")

        info = _EDITOR_MONITORINFO()
        info.cbSize = ctypes.sizeof(_EDITOR_MONITORINFO)
        if not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
            raise OSError("GetMonitorInfoW failed")

        dpi = 96
        try:
            shcore = ctypes.windll.shcore
            shcore.GetDpiForMonitor.argtypes = [
                wt.HANDLE, ctypes.c_int,
                ctypes.POINTER(wt.UINT), ctypes.POINTER(wt.UINT),
            ]
            shcore.GetDpiForMonitor.restype = ctypes.c_long
            x_dpi = wt.UINT()
            y_dpi = wt.UINT()
            if shcore.GetDpiForMonitor(
                monitor, 0, ctypes.byref(x_dpi), ctypes.byref(y_dpi)
            ) == 0:
                dpi = max(96, int(x_dpi.value))
        except Exception:
            pass
        work = info.rcWork
        return (work.left, work.top, work.right, work.bottom), dpi
    except Exception:
        bounds, height = _virtual_screen_metrics(win)
        return bounds, max(96, round(96 * height / TEXT_EDITOR_REFERENCE_HEIGHT))


def _copy_image_to_clipboard(image, owner):
    """把 PIL 图片以 CF_DIB 写入 Windows 剪贴板，可直接粘贴到常见应用。"""
    stream = io.BytesIO()
    image.convert("RGB").save(stream, format="BMP")
    _write_clipboard(owner, 8, stream.getvalue()[14:])  # CF_DIB


def _copy_text_to_clipboard(owner, text):
    if not text:
        return False
    text = text.replace("\x00", "")
    payload = text.replace("\r\n", "\n").replace("\n", "\r\n")
    suppress_clipboard(payload)
    _write_clipboard(owner, 13, (payload + "\x00").encode("utf-16-le"))
    return True


def _write_clipboard(owner, fmt, data):
    """Only report success once Windows accepts ownership of the data."""
    user32 = ctypes.windll.user32
    kernel32 = ctypes.windll.kernel32
    user32.OpenClipboard.argtypes = [wt.HWND]
    user32.OpenClipboard.restype = wt.BOOL
    user32.EmptyClipboard.argtypes = []
    user32.EmptyClipboard.restype = wt.BOOL
    user32.SetClipboardData.argtypes = [wt.UINT, wt.HANDLE]
    user32.SetClipboardData.restype = wt.HANDLE
    kernel32.GlobalAlloc.argtypes = [wt.UINT, ctypes.c_size_t]
    kernel32.GlobalAlloc.restype = wt.HANDLE
    kernel32.GlobalLock.argtypes = [wt.HANDLE]
    kernel32.GlobalLock.restype = ctypes.c_void_p
    kernel32.GlobalUnlock.argtypes = [wt.HANDLE]
    kernel32.GlobalUnlock.restype = wt.BOOL
    kernel32.GlobalFree.argtypes = [wt.HANDLE]
    kernel32.GlobalFree.restype = wt.HANDLE

    handle = kernel32.GlobalAlloc(0x0002, len(data))
    if not handle:
        raise MemoryError("GlobalAlloc failed")
    try:
        pointer = kernel32.GlobalLock(handle)
        if not pointer:
            raise MemoryError("GlobalLock failed")
        try:
            ctypes.memmove(pointer, data, len(data))
        finally:
            kernel32.GlobalUnlock(handle)
        hwnd = owner.winfo_id()
        for _attempt in range(4):
            if user32.OpenClipboard(hwnd):
                break
            time.sleep(0.015)
        else:
            raise OSError("OpenClipboard failed")
        try:
            if not user32.EmptyClipboard() or not user32.SetClipboardData(fmt, handle):
                raise OSError("Clipboard write failed")
            handle = None
        finally:
            user32.CloseClipboard()
    finally:
        if handle:
            kernel32.GlobalFree(handle)


def _editor_geometry_for_work_area(work_area, dpi, saved_geometry=None):
    """生成完全位于目标工作区内的物理像素窗口坐标。"""
    left, top, right, bottom = [int(value) for value in work_area]
    work_width = max(1, right - left)
    work_height = max(1, bottom - top)
    scale = max(0.75, float(dpi) / 96.0)
    min_width = min(work_width, max(320, round(420 * scale)))
    min_height = min(work_height, max(260, round(360 * scale)))

    if saved_geometry:
        saved_dpi = max(48, int(saved_geometry.get("dpi", dpi)))
        dpi_ratio = float(dpi) / saved_dpi
        width = max(min_width, round(int(saved_geometry["width"]) * dpi_ratio))
        height = max(min_height, round(int(saved_geometry["height"]) * dpi_ratio))
        x = int(saved_geometry["x"])
        y = int(saved_geometry["y"])
    else:
        width = round(TEXT_EDITOR_WIDTH * scale)
        height = round(TEXT_EDITOR_HEIGHT * scale)
        x = right - width - round(60 * scale)
        y = top + round(TEXT_EDITOR_Y * scale)

    width = min(width, work_width)
    height = min(height, work_height)
    x = min(max(x, left), right - width)
    y = min(max(y, top), bottom - height)
    return {
        "x": x, "y": y, "width": width, "height": height, "scale": scale,
    }


class TextDocumentWindow:
    """轻量文本编辑器：自动换行、14 号字、字数统计与保存。"""

    def __init__(self, root, on_closed=None):
        self.file_path = None
        self._encoding = "utf-8"
        self._count_job = None
        self._dirty = False
        self._on_closed = on_closed
        self._closed = False
        self._geometry_save_job = None
        self._geometry_ready = False

        self.win = tk.Toplevel(root)
        # 使用完整的 Windows 标准标题栏、边框、阴影和原生拖动行为。
        self.win.withdraw()
        saved_geometry = _load_editor_state()
        work_area, dpi = _monitor_work_area(self.win, saved_geometry)
        placement = _editor_geometry_for_work_area(
            work_area, dpi, saved_geometry
        )
        geometry = (
            f"{placement['width']}x{placement['height']}"
            f"{placement['x']:+d}{placement['y']:+d}"
        )
        self._ui_scale = placement["scale"]
        self._initial_position = placement["x"], placement["y"]
        self.win.geometry(geometry)
        self.win.resizable(True, True)
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        self.win.configure(bg="#ffffff")

        top_height = max(30, round(38 * self._ui_scale))
        self.top_bar = tk.Frame(
            self.win, bg="#f3f3f3", height=top_height, bd=0,
            highlightthickness=0,
        )
        self.top_bar.pack(fill="x", side="top")
        self.top_bar.pack_propagate(False)

        self._file_button = tk.Menubutton(
            self.top_bar,
            bg="#f3f3f3",
            fg="#202020",
            activebackground="#e2e2e2",
            activeforeground="#202020",
            relief="flat",
            bd=0,
            font=("Microsoft YaHei UI", 10),
            padx=max(9, round(12 * self._ui_scale)),
        )
        self._file_button.pack(side="left", fill="y")

        self.count_label = tk.Label(
            self.top_bar,
            anchor="e",
            bg="#f3f3f3",
            fg="#555555",
            font=("Microsoft YaHei UI", 9),
            padx=max(8, round(10 * self._ui_scale)),
        )
        self.count_label.pack(side="right", fill="y")
        self.encoding_label = tk.Label(
            self.top_bar, bg="#f3f3f3", fg="#515c6a", font=("Segoe UI", 9)
        )
        self.encoding_label.pack(side="right", fill="y")

        body = tk.Frame(self.win, bg="#ffffff")
        body.pack(fill="both", expand=True)

        self.text = tk.Text(
            body,
            wrap=TEXT_EDITOR_WRAP,
            undo=True,
            maxundo=-1,
            font=("Microsoft YaHei UI", TEXT_EDITOR_FONT_SIZE),
            bg="#ffffff",
            fg="#202020",
            insertbackground="#202020",
            selectbackground="#b7d7ff",
            relief="flat",
            bd=0,
            highlightthickness=0,
            padx=max(10, round(14 * self._ui_scale)),
            pady=max(8, round(12 * self._ui_scale)),
            yscrollcommand=self._on_text_scroll,
        )
        self.text.pack(fill="both", expand=True)

        self._scroll_width = max(7, round(10 * self._ui_scale))
        self._scroll_range = (0.0, 1.0)
        self._scroll_thumb = (0, 0)
        self._scroll_drag_offset = None
        self.scroll_overlay = tk.Canvas(
            body,
            width=self._scroll_width,
            bg="#ffffff",
            bd=0,
            highlightthickness=0,
            cursor="sb_v_double_arrow",
        )
        self.scroll_overlay.bind("<Configure>", self._redraw_scroll_overlay)
        self.scroll_overlay.bind("<ButtonPress-1>", self._scrollbar_press)
        self.scroll_overlay.bind("<B1-Motion>", self._scrollbar_drag)
        self.scroll_overlay.bind(
            "<ButtonRelease-1>", lambda _event: setattr(
                self, "_scroll_drag_offset", None
            )
        )
        self.scroll_overlay.bind("<MouseWheel>", self._scrollbar_wheel)

        self.text.bind("<<Modified>>", self._on_modified)
        self.win.bind("<Control-s>", self._save_shortcut)
        self.win.bind("<Control-o>", self._open_shortcut)
        self.win.bind("<Control-Shift-s>", self._save_as_shortcut)
        self.win.bind("<Control-Shift-S>", self._save_as_shortcut)
        self.win.bind("<Configure>", self._schedule_geometry_save)

        self._lang_listener = self._refresh_language
        register_lang_listener(self._lang_listener)
        self._refresh_language()
        self.text.edit_modified(False)
        self._update_count()

        # 创建时短暂置顶以确保可见，随后恢复普通窗口层级。
        try:
            self.win.attributes("-topmost", True)
            self.win.after_idle(self._show_standard_window)
        except Exception:
            self.win.deiconify()
            self.text.focus_set()

    def _build_menu(self):
        old_menu = getattr(self, "_file_menu", None)
        file_menu = tk.Menu(self._file_button, tearoff=False)
        file_menu.add_command(
            label=t("text_editor_open"), accelerator="Ctrl+O", command=self._open
        )
        file_menu.add_separator()
        file_menu.add_command(
            label=t("text_editor_save"), accelerator="Ctrl+S", command=self._save
        )
        file_menu.add_command(
            label=t("text_editor_save_as"),
            accelerator="Ctrl+Shift+S",
            command=self._save_as,
        )
        file_menu.add_separator()
        file_menu.add_command(label=t("text_editor_close"), command=self._close)
        self._file_button.config(text=t("text_editor_file"), menu=file_menu)
        self._file_menu = file_menu
        if old_menu is not None:
            try:
                old_menu.destroy()
            except Exception:
                pass

    def _focus_editor(self):
        try:
            self.win.lift()
            self.win.focus_force()
            self.text.focus_set()
        except Exception:
            pass

    def _on_text_scroll(self, first, last):
        first = float(first)
        last = float(last)
        self._scroll_range = (first, last)
        overlay = getattr(self, "scroll_overlay", None)
        if overlay is None:
            return
        if first <= 0.0 and last >= 1.0:
            overlay.place_forget()
            return
        overlay.place(
            relx=1.0,
            x=-max(3, round(4 * self._ui_scale)),
            y=max(4, round(6 * self._ui_scale)),
            anchor="ne",
            width=self._scroll_width,
            relheight=1.0,
            height=-max(8, round(12 * self._ui_scale)),
        )
        overlay.tk.call("raise", overlay._w)
        overlay.after_idle(self._redraw_scroll_overlay)

    def _redraw_scroll_overlay(self, _event=None):
        overlay = getattr(self, "scroll_overlay", None)
        if overlay is None or not overlay.winfo_ismapped():
            return
        first, last = self._scroll_range
        height = max(1, overlay.winfo_height())
        width = max(1, overlay.winfo_width())
        thumb_top = round(first * height)
        thumb_bottom = round(last * height)
        min_thumb = max(24, round(30 * self._ui_scale))
        if thumb_bottom - thumb_top < min_thumb:
            thumb_bottom = min(height, thumb_top + min_thumb)
            thumb_top = max(0, thumb_bottom - min_thumb)
        self._scroll_thumb = (thumb_top, thumb_bottom)
        overlay.delete("all")
        overlay.create_rectangle(
            0,
            thumb_top,
            width,
            thumb_bottom,
            fill=_scroll_thumb_color(),
            outline="",
        )

    def _scrollbar_press(self, event):
        top, bottom = self._scroll_thumb
        if top <= event.y <= bottom:
            self._scroll_drag_offset = event.y - top
        else:
            self._scroll_drag_offset = max(0, (bottom - top) // 2)
            self._scrollbar_drag(event)

    def _scrollbar_drag(self, event):
        if self._scroll_drag_offset is None:
            return
        height = max(1, self.scroll_overlay.winfo_height())
        thumb_height = max(1, self._scroll_thumb[1] - self._scroll_thumb[0])
        max_top = max(1, height - thumb_height)
        thumb_top = min(max(0, event.y - self._scroll_drag_offset), max_top)
        self.text.yview_moveto(thumb_top / height)

    def _scrollbar_wheel(self, event):
        units = -1 if event.delta > 0 else 1
        self.text.yview_scroll(units * 3, "units")
        return "break"

    def _focus_and_release_topmost(self):
        try:
            self.win.attributes("-topmost", False)
            self._focus_editor()
        except Exception:
            pass

    def _show_standard_window(self):
        """直接显示 Windows 标准装饰窗口，不修改原生样式或 WndProc。"""
        try:
            self.win.deiconify()
            if hasattr(self, "_initial_position"):
                _move_native_window(self.win, *self._initial_position)
            self._geometry_ready = True
            self.win.after(120, self._focus_and_release_topmost)
        except Exception:
            self.win.deiconify()
            self._geometry_ready = True
            self._focus_and_release_topmost()

    def _schedule_geometry_save(self, _event=None):
        if not self._geometry_ready or self._closed:
            return
        if self._geometry_save_job is not None:
            try:
                self.win.after_cancel(self._geometry_save_job)
            except Exception:
                pass
        try:
            self._geometry_save_job = self.win.after(500, self._save_geometry)
        except Exception:
            self._geometry_save_job = None

    def _current_geometry(self):
        self.win.update_idletasks()
        return {
            "x": int(self.win.winfo_x()),
            "y": int(self.win.winfo_y()),
            "width": int(self.win.winfo_width()),
            "height": int(self.win.winfo_height()),
        }

    def _save_geometry(self):
        self._geometry_save_job = None
        try:
            geometry = self._current_geometry()
            work_area, dpi = _monitor_work_area(self.win, geometry)
            geometry["dpi"] = dpi
            placement = _editor_geometry_for_work_area(
                work_area, dpi, geometry
            )
            state = {
                key: placement[key] for key in ("x", "y", "width", "height")
            }
            state["dpi"] = dpi
            _save_editor_state(state)
        except Exception:
            pass

    def _document_name(self):
        if self.file_path:
            return os.path.basename(self.file_path)
        return t("text_editor_untitled")

    def _update_title(self):
        dirty = "*" if self._dirty else ""
        if self.file_path:
            label = {"mbcs": "ANSI", "utf-8-sig": "UTF-8 BOM"}.get(
                self._encoding, self._encoding.upper())
            self.encoding_label.config(text=label)
        else:
            self.encoding_label.config(text="")
        self.win.title(
            f"{dirty}{self._document_name()} - {t('text_editor_suffix')}"
        )

    def _content(self):
        return self.text.get("1.0", "end-1c")

    def _update_count(self):
        if self._count_job is not None:
            self.win.after_cancel(self._count_job)
            self._count_job = None
        count = _count_document_characters(self._content())
        self.count_label.config(text=t("text_editor_chars", count=count))

    def _on_modified(self, _event=None):
        if not self.text.edit_modified():
            return
        self.text.edit_modified(False)
        if not self._dirty:
            self._dirty = True
            self._update_title()
        if self._count_job is not None:
            self.win.after_cancel(self._count_job)
        self._count_job = self.win.after(160, self._update_count)

    def _save_shortcut(self, _event=None):
        self._save()
        return "break"

    def _open_shortcut(self, _event=None):
        self._open()
        return "break"

    def _save_as_shortcut(self, _event=None):
        self._save_as()
        return "break"

    def _save(self):
        if not self.file_path:
            return self._save_as()
        return self._commit_save(self.file_path, self._encoding)

    def _commit_save(self, path, encoding):
        try:
            _write_text_document(path, self._content(), encoding)
        except UnicodeEncodeError:
            if encoding != "utf-8" and messagebox.askyesno(
                t("text_editor_save_error_title"), t("encoding_fallback"),
                parent=self.win, default="no",
            ):
                return self._save_as(encoding="utf-8")
            return False
        except OSError as exc:
            messagebox.showerror(
                t("text_editor_save_error_title"),
                t("text_editor_save_error", err=exc), parent=self.win,
            )
            return False
        self.file_path, self._encoding = path, encoding
        self._dirty = False
        self._update_title()
        return True

    def _save_as(self, encoding=None):
        path = filedialog.asksaveasfilename(
            parent=self.win, title=t("text_editor_save_as"),
            defaultextension=".txt",
            filetypes=[(t("text_editor_filetype"), "*.txt"),
                       (t("text_editor_all_files"), "*.*")],
        )
        if not path:
            return False
        return self._commit_save(path, encoding or self._encoding)

    def _confirm_save_changes(self):
        if not self._dirty:
            return True
        choice = messagebox.askyesnocancel(
            t("text_editor_close_title"),
            t("text_editor_close_msg", name=self._document_name()),
            parent=self.win,
        )
        if choice is None:
            return False
        if choice and not self._save():
            return False
        return True

    def _open(self):
        if not self._confirm_save_changes():
            return False
        path = filedialog.askopenfilename(
            parent=self.win,
            title=t("text_editor_open"),
            filetypes=[
                (t("text_editor_filetype"), "*.txt"),
                (t("text_editor_all_files"), "*.*"),
            ],
        )
        if not path:
            return False
        try:
            content, encoding = _read_text_document(path)
        except (OSError, UnicodeError) as exc:
            messagebox.showerror(
                t("text_editor_open_error_title"),
                t("text_editor_open_error", err=exc),
                parent=self.win,
            )
            return False

        self.text.delete("1.0", "end")
        self.text.insert("1.0", content)
        self.text.edit_reset()
        self.text.edit_modified(False)
        self.file_path = path
        self._encoding = encoding
        self._dirty = False
        self._update_title()
        self._update_count()
        self._focus_editor()
        return True

    def _refresh_language(self):
        try:
            if not self.win.winfo_exists():
                return
            self._build_menu()
            self._update_title()
            self._update_count()
        except Exception:
            pass

    def _close(self, *, confirmed=False):
        if self._closed:
            return
        if not confirmed and not self._confirm_save_changes():
            return
        if self._count_job is not None:
            self.win.after_cancel(self._count_job)
            self._count_job = None
        self._closed = True
        if self._geometry_save_job is not None:
            try:
                self.win.after_cancel(self._geometry_save_job)
            except Exception:
                pass
            self._geometry_save_job = None
        self._save_geometry()
        try:
            unregister_lang_listener(self._lang_listener)
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        finally:
            if self._on_closed is not None:
                self._on_closed()


# ============================================================
#              KeyLog Viewer（Tk 只读窗口）
# ============================================================
# Shared Windows tool palette. Font sizes are points, dimensions are logical pixels.
UI_BG = "#14191f"
UI_PANEL = "#202731"
UI_FIELD = "#10151c"
UI_BUTTON = "#303b49"
UI_TEXT = "#f5f8fc"
UI_MUTED = "#b6c2d1"
UI_ACCENT = "#185ccd"
UI_FOCUS = "#80c5ff"
UI_OK = "#81deba"
UI_ERROR = "#ff9c9c"
UI_FONT = "Microsoft YaHei UI"


def _px(widget, value):
    return max(1, round(value * widget.winfo_fpixels("1i") / 96))


def _label(parent, text="", *, color=UI_TEXT, size=10, bold=False, **kw):
    return tk.Label(parent, text=text, bg=parent["bg"], fg=color,
                    font=(UI_FONT, size, "bold" if bold else "normal"),
                    bd=0, anchor="w", justify="left", **kw)


def _button(parent, text, command, *, primary=False, danger=False):
    bg = UI_ACCENT if primary else "#572931" if danger else UI_BUTTON
    button = tk.Button(
        parent, text=text, command=command, font=(UI_FONT, 10),
        fg=UI_TEXT, bg=bg, activeforeground=UI_TEXT,
        activebackground="#823546" if danger else "#255ebe" if primary else "#425166",
        disabledforeground=UI_MUTED, bd=0, relief="flat", cursor="hand2",
        padx=_px(parent, 10), pady=_px(parent, 5),
        takefocus=True, highlightthickness=1, highlightcolor=UI_FOCUS,
        highlightbackground=parent["bg"],
    )

    def invoke(event):
        button.invoke()
        return "break"

    button.bind("<Return>", invoke)
    return button


def _move_native_window(win, x, y):
    """Signed Win32 coordinates, including monitors left or above the primary."""
    user32 = ctypes.windll.user32
    user32.GetAncestor.argtypes = [wt.HWND, wt.UINT]
    user32.GetAncestor.restype = wt.HWND
    user32.SetWindowPos.argtypes = [
        wt.HWND, wt.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wt.UINT,
    ]
    user32.SetWindowPos.restype = wt.BOOL
    hwnd = user32.GetAncestor(win.winfo_id(), 2)
    if hwnd:
        user32.SetWindowPos(hwnd, None, x, y, 0, 0, 0x0015)


def _tool_window(root, title, width, height, min_width, min_height):
    win = tk.Toplevel(root, bg=UI_BG)
    win.title(title)
    work, dpi = _monitor_work_area(win)
    left, top, right, bottom = work
    scale = max(1, dpi / 96, win.winfo_fpixels("1i") / 96)
    w = min(round(width * scale), max(1, right - left - 32))
    h = min(round(height * scale), max(1, bottom - top - 64))
    win.minsize(min(w, round(min_width * scale)), min(h, round(min_height * scale)))
    win.geometry(f"{w}x{h}")
    win.attributes("-topmost", True)

    def show():
        win.update_idletasks()
        _move_native_window(win, (left + right - w) // 2, (top + bottom - h) // 2)
        win.lift()
        win.focus_force()
        win.attributes("-topmost", False)

    win.after_idle(show)
    return win


def _privacy_status(store):
    labels = []
    if store.keylog_enabled:
        labels.append(t("cb_keylog"))
    if store.clipboard_enabled:
        labels.append(t("cb_clipboard"))
    if store.keylog_enabled and store.uia_enabled and uia_available():
        labels.append(t("cb_uia"))
    return t("privacy_live", parts=" / ".join(labels)) if labels else t("privacy_none")


class KeyLogViewer:
    """Read-only, paged history. No recording preferences live here."""

    def __init__(self, root, store, app=None):
        self.store = store
        self._app = app
        self._recs = []
        self._before_offset = None
        self._has_older = False
        self._loading = False
        self._reload_gen = 0
        self._message_job = None
        self._after_clear = False
        self.win = _tool_window(root, t("win_title"), 800, 530, 470, 330)
        pad = _px(self.win, 16)
        top = tk.Frame(self.win, bg=UI_PANEL)
        top.pack(fill="x")
        self._header_label = _label(top, size=13, bold=True)
        self._header_label.pack(anchor="w", padx=pad, pady=(pad, 4))
        self._privacy_label = _label(top, color=UI_MUTED)
        self._privacy_label.pack(fill="x", padx=pad)
        tools = tk.Frame(top, bg=UI_PANEL)
        tools.pack(fill="x", padx=pad, pady=(10, 12))
        self._btn_reload = _button(tools, "", self._reload)
        self._btn_reload.pack(side="left")
        self._btn_copy = _button(tools, "", self._copy_all, primary=True)
        self._btn_copy.pack(side="left", padx=8)
        self._btn_clear = _button(tools, "", self._clear_all, danger=True)
        self._btn_clear.pack(side="right")
        self._scope = _label(self.win, color=UI_MUTED, size=9)
        self._scope.pack(side="bottom", fill="x", padx=pad, pady=(0, 10))
        self.count_label = _label(self.win, color=UI_MUTED)
        self.count_label.pack(side="bottom", fill="x", padx=pad, pady=(8, 2))
        body = tk.Frame(self.win, bg=UI_FIELD)
        body.pack(fill="both", expand=True)
        self.text = tk.Text(
            body, wrap="word", state="disabled", bg=UI_FIELD, fg=UI_TEXT,
            selectbackground=UI_ACCENT, selectforeground=UI_TEXT,
            font=("Consolas", 11), bd=0, padx=pad, pady=pad, takefocus=True,
            highlightbackground=UI_FIELD, highlightcolor=UI_FOCUS,
        )
        self._sb = tk.Scrollbar(body, command=self._on_sb_command)
        self.text.configure(yscrollcommand=self._sb.set)
        self._sb.pack(side="right", fill="y")
        self.text.pack(side="left", fill="both", expand=True)
        self._empty = _label(body, color=UI_MUTED, size=11)
        self.text.bind("<MouseWheel>", self._on_mouse_wheel, add="+")
        for key in ("<Prior>", "<Up>", "<Home>", "<Control-Home>"):
            self.text.bind(key, self._on_key_scroll_up, add="+")
        self.text.tag_configure("clip", foreground="#ffda7a")
        self.text.tag_configure("special", foreground="#9caabc")
        for key in ("<Control-c>", "<Control-C>", "<Control-Insert>", "<<Copy>>"):
            self.text.bind(key, self._on_copy)
        self.win.bind("<Escape>", lambda e: self._close())
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        for label in (self.count_label, self._scope, self._privacy_label):
            label.bind("<Configure>", lambda e: e.widget.config(wraplength=max(80, e.width-5)))
        self._lang_listener = self._refresh_lang
        register_lang_listener(self._lang_listener)
        self._refresh_lang()

    def _apply_tags_range(self, start_index, end_index):
        """给 Text 里 [start_index, end_index) 区间打 clip / special 高亮标签。"""
        body = self.text.get(start_index, end_index)
        if not body:
            return
        clip_ranges = []
        for mm in re.finditer(
            r"───\[(?:剪贴板|Clipboard) [^\]]+\]───\n.*?\n───\[/(?:剪贴板|Clipboard)\]───",
            body, flags=re.DOTALL,
        ):
            s = f"{start_index}+{mm.start()}c"
            e = f"{start_index}+{mm.end()}c"
            self.text.tag_add("clip", s, e)
            clip_ranges.append((mm.start(), mm.end()))

        def _in_clip(pos):
            for s, e in clip_ranges:
                if s <= pos < e:
                    return True
            return False

        for mm in re.finditer(r"\[\*[^\]\n]+\](?:\*\d+)?", body):
            if _in_clip(mm.start()):
                continue
            s = f"{start_index}+{mm.start()}c"
            e = f"{start_index}+{mm.end()}c"
            self.text.tag_add("special", s, e)

    def _update_count_label(self):
        self._message_job = None
        loaded = len(self._recs)
        chars = self.text.count("1.0", "end-1c", "chars")
        label = t("count_paged" if self._has_older else "count_full",
                  loaded=loaded, total=loaded, chars=chars[0] if chars else 0)
        self.count_label.config(text=label, fg=UI_MUTED)

    def _refresh_status(self):
        self._privacy_label.config(text=_privacy_status(self.store))
        if not self._loading and not self._recs and not self._read_error:
            disabled = not (self.store.keylog_enabled or self.store.clipboard_enabled)
            self._empty.config(text=t("history_empty_off" if disabled else "history_empty"))
            self._empty.place(relx=.5, rely=.5, anchor="center")
        else:
            self._empty.place_forget()

    def _reload(self):
        self._reload_gen += 1
        self._read_error = False
        self._recs = []
        self._has_older = False
        self._before_offset = None
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.configure(state="disabled")
        self._read_page(KEYLOG_INITIAL_CHARS, initial=True)

    def _load_older(self, target_chars=KEYLOG_CHUNK_CHARS):
        if not self._loading and self._has_older:
            self._read_page(target_chars, initial=False)

    def _read_page(self, target_chars, initial):
        self._loading = True
        self._refresh_status()
        self._message(t("loading"))
        self._btn_copy.configure(state="disabled")
        self._btn_clear.configure(state="disabled")
        generation, end = self._reload_gen, self._before_offset
        result = queue.SimpleQueue()

        def read():
            try:
                result.put(self.store.load_page_before(end, target_chars))
            except (OSError, ValueError, TypeError, AttributeError):
                result.put(None)

        def finish():
            if generation != self._reload_gen:
                return
            try:
                page = result.get_nowait()
            except queue.Empty:
                self.win.after(20, finish)
                return
            self._loading = False
            self._read_error = page is None
            just_cleared, self._after_clear = self._after_clear, False
            self._btn_copy.configure(state="normal")
            self._btn_clear.configure(state="normal")
            if self._read_error:
                self._btn_copy.configure(state="disabled")
                self._message(t("read_failed"), error=True)
                return
            recs, self._before_offset, self._has_older = page
            segment = KeyLogStore.format_records(recs)
            self.text.configure(state="normal")
            try:
                if not initial:
                    self.text.mark_set("older_anchor", "@0,0")
                self.text.insert("1.0", segment)
                self._apply_tags_range("1.0", f"1.0+{len(segment)}c")
                if initial:
                    self.text.see("end")
                else:
                    self.text.yview("older_anchor linestart")
                    self.text.mark_unset("older_anchor")
            finally:
                self.text.configure(state="disabled")
            self._recs = recs + self._recs
            self._refresh_status()
            self._update_count_label()
            if just_cleared:
                self._message(t("clear_ok"), temporary=True)

        threading.Thread(target=read, daemon=True).start()
        self.win.after(15, finish)

    def _message(self, msg, error=False, temporary=False):
        if self._message_job is not None:
            self.win.after_cancel(self._message_job)
            self._message_job = None
        self.count_label.config(text=msg, fg=UI_ERROR if error else UI_OK)
        if temporary:
            self._message_job = self.win.after(2800, self._update_count_label)

    def _refresh_lang(self):
        self.win.title(t("win_title"))
        self._header_label.config(text=t("header_title"))
        self._btn_reload.config(text=t("btn_reload"))
        self._btn_copy.config(text=t("btn_copy_all"))
        self._btn_clear.config(text=t("btn_clear"))
        self._scope.config(text=t("history_scope"))
        self._reload()

    def _close(self):
        """关闭面板：先自增 generation 干掉任何后台回调，再 destroy。"""
        try:
            unregister_lang_listener(self._lang_listener)
        except Exception:
            pass
        try:
            self._reload_gen = getattr(self, "_reload_gen", 0) + 1
        except Exception:
            pass
        self._loading = True
        try:
            self.win.destroy()
        except Exception:
            pass
        try:
            if self._app is not None and self._app._keylog_viewer is self:
                self._app._keylog_viewer = None
        except Exception:
            pass

    # ---------- 主动滚动动作 → 拉新 ----------
    def _on_sb_command(self, *args):
        """代理滑块拖拽/箭头点击：先执行实际滚动，再判断方向。"""
        try:
            cur_first = float(self.text.yview()[0])
        except Exception:
            cur_first = 1.0
        self.text.yview(*args)
        going_up = False
        try:
            if args and args[0] == "scroll":
                # ("scroll", n, "units"|"pages")
                n = int(float(args[1]))
                if n < 0:
                    going_up = True
            elif args and args[0] == "moveto":
                target = float(args[1])
                if target < cur_first:
                    going_up = True
        except Exception:
            pass
        if going_up:
            self._maybe_load_older_from_action()

    def _on_mouse_wheel(self, event):
        # Windows: delta 为 120 的倍数，正 = 上翻
        try:
            up = event.delta > 0
        except Exception:
            up = False
        if up:
            self._maybe_load_older_from_action()
        # 不拦截，Tk 默认滑动行为照走

    def _on_key_scroll_up(self, event):
        self._maybe_load_older_from_action()
        # 不 return "break"

    def _maybe_load_older_from_action(self):
        """用户主动向上滚动 → 视口已在顶部且还有更早内容 → 拉一段。
        关键：只在人滑时才运行，yview/see 引起的位置变化不会自己触发自己。"""
        if self._loading or not self._has_older:
            return
        try:
            first = float(self.text.yview()[0])
        except Exception:
            first = 1.0
        if first > 0.02:
            return
        # 使用 after_idle 而不是直接调，避免在 Tk 输入事件处理中途修改内容
        self.win.after_idle(self._load_older)

    def _selection_text_without_special(self):
        """返回选区文本，剪除所有 special tag 范围里的字符。"""
        try:
            sel_first = self.text.index("sel.first")
            sel_last = self.text.index("sel.last")
        except tk.TclError:
            return None
        raw = self.text.get(sel_first, sel_last)
        if not raw:
            return ""
        # 收集 special 与 sel 的交集，映射回 raw 里的偏移区间
        ranges = self.text.tag_ranges("special")
        if not ranges:
            return raw
        cuts = []  # (start_offset, end_offset) in raw
        # 累计相对偏移：用 count -chars 求两个 index 的字符距离
        def _rel(idx):
            try:
                n = self.text.count(sel_first, idx, "chars")
                if n is None:
                    return 0
                if isinstance(n, tuple):
                    n = n[0]
                return int(n)
            except Exception:
                return 0
        raw_len = len(raw)
        for i in range(0, len(ranges), 2):
            r_start = str(ranges[i])
            r_end = str(ranges[i + 1])
            if self.text.compare(r_end, "<=", sel_first):
                continue
            if self.text.compare(r_start, ">=", sel_last):
                continue
            clip_s = r_start if self.text.compare(r_start, ">", sel_first) else sel_first
            clip_e = r_end if self.text.compare(r_end, "<", sel_last) else sel_last
            s_off = max(0, min(raw_len, _rel(clip_s)))
            e_off = max(0, min(raw_len, _rel(clip_e)))
            if e_off > s_off:
                cuts.append((s_off, e_off))
        if not cuts:
            return raw
        # 合并区间并剪除
        cuts.sort()
        merged = [cuts[0]]
        for s, e in cuts[1:]:
            if s <= merged[-1][1]:
                merged[-1] = (merged[-1][0], max(merged[-1][1], e))
            else:
                merged.append((s, e))
        out = []
        prev = 0
        for s, e in merged:
            if s > prev:
                out.append(raw[prev:s])
            prev = e
        if prev < raw_len:
            out.append(raw[prev:])
        return "".join(out)

    def _copy_body(self, text):
        try:
            if not _copy_text_to_clipboard(self.win, text):
                self._message(t("copy_empty"), temporary=True)
                return
        except (OSError, MemoryError, UnicodeError, tk.TclError):
            self._message(t("copy_failed"), error=True)
            return
        self._message(t("sel_toast_copied", n=len(text)), temporary=True)

    def _on_copy(self, event=None):
        self._copy_body(self._selection_text_without_special())
        return "break"

    def _copy_all(self):
        try:
            text = self.store.build_copy_text(KEYLOG_COPY_MAX_CHARS)
        except (OSError, UnicodeError):
            self._message(t("read_failed"), error=True)
        except ValueError:
            self._message(t("copy_too_large", limit=KEYLOG_COPY_MAX_CHARS), error=True)
        else:
            self._copy_body(text)

    def _clear_all(self):
        if not messagebox.askyesno(t("dlg_clear_title"), t("dlg_clear_msg"),
                                   parent=self.win, default="no"):
            return
        try:
            self.store.clear_all()
        except OSError:
            self._message(t("clear_failed"), error=True)
            return
        self._after_clear = True
        self._reload()


def _validate_shortcuts(values):
    parsed, errors, seen = {}, {}, {}
    for name, value in values.items():
        try:
            mods, vk, canonical = _parse_hotkey(value)
        except ValueError:
            errors[name] = "settings_invalid"
            continue
        duplicate = seen.get((mods, vk))
        if duplicate:
            errors[name] = errors[duplicate] = "settings_dup"
        seen[mods, vk] = name
        parsed[name] = canonical
    return parsed, errors


class SettingsWindow:
    """Three independent settings pages with a shared draft for explicit changes."""

    TABS = ("settings_general", "settings_input", "settings_autostart")
    SHORTCUTS = ("ocr", "history", "new_text")

    def __init__(self, root, store, app):
        self.store, self._app = store, app
        self.win = _tool_window(root, t("settings_title"), 630, 515, 455, 345)
        self._pad = _px(self.win, 16)
        self._page = 0
        self._draft = {k: tk.StringVar(self.win, _display_hotkey(v))
                       for k, v in app.settings["hotkeys"].items()}
        self._engine = app.settings["ocr_engine"]
        self._hotkey_entries = {}
        self._status = {}
        self._tabs = []
        nav = tk.Frame(self.win, bg=UI_BG)
        nav.pack(fill="x", padx=self._pad, pady=self._pad)
        for idx in range(3):
            button = _button(nav, "", lambda i=idx: self._show(i))
            button.pack(side="left", padx=(0, 5))
            self._tabs.append(button)

        self._footer = tk.Frame(self.win, bg=UI_BG)
        self._footer.pack(side="bottom", fill="x", padx=self._pad, pady=10)
        self._actions = tk.Frame(self._footer, bg=UI_BG)
        self._settings_apply = _button(self._actions, "", self._apply_general_settings, primary=True)
        self._settings_apply.pack(side="right")
        self._discard = _button(self._actions, "", self._reset)
        self._discard.pack(side="right", padx=8)
        self._retry = _button(self._footer, "", self._retry_privacy)
        self._status_label = _label(self._footer, color=UI_OK, size=9)
        self._status_label.pack(fill="x", expand=True)
        self._status_label.bind("<Configure>", lambda e: self._status_label.configure(
            wraplength=max(80, e.width - 5)))

        middle = tk.Frame(self.win, bg=UI_PANEL)
        middle.pack(fill="both", expand=True, padx=self._pad)
        self._scroll = tk.Scrollbar(middle)
        self._canvas = tk.Canvas(middle, bg=UI_PANEL, highlightthickness=0, bd=0,
                                 width=1, height=1, yscrollincrement=10)
        self._canvas.pack(side="left", fill="both", expand=True)
        self._scroll.config(command=self._canvas.yview)
        self._canvas.config(yscrollcommand=self._scroll.set)
        self._body = tk.Frame(self._canvas, bg=UI_PANEL)
        self._item = self._canvas.create_window(0, 0, anchor="nw", window=self._body)
        self._canvas.bind("<Configure>", self._resize)
        self._body.bind("<Configure>", self._measure)
        self.win.bind("<MouseWheel>", self._wheel)
        self.win.bind("<FocusIn>", self._reveal)
        self.win.bind("<Escape>", lambda e: self._close())
        self.win.protocol("WM_DELETE_WINDOW", self._close)
        for var in self._draft.values():
            var.trace_add("write", self._draft_changed)
        self._lang_listener = self._refresh_lang
        register_lang_listener(self._lang_listener)
        self._refresh_lang()

    def _resize(self, event):
        self._canvas.itemconfigure(self._item, width=event.width)
        self._reflow(event.width)
        self._measure()

    def _measure(self, event=None):
        height = self._body.winfo_reqheight()
        self._canvas.configure(scrollregion=(0, 0, self._canvas.winfo_width(), height))
        if height > self._canvas.winfo_height():
            if not self._scroll.winfo_manager():
                self._scroll.pack(side="right", fill="y")
        elif self._scroll.winfo_manager():
            self._scroll.pack_forget()
            self._canvas.yview_moveto(0)

    def _wheel(self, event):
        if self._scroll.winfo_manager():
            self._canvas.yview_scroll(-int(event.delta / 30), "units")

    def _reveal(self, event):
        if not str(event.widget).startswith(str(self._body) + "."):
            return
        y = event.widget.winfo_rooty() - self._canvas.winfo_rooty()
        extra = y + event.widget.winfo_height() - self._canvas.winfo_height()
        if y < 0 or extra > 0:
            self._canvas.yview_scroll(y // 10 - 1 if y < 0 else extra // 10 + 1, "units")

    def _show(self, page):
        self._page = page
        for idx, tab in enumerate(self._tabs):
            tab.config(text=t(self.TABS[idx]), bg=UI_ACCENT if idx == page else UI_BUTTON,
                       relief="sunken" if idx == page else "flat")
        self._hotkey_entries.clear()
        self._status.clear()
        for child in self._body.winfo_children():
            child.destroy()
        self._actions.pack_forget()
        self._retry.pack_forget()
        self._message("")
        self._canvas.yview_moveto(0)
        if page == 0:
            self._actions.pack(side="right", before=self._status_label)
            self._build_general()
        elif page == 1:
            self._build_privacy()
        else:
            self._build_startup()
        self._reflow(self._canvas.winfo_width())
        self._draft_changed()

    def _message(self, text, error=False):
        self._status_label.config(text=text, fg=UI_ERROR if error else UI_OK)

    def _refresh_lang(self):
        self.win.title(t("settings_title"))
        self._settings_apply.config(text=t("settings_apply"))
        self._discard.config(text=t("discard"))
        self._retry.config(text=t("retry"))
        self._show(self._page)

    def _paragraph(self, key, *, heading=False, color=UI_MUTED):
        label = _label(self._body, t(key), color=UI_TEXT if heading else color,
                       size=11 if heading else 10, bold=heading)
        label.pack(fill="x", padx=self._pad, pady=(self._pad if heading else 8, 4))
        label.bind("<Configure>", lambda e: label.config(wraplength=max(60, e.width - 6)))
        return label

    def _row(self, key):
        row = tk.Frame(self._body, bg=UI_PANEL)
        row.pack(fill="x", padx=self._pad, pady=_px(self.win, 5))
        row.grid_columnconfigure(1, weight=1)
        _label(row, t(key), width=13).grid(row=0, column=0, sticky="w", padx=(0, 6))
        return row

    def _option(self, row, choices, current, callback):
        choices = dict(choices)
        label = tk.StringVar(row, choices[current])
        def changed(text):
            callback(next(key for key, name in choices.items() if text == name))
        widget = tk.OptionMenu(row, label, *choices.values(), command=changed)
        widget._value = label
        widget.configure(bg=UI_BUTTON, fg=UI_TEXT, activebackground="#425166",
                         activeforeground=UI_TEXT, anchor="w", bd=0,
                         font=(UI_FONT, 10), relief="flat", takefocus=True,
                         highlightcolor=UI_FOCUS, highlightbackground=UI_PANEL)
        widget["menu"].configure(bg=UI_BUTTON, fg=UI_TEXT, font=(UI_FONT, 10),
                                 activebackground=UI_ACCENT, activeforeground=UI_TEXT)
        widget.grid(row=0, column=1, sticky="ew")

    def _build_general(self):
        self._paragraph("settings_title", heading=True)
        language = self._row("settings_language")
        self._option(language, {"zh": "中文", "en": "English"}, LANG, self._change_language)
        _label(language, t("settings_live"), color=UI_MUTED, size=9).grid(
            row=0, column=2, padx=(10, 0))
        self._option(self._row("settings_ocr_engine"), {
            "auto": t("engine_auto"), "rapid": "RapidOCR", "winocr": "Windows OCR",
        }, self._engine, self._change_engine)
        self._paragraph("settings_hotkeys", heading=True)
        for name in self.SHORTCUTS:
            row = self._row("settings_hotkey_" + name)
            field = tk.Entry(
                row, textvariable=self._draft[name], bg=UI_FIELD, fg=UI_TEXT,
                insertbackground=UI_TEXT, bd=0, width=10, font=("Consolas", 11),
                relief="flat", highlightcolor=UI_FOCUS, highlightbackground="#47566b",
                highlightthickness=1,
            )
            field.grid(row=0, column=1, sticky="ew", ipady=_px(self.win, 6))
            field.bind("<Return>", lambda e: self._apply_general_settings())
            self._hotkey_entries[name] = field
            self._status[name] = _label(row, color=UI_MUTED, size=9)
        self._paragraph("settings_guide")

    def _reflow(self, width):
        narrow = width < _px(self.win, 520)
        for label in self._status.values():
            label.grid(row=1 if narrow else 0, column=1 if narrow else 2,
                       sticky="w", padx=(0 if narrow else 10, 0), pady=(3, 0))
            label.config(width=0 if narrow else 21)

    def _change_language(self, language):
        try:
            set_lang(language)
        except OSError:
            self._refresh_lang()
            self._message(t("save_failed"), True)

    def _change_engine(self, value):
        self._engine = value
        self._draft_changed()

    def _values(self):
        return _validate_shortcuts({k: v.get() for k, v in self._draft.items()})

    def _dirty(self):
        parsed, errors = self._values()
        return bool(errors or parsed != self._app.settings["hotkeys"]
                    or self._engine != self._app.settings["ocr_engine"])

    def _draft_changed(self, *_):
        if self._page != 0:
            return
        dirty = self._dirty()
        self._message(t("settings_unsaved") if dirty else "")
        self._discard.config(state="normal" if dirty else "disabled")
        self._settings_apply.config(state="normal" if dirty else "disabled",
                                    bg=UI_ACCENT if dirty else UI_BUTTON)
        self.refresh_hotkeys()

    def refresh_hotkeys(self):
        parsed, errors = self._values()
        active = getattr(self._app, "_registered_ids", set())
        failed = getattr(self._app, "_failed_hotkeys", {})
        for idx, name in enumerate(self.SHORTCUTS, 1):
            if name not in self._status:
                continue
            color = UI_MUTED
            if name in errors:
                key, color = errors[name], UI_ERROR
            elif parsed[name] != self._app.settings["hotkeys"][name]:
                key = "settings_changed"
            elif idx in failed:
                key = "settings_busy" if failed[idx] == 1409 else "settings_error"
                color = UI_ERROR
            elif idx in active:
                key, color = "settings_ready", UI_OK
            else:
                key = "settings_wait"
            self._status[name].config(text=t(key), fg=color)

    def _reset(self):
        self._engine = self._app.settings["ocr_engine"]
        for name, var in self._draft.items():
            var.set(_display_hotkey(self._app.settings["hotkeys"][name]))
        self._show(0)

    def _apply_general_settings(self):
        parsed, errors = self._values()
        if errors:
            first = next(iter(errors))
            self._hotkey_entries[first].focus_set()
            self._message(t(errors[first]), True)
            return
        try:
            self._app.apply_app_settings(parsed, self._engine)
        except OSError:
            self._message(t("save_failed"), True)
            return
        self._reset()
        self._message(t("settings_saved"))

    def _build_privacy(self):
        self._summary = self._paragraph("settings_input", heading=True)
        self._paragraph("privacy_hint", color="#ffdb93")
        self._paragraph("privacy_note")
        self._flags = {}
        available = uia_available()
        for field, key in (("keylog", "cb_keylog"), ("clipboard", "cb_clipboard"),
                           ("uia", "cb_uia")):
            value = tk.BooleanVar(self.win, getattr(self.store, field + "_enabled"))
            check = tk.Checkbutton(
                self._body, text=t(key), variable=value, command=lambda f=field: self._toggle(f),
                anchor="w", bg=UI_PANEL, fg=UI_TEXT, activebackground=UI_PANEL,
                activeforeground=UI_TEXT, selectcolor=UI_FIELD, font=(UI_FONT, 10),
                highlightbackground=UI_PANEL, highlightcolor=UI_FOCUS,
            )
            check.pack(fill="x", padx=self._pad, pady=3)
            self._flags[field] = value
            if field == "uia" and not available and not value.get():
                check.config(state="disabled", disabledforeground=UI_MUTED)
        self._paragraph("ime_dep" if available else "ime_missing")
        self._option(self._row("label_retention"),
                     {d: f"{d} {t('days_suffix')}" for d in KEYLOG_RETENTION_CHOICES},
                     self.store.retention_days, self._retention_changed)
        self._privacy_message()

    def _privacy_message(self, message="", error=False):
        self._summary.config(text=_privacy_status(self.store))
        if self.store.privacy_unsaved:
            self._retry.pack(side="right", before=self._status_label)
            self._message(t("privacy_unsaved"), True)
        else:
            self._retry.pack_forget()
            self._message(message, error)

    def _toggle(self, field):
        var = self._flags[field]
        failed = False
        try:
            getattr(self.store, "set_" + field + "_enabled")(var.get())
        except OSError:
            failed = True
        var.set(getattr(self.store, field + "_enabled"))
        self._app._on_privacy_changed()
        if field == "uia" and not uia_available():
            self._show(1)
        self._privacy_message(t("save_failed" if failed else "settings_saved"), failed)

    def _retry_privacy(self):
        try:
            self.store._save_config()
        except OSError:
            self._privacy_message()
            return
        self._privacy_message(t("settings_saved"))

    def _retention_changed(self, days):
        if days < self.store.retention_days and not messagebox.askyesno(
            t("label_retention"), t("retention_warn", days=days), parent=self.win, default="no",
        ):
            self._show(1)
            return
        try:
            self.store.set_retention_days(days)
        except OSError:
            self._show(1)
            self._privacy_message(t("save_failed"), True)
            return
        if self._app._keylog_viewer is not None:
            self._app._keylog_viewer._reload()
        self._privacy_message(t("settings_saved"))

    def _build_startup(self):
        self._paragraph("settings_autostart", heading=True)
        self._paragraph("start_hint")
        normal, admin = autostart_exists(False), autostart_exists(True)
        self._startup = tk.IntVar(self.win, -1 if normal and admin else 2 if admin else int(normal))
        if normal and admin:
            self._message(t("start_conflict"), True)
        for i, key in enumerate(("start_off", "start_standard", "start_admin")):
            tk.Radiobutton(
                self._body, value=i, variable=self._startup, command=self._startup_change,
                text=t(key), anchor="w", bg=UI_PANEL, fg=UI_TEXT, selectcolor=UI_FIELD,
                activeforeground=UI_TEXT, activebackground=UI_PANEL, font=(UI_FONT, 10),
                highlightbackground=UI_PANEL, highlightcolor=UI_FOCUS,
            ).pack(fill="x", padx=self._pad, pady=8)

    def _startup_change(self):
        choice = self._startup.get()
        if choice == 2 and not autostart_exists(True):
            if not messagebox.askyesno(t("dlg_autostart_title"), t("dlg_autostart_msg"),
                                       parent=self.win, default="no"):
                self._show(2)
                return
        for privileged, value in ((True, 2), (False, 1)):
            if choice != value and autostart_exists(privileged):
                if not autostart_remove(privileged) and autostart_exists(privileged):
                    self._show(2)
                    self._message(t("toast_autostart_remove_fail"), True)
                    return
        if choice and not autostart_exists(choice == 2):
            if choice == 2 and not is_admin():
                # Existing helper exits on its own. Keep this process and unsaved documents alive.
                ok = relaunch_as_admin(extra_args=["--set-autostart"])
                self._show(2)
                self._message(t("start_check" if ok else "toast_uac_fail"), not ok)
                return
            if not autostart_install(choice == 2):
                self._show(2)
                self._message(t("toast_autostart_install_fail"), True)
                return
        self._show(2)
        self._message(t("settings_saved"))

    def _close(self):
        if self.store.privacy_unsaved:
            self._show(1)
            if not messagebox.askyesno(t("settings_title"), t("close_unsaved"), parent=self.win,
                                       default="no"):
                return
        if self._dirty() and not messagebox.askyesno(
            t("settings_title"), t("settings_discard"), parent=self.win, default="no",
        ):
            return
        unregister_lang_listener(self._lang_listener)
        self.win.destroy()
        if self._app._settings_window is self:
            self._app._settings_window = None


# ============================================================
#              托盘图标
# ============================================================
def _build_tray_icon_image(size=64):
    """按目标像素尺寸直接绘制一张只有横线的空白练习纸。"""
    size = max(8, int(size))
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    margin_x = max(2, round(size * 0.16))
    margin_y = max(1, round(size * 0.06))
    left, top = margin_x, margin_y
    right, bottom = size - margin_x - 1, size - margin_y - 1
    fold = max(2, round(size * 0.19))
    stroke = 1 if size <= 24 else max(1, round(size / 28))

    paper = [
        (left, top),
        (right - fold, top),
        (right, top + fold),
        (right, bottom),
        (left, bottom),
    ]
    draw.polygon(
        paper,
        fill=(250, 250, 247, 255),
        outline=(72, 93, 112, 255),
        width=stroke,
    )
    # 右上折角只用纸张明暗表示，不引入文字或额外符号。
    draw.polygon(
        [(right - fold, top), (right - fold, top + fold), (right, top + fold)],
        fill=(208, 222, 232, 255),
        outline=(72, 93, 112, 255),
    )

    line_left = left + max(2, round(size * 0.12))
    line_right = right - max(1, round(size * 0.08))
    line_top = top + fold + max(1, round(size * 0.06))
    line_bottom = bottom - max(2, round(size * 0.12))
    line_count = 3 if size <= 20 else 4
    if line_count > 1:
        positions = [
            round(line_top + i * (line_bottom - line_top) / (line_count - 1))
            for i in range(line_count)
        ]
        for y in sorted(set(positions)):
            draw.line(
                [(line_left, y), (line_right, y)],
                fill=(75, 145, 194, 255),
                width=stroke,
            )
    return img


# ============================================================
#         纯 ctypes 系统托盘（零第三方依赖）
#         MIT 可用。基于 Win32 Shell_NotifyIconW + 自建隐藏窗口。
# ============================================================

# Win32 常量
_WM_USER = 0x0400
_WM_TRAYICON = _WM_USER + 1
_WM_UPDATE_HOTKEYS = _WM_USER + 2
_WM_NULL = 0x0000
_WM_DESTROY = 0x0002
_WM_COMMAND = 0x0111
_WM_TIMER = 0x0113
_WM_POWERBROADCAST = 0x0218
_WM_LBUTTONUP = 0x0202
_WM_RBUTTONUP = 0x0205
_WM_LBUTTONDBLCLK = 0x0203
_WM_HOTKEY = 0x0312
_WM_WTSSESSION_CHANGE = 0x02B1

_PBT_APMRESUMESUSPEND = 0x0007
_PBT_APMRESUMEAUTOMATIC = 0x0012
_WTS_CONSOLE_CONNECT = 0x0001
_WTS_REMOTE_CONNECT = 0x0003
_WTS_SESSION_LOGON = 0x0005
_WTS_SESSION_UNLOCK = 0x0008
_NOTIFY_FOR_THIS_SESSION = 0
_HOTKEY_RETRY_TIMER_ID = 0x415
_HOTKEY_RETRY_INTERVAL_MS = 30_000

_MOD_ALT = 0x0001
_MOD_CONTROL = 0x0002
_MOD_SHIFT = 0x0004
_MOD_WIN = 0x0008
_MOD_NOREPEAT = 0x4000


def _parse_hotkey(value):
    """把 ctrl+shift+f 形式转换为 (modifiers, virtual_key, canonical)。"""
    tokens = [part.strip().lower() for part in str(value).split("+") if part.strip()]
    if len(tokens) < 2:
        raise ValueError("hotkey requires a modifier and one key")
    modifier_map = {
        "ctrl": _MOD_CONTROL, "control": _MOD_CONTROL,
        "alt": _MOD_ALT, "shift": _MOD_SHIFT,
        "win": _MOD_WIN, "windows": _MOD_WIN,
    }
    modifiers = _MOD_NOREPEAT
    canonical_modifiers = []
    key_token = None
    for token in tokens:
        if token in modifier_map:
            modifiers |= modifier_map[token]
            canonical = "ctrl" if token == "control" else "win" if token == "windows" else token
            if canonical not in canonical_modifiers:
                canonical_modifiers.append(canonical)
        elif key_token is None:
            key_token = token
        else:
            raise ValueError("hotkey has more than one main key")
    if not canonical_modifiers or key_token is None:
        raise ValueError("hotkey requires a modifier and one key")
    if len(key_token) == 1 and key_token.isascii() and key_token.isalnum():
        virtual_key = ord(key_token.upper())
        canonical_key = key_token.lower()
    elif key_token.startswith("f") and key_token[1:].isdigit():
        number = int(key_token[1:])
        if not 1 <= number <= 24:
            raise ValueError("function key must be F1-F24")
        virtual_key = 0x70 + number - 1
        canonical_key = f"f{number}"
    else:
        raise ValueError("main key must be A-Z, 0-9, or F1-F24")
    order = {"ctrl": 0, "alt": 1, "shift": 2, "win": 3}
    canonical_modifiers.sort(key=lambda item: order[item])
    canonical = "+".join(canonical_modifiers + [canonical_key])
    return modifiers, virtual_key, canonical


def _display_hotkey(value):
    canonical = _parse_hotkey(value)[2]
    labels = {"ctrl": "Ctrl", "alt": "Alt", "shift": "Shift", "win": "Win"}
    parts = canonical.split("+")
    return "+".join(labels.get(part, part.upper()) for part in parts)

_NIM_ADD = 0x00000000
_NIM_MODIFY = 0x00000001
_NIM_DELETE = 0x00000002

_NIF_MESSAGE = 0x00000001
_NIF_ICON = 0x00000002
_NIF_TIP = 0x00000004

_TPM_LEFTALIGN = 0x0000
_TPM_RIGHTBUTTON = 0x0002
_TPM_RETURNCMD = 0x0100
_TPM_NONOTIFY = 0x0080

_IMAGE_ICON = 1
_LR_LOADFROMFILE = 0x00000010

_SM_CXSMICON = 49
_SM_CYSMICON = 50

_MF_STRING = 0x00000000
_MF_SEPARATOR = 0x00000800
_MF_DEFAULT = 0x00001000

# NOTIFYICONDATA 结构（GUID/State 等高级字段不用）
class _NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wt.DWORD),
        ("hWnd", wt.HWND),
        ("uID", wt.UINT),
        ("uFlags", wt.UINT),
        ("uCallbackMessage", wt.UINT),
        ("hIcon", wt.HICON),
        ("szTip", ctypes.c_wchar * 128),
        ("dwState", wt.DWORD),
        ("dwStateMask", wt.DWORD),
        ("szInfo", ctypes.c_wchar * 256),
        ("uTimeoutOrVersion", wt.UINT),
        ("szInfoTitle", ctypes.c_wchar * 64),
        ("dwInfoFlags", wt.DWORD),
    ]


class _WNDCLASSW(ctypes.Structure):
    _fields_ = [
        ("style", wt.UINT),
        ("lpfnWndProc", ctypes.WINFUNCTYPE(
            ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM
        )),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wt.HINSTANCE),
        ("hIcon", wt.HICON),
        ("hCursor", ctypes.c_void_p),
        ("hbrBackground", ctypes.c_void_p),
        ("lpszMenuName", wt.LPCWSTR),
        ("lpszClassName", wt.LPCWSTR),
    ]


class _MSG(ctypes.Structure):
    _fields_ = [
        ("hwnd", wt.HWND),
        ("message", wt.UINT),
        ("wParam", wt.WPARAM),
        ("lParam", wt.LPARAM),
        ("time", wt.DWORD),
        ("pt", wt.POINT),
    ]


_user32 = ctypes.windll.user32
_shell32 = ctypes.windll.shell32
_gdi32 = ctypes.windll.gdi32
_kernel32 = ctypes.windll.kernel32
try:
    _wtsapi32 = ctypes.windll.wtsapi32
except Exception:
    _wtsapi32 = None

# 函数签名
# ctypes 缓存同一个 user32 函数。OCR、工具窗口和托盘线程共用标准 POINT。
_user32.GetCursorPos.argtypes = [ctypes.POINTER(wt.POINT)]
_user32.GetCursorPos.restype = wt.BOOL
_user32.GetMessagePos.argtypes = []
_user32.GetMessagePos.restype = wt.DWORD
_user32.MonitorFromPoint.argtypes = [wt.POINT, wt.DWORD]
_user32.MonitorFromPoint.restype = wt.HANDLE
_user32.GetMonitorInfoW.argtypes = [wt.HANDLE, ctypes.POINTER(_EDITOR_MONITORINFO)]
_user32.GetMonitorInfoW.restype = wt.BOOL
_user32.PostMessageW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.PostMessageW.restype = wt.BOOL
WNDPROC = ctypes.WINFUNCTYPE(
    ctypes.c_ssize_t, wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM
)
_user32.DefWindowProcW.argtypes = [wt.HWND, wt.UINT, wt.WPARAM, wt.LPARAM]
_user32.DefWindowProcW.restype = ctypes.c_ssize_t
_user32.CreateWindowExW.restype = wt.HWND
_user32.CreatePopupMenu.restype = wt.HMENU
_user32.CreatePopupMenu.argtypes = []
# AppendMenuW: HMENU, UINT uFlags, UINT_PTR uIDNewItem (可能是命令id 或 子菜单的 HMENU指针), LPCWSTR
# 不声明 argtypes 时会把 64-bit HMENU 当作 c_int 传，导致 OverflowError。
_user32.AppendMenuW.argtypes = [wt.HMENU, wt.UINT, ctypes.c_void_p, wt.LPCWSTR]
_user32.AppendMenuW.restype = wt.BOOL
_user32.TrackPopupMenu.argtypes = [
    wt.HMENU, wt.UINT, ctypes.c_int, ctypes.c_int,
    ctypes.c_int, wt.HWND, ctypes.c_void_p,
]
_user32.TrackPopupMenu.restype = ctypes.c_int
_user32.DestroyMenu.argtypes = [wt.HMENU]
_user32.DestroyMenu.restype = wt.BOOL
_user32.SetForegroundWindow.argtypes = [wt.HWND]
_user32.SetForegroundWindow.restype = wt.BOOL
_user32.RegisterHotKey.argtypes = [wt.HWND, ctypes.c_int, wt.UINT, wt.UINT]
_user32.RegisterHotKey.restype = wt.BOOL
_user32.UnregisterHotKey.argtypes = [wt.HWND, ctypes.c_int]
_user32.UnregisterHotKey.restype = wt.BOOL
_user32.SetTimer.argtypes = [wt.HWND, ctypes.c_size_t, wt.UINT, ctypes.c_void_p]
_user32.SetTimer.restype = ctypes.c_size_t
_user32.KillTimer.argtypes = [wt.HWND, ctypes.c_size_t]
_user32.KillTimer.restype = wt.BOOL
if _wtsapi32 is not None:
    _wtsapi32.WTSRegisterSessionNotification.argtypes = [wt.HWND, wt.DWORD]
    _wtsapi32.WTSRegisterSessionNotification.restype = wt.BOOL
    _wtsapi32.WTSUnRegisterSessionNotification.argtypes = [wt.HWND]
    _wtsapi32.WTSUnRegisterSessionNotification.restype = wt.BOOL
_user32.LoadImageW.argtypes = [
    wt.HINSTANCE, wt.LPCWSTR, wt.UINT, ctypes.c_int, ctypes.c_int, wt.UINT,
]
_user32.LoadImageW.restype = wt.HANDLE
_user32.DestroyIcon.argtypes = [wt.HICON]
_user32.DestroyIcon.restype = wt.BOOL
_user32.GetSystemMetrics.argtypes = [ctypes.c_int]
_user32.GetSystemMetrics.restype = ctypes.c_int
if hasattr(_user32, "GetDpiForWindow"):
    _user32.GetDpiForWindow.argtypes = [wt.HWND]
    _user32.GetDpiForWindow.restype = wt.UINT
if hasattr(_user32, "GetSystemMetricsForDpi"):
    _user32.GetSystemMetricsForDpi.argtypes = [ctypes.c_int, wt.UINT]
    _user32.GetSystemMetricsForDpi.restype = ctypes.c_int
_shell32.Shell_NotifyIconW.argtypes = [wt.DWORD, ctypes.POINTER(_NOTIFYICONDATAW)]
_shell32.Shell_NotifyIconW.restype = wt.BOOL


def _get_tray_icon_size(hwnd=None):
    """返回当前托盘窗口 DPI 对应的小图标像素尺寸。"""
    dpi = 96
    try:
        if hwnd and hasattr(_user32, "GetDpiForWindow"):
            dpi = int(_user32.GetDpiForWindow(hwnd)) or 96
    except Exception:
        dpi = 96

    try:
        if hasattr(_user32, "GetSystemMetricsForDpi"):
            width = _user32.GetSystemMetricsForDpi(_SM_CXSMICON, dpi)
            height = _user32.GetSystemMetricsForDpi(_SM_CYSMICON, dpi)
        else:
            width = _user32.GetSystemMetrics(_SM_CXSMICON)
            height = _user32.GetSystemMetrics(_SM_CYSMICON)
    except Exception:
        width = height = 16
    return max(1, int(width or 16)), max(1, int(height or 16))


def _pil_to_hicon(pil_img, width, height):
    """把各目标尺寸独立绘制为 .ico 并用 LoadImageW 载入。
    注意：**保留 .ico 文件到 stop 时才删**，因为 Windows shell 在
    重绘 tooltip / 切换 DPI 时可能会根据 HICON 重新读取图标数据。"""
    import tempfile
    fd, path = tempfile.mkstemp(suffix=".ico", prefix="screen_search_tray_")
    os.close(fd)
    try:
        # 每一帧都按原生像素独立绘制，禁止 Pillow 从 64x64 自动缩小。
        icon_sizes = (16, 20, 24, 32, 40, 48, 64)
        frames = [_build_tray_icon_image(icon_size) for icon_size in icon_sizes]
        frames[-1].save(
            path,
            format="ICO",
            sizes=[(icon_size, icon_size) for icon_size in icon_sizes],
            append_images=frames[:-1],
        )
        # 必须明确请求 DPI 对应尺寸；0, 0 会固定选中多尺寸 ICO 的第一帧（16x16）。
        hicon = _user32.LoadImageW(
            None, path, _IMAGE_ICON, width, height,
            _LR_LOADFROMFILE,
        )
        if not hicon:
            try:
                os.remove(path)
            except Exception:
                pass
            return None, None
        return hicon, path
    except Exception:
        try:
            os.remove(path)
        except Exception:
            pass
        return None, None


class NativeTray:
    """纯 ctypes 系统托盘图标。使用 GetMessage 阻塞循环，适合在后台线程跑。"""

    def __init__(
        self, tooltip, on_left_click, on_menu_items, on_quit, hotkeys=None,
        on_hotkey_status=None,
    ):
        """
        tooltip: str
        on_left_click: () -> None  左键单击
        on_menu_items: [item, ...]，item = 
            (None, None)                           # 分隔线
            (text, callback)                       # 普通项
            (text, [sub_item, ...])                # 子菜单，递归相同结构
            (text, callback, {"checked": bool})    # 带 ✓ 或 • 标记的项
        on_quit: () -> None
        hotkeys: {id: (modifiers, virtual_key, callback)}
        on_hotkey_status: (registered_ids, failed_errors) -> None
        """
        self.tooltip = tooltip
        self.on_left_click = on_left_click
        self._menu_spec = on_menu_items  # 保留原始 spec，每次 弹菜单时重新展开
        self._quit_cb = on_quit
        self._QUIT_ID = 999
        self._hotkey_specs = dict(hotkeys or {})
        self._registered_hotkeys = {}
        self._hotkey_errors = {}
        self._last_hotkey_state = None
        self._hotkey_status_cb = on_hotkey_status
        # 运行时 cmd_id → callback 映射，弹菜单时重建
        self._cmd_map = {}

        self.hwnd = None
        self.hicon = None
        self._icon_path = None
        self._nid = None
        self._class_name = f"NativeTray_{id(self)}"
        # 一定要用 self 保持 WNDPROC 不被 GC
        self._wndproc = WNDPROC(self._wnd_proc)
        self._running = False

    def _register_hotkeys(self):
        """把核心快捷键绑定到托盘窗口，由 Windows 消息循环长期持有。"""
        self._hotkey_errors = {}
        for hotkey_id, spec in self._hotkey_specs.items():
            hotkey_id = int(hotkey_id)
            if hotkey_id in self._registered_hotkeys:
                continue
            modifiers, virtual_key, callback = spec
            try:
                if _user32.RegisterHotKey(
                    self.hwnd, hotkey_id, int(modifiers), int(virtual_key)
                ):
                    self._registered_hotkeys[hotkey_id] = callback
                else:
                    self._hotkey_errors[hotkey_id] = ctypes.GetLastError()
            except Exception as exc:
                self._hotkey_errors[hotkey_id] = str(exc)
        self._notify_hotkey_status()
        return len(self._registered_hotkeys)

    def _notify_hotkey_status(self, force=False):
        state = (
            tuple(sorted(self._registered_hotkeys)),
            tuple(sorted(self._hotkey_errors.items())),
        )
        if not force and state == getattr(self, "_last_hotkey_state", None):
            return
        self._last_hotkey_state = state
        callback = getattr(self, "_hotkey_status_cb", None)
        if callback is not None:
            try:
                callback(
                    set(self._registered_hotkeys), dict(self._hotkey_errors)
                )
            except Exception:
                pass

    def _recover_hotkeys(self):
        """会话或电源状态变化后，完整释放并重新注册核心快捷键。"""
        self._unregister_hotkeys(notify=False)
        return self._register_hotkeys()

    def _unregister_hotkeys(self, notify=True):
        for hotkey_id in tuple(self._registered_hotkeys):
            try:
                _user32.UnregisterHotKey(self.hwnd, hotkey_id)
            except Exception:
                pass
        self._registered_hotkeys.clear()
        self._hotkey_errors = {}
        if notify:
            self._notify_hotkey_status(force=True)

    def set_menu(self, on_menu_items):
        """运行时更新菜单结构（例如语言切换后）。"""
        self._menu_spec = on_menu_items

    def set_hotkeys(self, hotkeys):
        """从主线程请求托盘消息线程原子替换全部热键。"""
        self._hotkey_specs = dict(hotkeys or {})
        self._last_hotkey_state = None
        if self.hwnd:
            try:
                _user32.PostMessageW(self.hwnd, _WM_UPDATE_HOTKEYS, 0, 0)
            except Exception:
                pass

    def set_tooltip(self, tooltip):
        self.tooltip = tooltip or ""
        if self._nid is not None:
            try:
                self._nid.szTip = self.tooltip[:127]
                # 只提交 tooltip，避免 Explorer 每次状态更新都重新栅格化图标。
                update = _NOTIFYICONDATAW()
                update.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
                update.hWnd = self._nid.hWnd
                update.uID = self._nid.uID
                update.uFlags = _NIF_TIP
                update.szTip = self.tooltip[:127]
                _shell32.Shell_NotifyIconW(_NIM_MODIFY, ctypes.byref(update))
            except Exception:
                pass

    def _register_class(self):
        wc = _WNDCLASSW()
        wc.style = 0
        wc.lpfnWndProc = self._wndproc
        wc.cbClsExtra = 0
        wc.cbWndExtra = 0
        wc.hInstance = _kernel32.GetModuleHandleW(None)
        wc.hIcon = None
        wc.hCursor = None
        wc.hbrBackground = None
        wc.lpszMenuName = None
        wc.lpszClassName = self._class_name
        atom = _user32.RegisterClassW(ctypes.byref(wc))
        # explorer 重启时会广播 TaskbarCreated 消息，收到后重新注册图标
        try:
            self._TaskbarCreated = _user32.RegisterWindowMessageW("TaskbarCreated")
        except Exception:
            self._TaskbarCreated = 0
        return atom

    def _create_hidden_window(self):
        # 使用普通顶层窗口（不显示）而不是 HWND_MESSAGE：
        # HWND_MESSAGE 在部分 Windows shell 上会被认为不合法的托盘图标宿主，
        # explorer 定期清理后导致图标悬停后消失。
        WS_OVERLAPPED = 0x00000000
        self.hwnd = _user32.CreateWindowExW(
            0,
            self._class_name,
            "NativeTrayHidden",
            WS_OVERLAPPED,
            0, 0, 0, 0,
            None, None,
            _kernel32.GetModuleHandleW(None),
            None,
        )
        # 不显示窗口，它只当消息阵的靠山
        try:
            _user32.ShowWindow(self.hwnd, 0)  # SW_HIDE
        except Exception:
            pass
        return self.hwnd

    def _add_icon(self, pil_image):
        icon_width, icon_height = _get_tray_icon_size(self.hwnd)
        self.hicon, self._icon_path = _pil_to_hicon(
            pil_image, icon_width, icon_height
        )
        nid = _NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(_NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = _NIF_MESSAGE | _NIF_ICON | _NIF_TIP
        nid.uCallbackMessage = _WM_TRAYICON
        nid.hIcon = self.hicon or 0
        # szTip 限 127 字符（含结尾符）
        nid.szTip = (self.tooltip or "")[:127]
        # 持有引用防 GC
        self._nid = nid
        ok = _shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(nid))
        return bool(ok)

    def _remove_icon(self):
        if self._nid is not None:
            try:
                _shell32.Shell_NotifyIconW(_NIM_DELETE, ctypes.byref(self._nid))
            except Exception:
                pass
            self._nid = None
        if self.hicon:
            try:
                _user32.DestroyIcon(self.hicon)
            except Exception:
                pass
            self.hicon = None
        if self._icon_path and os.path.exists(self._icon_path):
            try:
                os.remove(self._icon_path)
            except Exception:
                pass
            self._icon_path = None

    def _build_menu(self, spec, cid_counter):
        """递归建 HMENU；返回 hmenu。cid_counter 是 [next_id] 列表包装（供递归字自增）。"""
        hmenu = _user32.CreatePopupMenu()
        for entry in spec:
            if entry[0] is None:
                _user32.AppendMenuW(hmenu, _MF_SEPARATOR, 0, None)
                continue
            text, second = entry[0], entry[1]
            flags = _MF_STRING
            checked = False
            if len(entry) >= 3 and isinstance(entry[2], dict):
                checked = bool(entry[2].get("checked", False))
            if isinstance(second, list):
                # 子菜单：递归先建
                sub = self._build_menu(second, cid_counter)
                MF_POPUP = 0x00000010
                if checked:
                    text = "\u2713 " + text
                _user32.AppendMenuW(hmenu, flags | MF_POPUP, sub, text)
            else:
                cb = second
                cmd_id = cid_counter[0]
                cid_counter[0] += 1
                self._cmd_map[cmd_id] = cb
                if checked:
                    text = "\u2022 " + text
                _user32.AppendMenuW(hmenu, flags, cmd_id, text)
        return hmenu

    def _show_menu(self):
        pt = wt.POINT()
        if not _user32.GetCursorPos(ctypes.byref(pt)):
            # 取右键消息到达时的位置，副屏坐标可能为负。
            pos = _user32.GetMessagePos()
            pt.x = ctypes.c_short(pos & 0xffff).value
            pt.y = ctypes.c_short(pos >> 16).value

        self._cmd_map = {}
        hmenu = self._build_menu(self._menu_spec, [100])
        if not hmenu:
            return
        try:
            _user32.AppendMenuW(hmenu, _MF_SEPARATOR, 0, None)
            _user32.AppendMenuW(hmenu, _MF_STRING, self._QUIT_ID, t("tray_quit"))
            _user32.SetForegroundWindow(self.hwnd)
            cmd = _user32.TrackPopupMenu(
                hmenu,
                _TPM_LEFTALIGN | _TPM_RIGHTBUTTON | _TPM_RETURNCMD | _TPM_NONOTIFY,
                pt.x, pt.y, 0, self.hwnd, None,
            )
        finally:
            _user32.DestroyMenu(hmenu)
            # 按 Win32 通知区域菜单约定，弹出结束后让下一次右键能正常获得焦点。
            _user32.PostMessageW(self.hwnd, _WM_NULL, 0, 0)
        if cmd == self._QUIT_ID:
            try:
                if self._quit_cb:
                    self._quit_cb()
            except Exception:
                pass
            return
        if cmd > 0:
            cb = self._cmd_map.get(cmd)
            if cb:
                try:
                    cb()
                except Exception:
                    pass

    def _wnd_proc(self, hwnd, msg, wparam, lparam):
        # explorer.exe 重启后广播的自愈消息：重新注册托盘图标
        if getattr(self, "_TaskbarCreated", 0) and msg == self._TaskbarCreated:
            try:
                if self._nid is not None:
                    _shell32.Shell_NotifyIconW(_NIM_ADD, ctypes.byref(self._nid))
            except Exception:
                pass
            self._recover_hotkeys()
            return 0
        if msg == _WM_TIMER and int(wparam) == _HOTKEY_RETRY_TIMER_ID:
            if len(self._registered_hotkeys) < len(self._hotkey_specs):
                self._register_hotkeys()
            return 0
        if msg == _WM_UPDATE_HOTKEYS:
            self._recover_hotkeys()
            return 0
        if msg == _WM_POWERBROADCAST and int(wparam) in (
            _PBT_APMRESUMESUSPEND, _PBT_APMRESUMEAUTOMATIC,
        ):
            self._recover_hotkeys()
            return 1
        if msg == _WM_WTSSESSION_CHANGE and int(wparam) in (
            _WTS_CONSOLE_CONNECT, _WTS_REMOTE_CONNECT,
            _WTS_SESSION_LOGON, _WTS_SESSION_UNLOCK,
        ):
            self._recover_hotkeys()
            return 0
        if msg == _WM_HOTKEY:
            callback = self._registered_hotkeys.get(int(wparam))
            if callback is not None:
                try:
                    callback()
                except Exception:
                    pass
            return 0
        if msg == _WM_TRAYICON:
            # lParam 低字节＝鼠标消息
            m = lparam & 0xFFFF
            if m == _WM_LBUTTONUP:
                try:
                    if self.on_left_click:
                        self.on_left_click()
                except Exception:
                    pass
            elif m == _WM_RBUTTONUP:
                self._show_menu()
            return 0
        if msg == _WM_DESTROY:
            _user32.PostQuitMessage(0)
            return 0
        return _user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    # -------- 对外 API --------
    def run(self, pil_image):
        """阅 重。阻塞当前线程直到 stop。应在后台线程调用。"""
        self._register_class()
        self._create_hidden_window()
        self._register_hotkeys()
        try:
            _user32.SetTimer(
                self.hwnd, _HOTKEY_RETRY_TIMER_ID,
                _HOTKEY_RETRY_INTERVAL_MS, None,
            )
        except Exception:
            pass
        if _wtsapi32 is not None:
            try:
                _wtsapi32.WTSRegisterSessionNotification(
                    self.hwnd, _NOTIFY_FOR_THIS_SESSION
                )
            except Exception:
                pass
        self._add_icon(pil_image)
        self._running = True
        msg = _MSG()
        while self._running:
            r = _user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
            if r == 0 or r == -1:
                break
            _user32.TranslateMessage(ctypes.byref(msg))
            _user32.DispatchMessageW(ctypes.byref(msg))
        try:
            _user32.KillTimer(self.hwnd, _HOTKEY_RETRY_TIMER_ID)
        except Exception:
            pass
        if _wtsapi32 is not None:
            try:
                _wtsapi32.WTSUnRegisterSessionNotification(self.hwnd)
            except Exception:
                pass
        self._unregister_hotkeys(notify=False)
        self._remove_icon()
        try:
            _user32.DestroyWindow(self.hwnd)
        except Exception:
            pass
        try:
            _user32.UnregisterClassW(self._class_name, _kernel32.GetModuleHandleW(None))
        except Exception:
            pass

    def stop(self):
        """从外部线程安全调用：发 WM_QUIT 给托盘线程。"""
        self._running = False
        if self.hwnd:
            try:
                # 向托盘窗口发 WM_CLOSE / WM_DESTROY 让 GetMessage 退出
                _user32.PostMessageW(self.hwnd, _WM_DESTROY, 0, 0)
            except Exception:
                pass


# ============================================================
#                 区域截图选择层
# ============================================================
def _float_position(region, bounds, width, height, gap=8, avoid=None):
    """Choose an absolute position, allowing the bar to exceed the selection."""
    x, y, w, h = region
    left, top, sw, sh = bounds
    right, bottom = left + sw, top + sh
    cx = max(left, min(x + (w - width) // 2, right - width))
    cy = max(top, min(y + (h - height) // 2, bottom - height))
    for gx, gy in ((cx, y - height - gap), (cx, y + h + gap),
                   (x + w + gap, cy), (x - width - gap, cy)):
        if left <= gx <= right - width and top <= gy <= bottom - height:
            return int(gx), int(gy)
    gy = max(top, min(y + gap, bottom - height))
    if avoid:
        ax, ay, aw, ah = avoid
        if ax < cx + width and ax + aw > cx and ay < gy + height and ay + ah > gy:
            gy = max(top, min(y + h - height - gap, bottom - height))
    return int(cx), int(gy)


def _position_prompt(win, region, bounds, *, centered=False):
    win.update_idletasks()
    width = min(bounds[2], win.winfo_reqwidth())
    height = min(bounds[3], win.winfo_reqheight())
    if centered and region[2] >= width + 12 and region[3] >= height + 12:
        x = region[0] + (region[2] - width) // 2
        y = region[1] + (region[3] - height) // 2
    else:
        x, y = _float_position(region, bounds, width, height)
    _place_ocr_window(win, x, y, width, height)


class RegionCaptureWindow:
    def __init__(self, root, image, vx, vy, vw, vh, on_ocr, on_copy, on_close):
        self.root = root
        self.vx, self.vy, self.vw, self.vh = vx, vy, vw, vh
        self._source_image = image
        self._display_image = image
        if image.size != (vw, vh):
            self._display_image = image.resize((vw, vh), Image.LANCZOS)
        self._on_ocr_callback = on_ocr
        self._on_copy_callback = on_copy
        self._on_close_callback = on_close
        self._start = None
        self._selection = None
        self._rectangle = None
        self._toolbar = None
        self.alive = True

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        _place_ocr_window(self.win, vx, vy, vw, vh)
        self.win.attributes("-topmost", True)
        self.canvas = tk.Canvas(
            self.win, width=vw, height=vh, highlightthickness=0, bd=0,
            cursor="crosshair",
        )
        self.canvas.pack(fill="both", expand=True)
        self._photo = ImageTk.PhotoImage(self._display_image, master=self.win)
        self.canvas.create_image(0, 0, anchor="nw", image=self._photo)
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.canvas.bind("<Button-3>", lambda _event: self.close())
        self.win.bind("<Escape>", lambda _event: self.close())
        self.win.bind("<Return>", lambda e: self._run_ocr()
                      if not isinstance(e.widget, tk.Button) else None)
        try:
            self.win.grab_set()
            self.win.focus_force()
        except Exception:
            pass

    def _destroy_toolbar(self):
        if self._toolbar is not None:
            try:
                self._toolbar.destroy()
            except Exception:
                pass
            self._toolbar = None

    def _on_press(self, event):
        self._destroy_toolbar()
        self._selection = None
        self._start = (max(0, min(self.vw, event.x)), max(0, min(self.vh, event.y)))
        if self._rectangle is not None:
            self.canvas.delete(self._rectangle)
        x, y = self._start
        self._rectangle = self.canvas.create_rectangle(
            x, y, x, y, outline="#4a90e2", width=2, fill="",
        )

    def _on_drag(self, event):
        if self._start is None or self._rectangle is None:
            return
        x = max(0, min(self.vw, event.x))
        y = max(0, min(self.vh, event.y))
        self.canvas.coords(self._rectangle, self._start[0], self._start[1], x, y)

    def _on_release(self, event):
        if self._start is None:
            return
        end_x = max(0, min(self.vw, event.x))
        end_y = max(0, min(self.vh, event.y))
        x1, x2 = sorted((self._start[0], end_x))
        y1, y2 = sorted((self._start[1], end_y))
        self._start = None
        width, height = x2 - x1, y2 - y1
        if width < 45 or height < 24:
            self._selection = None
            if self._rectangle is not None:
                self.canvas.delete(self._rectangle)
                self._rectangle = None
            self._show_toolbar(hint=(end_x, end_y))
            return
        self._selection = (x1, y1, x2, y2)
        self.canvas.coords(self._rectangle, x1, y1, x2, y2)
        # 松开鼠标即进入“已确认选区”状态：改用更醒目的实线描边，
        # 并提升到画布顶层，避免冻结截图内容掩盖选区边界。
        self.canvas.itemconfigure(
            self._rectangle, outline="#00c8ff", width=3, dash=(),
        )
        self.canvas.tag_raise(self._rectangle)
        self._show_toolbar()

    def _selection_image(self):
        if self._selection is None:
            return None
        x1, y1, x2, y2 = self._selection
        source_w, source_h = self._source_image.size
        sx = source_w / max(1, self.vw)
        sy = source_h / max(1, self.vh)
        crop = self._source_image.crop((
            round(x1 * sx), round(y1 * sy), round(x2 * sx), round(y2 * sy),
        ))
        target_size = (max(1, x2 - x1), max(1, y2 - y1))
        if crop.size != target_size:
            crop = crop.resize(target_size, Image.LANCZOS)
        return crop

    def _region(self):
        x1, y1, x2, y2 = self._selection
        return (self.vx + x1, self.vy + y1, x2 - x1, y2 - y1)

    def _show_toolbar(self, hint=None):
        self._destroy_toolbar()
        toolbar = tk.Frame(self.win, bg=UI_PANEL, highlightbackground="#52667d",
                           highlightthickness=1)
        self._toolbar = toolbar
        if hint:
            region = (self.vx + hint[0], self.vy + hint[1], 1, 1)
            _label(toolbar, t("region_too_small"), color="#ffdb93").pack(padx=12, pady=8)
            toolbar.after(1800, self._destroy_toolbar)
        else:
            region = self._region()
            for key, callback in (("region_ocr", self._run_ocr),
                                  ("region_copy", self._copy), ("region_close", self.close)):
                _button(toolbar, t(key), callback, primary=key == "region_ocr").pack(
                    side="left", padx=4, pady=5)
        toolbar.update_idletasks()
        x, y = _float_position(region, (self.vx, self.vy, self.vw, self.vh),
                               toolbar.winfo_reqwidth(), toolbar.winfo_reqheight())
        toolbar.place(x=x-self.vx, y=y-self.vy)
        toolbar.lift()

    def _run_ocr(self):
        if self._selection is None:
            return
        region = self._region()
        image = self._selection_image()
        full_image = self._display_image.copy()
        self._destroy(notify=False)
        self._on_ocr_callback(region, image, full_image)

    def _copy(self):
        if self._selection is None:
            return
        region = self._region()
        image = self._selection_image()
        self._destroy(notify=False)
        self._on_copy_callback(region, image)

    def _destroy(self, notify):
        if not self.alive:
            return
        self.alive = False
        self._destroy_toolbar()
        try:
            self.win.grab_release()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        if notify:
            self._on_close_callback()

    def close(self):
        self._destroy(notify=True)


# ============================================================
#              持久区域描边（跨 OCR/复制阶段）
# ============================================================
class RegionOutlineWindow:
    """用四个窄窗口描出选区边界，不遮挡选区内部及搜索栏交互。"""

    def __init__(self, root, region, color="#00c8ff", thickness=3):
        self.root = root
        self.region = tuple(int(value) for value in region)
        self.color = color
        self.thickness = max(1, int(thickness))
        self.alive = True
        self._edges = []
        self._build()

    def _build(self):
        x, y, width, height = self.region
        if width <= 0 or height <= 0:
            self.alive = False
            return
        edge = min(self.thickness, width, height)
        geometries = (
            (width, edge, x, y),
            (width, edge, x, y + height - edge),
            (edge, height, x, y),
            (edge, height, x + width - edge, y),
        )
        for edge_width, edge_height, edge_x, edge_y in geometries:
            win = tk.Toplevel(self.root)
            win.overrideredirect(True)
            win.configure(bg=self.color)
            win.attributes("-topmost", True)
            try:
                # Windows 上禁止激活，避免描边抢走搜索框焦点。
                win.attributes("-disabled", True)
            except Exception:
                pass
            _place_ocr_window(win, edge_x, edge_y, edge_width, edge_height)
            self._edges.append(win)

    def lift(self):
        if not self.alive:
            return
        for edge in self._edges:
            try:
                edge.lift()
            except Exception:
                pass

    def close(self):
        if not self.alive:
            return
        self.alive = False
        for edge in self._edges:
            try:
                edge.destroy()
            except Exception:
                pass
        self._edges.clear()


# ============================================================
#                 主应用
# ============================================================
def _rapid_lines(items):
    """Group adjacent boxes into reading rows, preserving each box's coordinates."""
    rows = []
    for item in sorted(items, key=lambda b: (b["cy"], b["x"])):
        if rows:
            first = rows[-1][0]
            if abs(first["cy"] - item["cy"]) <= .45 * min(first["h"], item["h"]):
                rows[-1].append(item)
                continue
        rows.append([item])
    for row in rows:
        previous = None
        for box in sorted(row, key=lambda b: b["x"]):
            if previous:
                gap = box["x"] - (previous["x"] + previous["w"])
                height = min(previous["h"], box["h"])
                if gap > 3 * height:
                    previous = None
                elif gap < 0:
                    # Some small regions produce overlapping detection boxes.
                    # Only merge a repeated sequence with physical overlap.
                    a, b = previous["text"], box["text"]
                    step = box["w"] / max(1, len(b))
                    for n in range(min(len(a), len(b), 12), 1, -1):
                        if a[-n:] == b[:n] and -gap >= .4 * n * step:
                            box = dict(box, text=b[n:], x=box["x"] + n * step,
                                       w=box["w"] - n * step)
                            break
                    if not box["text"]:
                        continue
            space = previous is not None and gap > .24 * height
            yield box, previous is None, space
            previous = box


class ScreenSearchApp:
    def __init__(self):
        self.root = tk.Tk()
        self.root.withdraw()
        self.overlay = None
        self.event_queue = queue.Queue()
        self._busy = False
        self._splash = None
        self._ocr_thread = None
        self._ocr_result = None
        self._ocr_deadline = 0.0
        self._ocr_generation = 0        # 防竞态：每次启动拍 +1，旧线程回写前需校验
        self._ocr_lock = threading.Lock()  # 确保 RapidOCR 实例不被两个线程同时调用
        self._ocr_stuck_threads = {}    # engine name -> timed-out worker (bounded)
        self._ocr_active_engine = None
        self._tray_icon = None
        self._tray_thread = None
        self._last_hotkey_failure_ids = None
        self._registered_ids = set()
        self._failed_hotkeys = {}
        self._quit_requested = False
        self._settings_window = None
        self._keylog_viewer = None
        self._capture_bounds = None
        self._region_capture = None
        self._region_outline = None
        self._region_toast = None
        self._text_editors = set()
        self._rapid_ocr = None            # RapidOCR 实例（启动时初始化并常驻）
        self.settings = _load_app_settings()

        # 启动后台预热 RapidOCR（首次约 1-2s 加载，不阻主循环）
        if _RAPIDOCR_AVAILABLE:
            def _preload_rapid():
                try:
                    self._rapid_ocr = RapidOCR()
                except Exception as e:
                    print(f"[RapidOCR] init failed, fallback to winocr: {e}")
                    self._rapid_ocr = None
            threading.Thread(target=_preload_rapid, daemon=True).start()

        # 输入记录
        self.keylog_store = KeyLogStore()
        # 启动时清一次过期
        threading.Thread(target=self.keylog_store.cleanup, daemon=True).start()

        # Esc 与输入记录仍使用非阻塞键盘钩子；三个核心快捷键由托盘窗口
        # 使用 RegisterHotKey 持有，避免低级钩子线程长时间运行后失效。
        # One dispatch per physical press, including when a transparent area lost focus.
        keyboard.on_release_key(ESC_HOTKEY, self._on_esc, suppress=False)

        # 键盘钩子仅负责输入记录；核心快捷键不再依赖该钩子的寿命。
        self.key_hooker = KeyHooker(self.keylog_store, self)
        self.key_hooker.start()

        # 剪贴板监听
        self.clip_watcher = ClipboardWatcher(self.keylog_store)
        global _CLIP_WATCHER_REF
        _CLIP_WATCHER_REF = self.clip_watcher
        self.clip_watcher.start()

        # UIA IME 中文捕获，传入 key_hooker 以便提交时清拼音缓冲
        self.uia_watcher = UIAWatcher(self.keylog_store, self.key_hooker)
        self.uia_watcher.start()

        self.root.after(50, self._pump_events)

    def _privacy_status_text(self):
        return _privacy_status(self.keylog_store)

    def _compose_tray_tooltip(self):
        return t("tray_tooltip") + "\n" + self._privacy_status_text()

    def _on_privacy_changed(self):
        if self._keylog_viewer is not None:
            self._keylog_viewer._refresh_status()
        try:
            if self._tray_icon is not None:
                self._tray_icon.set_tooltip(self._compose_tray_tooltip())
        except Exception:
            pass

    # ---------- 事件回调 ----------
    def _on_hotkey_ocr(self):
        self.event_queue.put("toggle_ocr")

    def _on_hotkey_history(self):
        self.event_queue.put("show_keylog")

    def _on_hotkey_new_text(self):
        self.event_queue.put("new_text")

    def _on_native_hotkey_status(self, registered_ids, failed_errors):
        self.event_queue.put((
            "hotkey_status", set(registered_ids), dict(failed_errors)
        ))

    def _on_esc(self, event=None):
        target = self.overlay or self._region_capture or self._splash or self._region_toast
        if target is not None:
            self.event_queue.put(("escape", target))

    def _dismiss_ocr(self, target):
        if target is self.overlay and target.alive:
            target._on_escape()
        elif target is self._region_capture and target.alive:
            target.close()
        elif target is self._splash:
            self._cancel_active_ocr()
        elif target is self._region_toast:
            self._close_region_toast()
            self._close_region_outline()

    def _on_tray_click(self, icon=None, item=None):
        self.event_queue.put("toggle_ocr")

    def _on_tray_quit(self, icon=None, item=None):
        self.event_queue.put("quit")

    def _pump_events(self):
        try:
            while True:
                ev = self.event_queue.get_nowait()
                if ev == "toggle_ocr":
                    self._toggle_ocr()
                elif isinstance(ev, tuple) and ev[0] == "escape":
                    self._dismiss_ocr(ev[1])
                elif ev == "show_settings":
                    self._show_settings()
                elif ev == "show_keylog":
                    self._show_keylog()
                elif ev == "new_text":
                    self._open_new_text_document()
                elif isinstance(ev, tuple) and ev[0] == "hotkey_status":
                    self._handle_hotkey_status(ev[1], ev[2])
                elif ev == "quit":
                    if self._shutdown():
                        return
        except queue.Empty:
            pass
        self.root.after(50, self._pump_events)

    def _cancel_active_ocr(self):
        self._ocr_generation += 1
        if self._ocr_thread is not None and self._ocr_thread.is_alive():
            if self._ocr_active_engine:
                self._ocr_stuck_threads[self._ocr_active_engine] = self._ocr_thread
        try:
            if self._splash is not None:
                self._splash.destroy()
        except Exception:
            pass
        self._splash = None
        self._ocr_thread = None
        self._ocr_result = None
        self._ocr_ctx = None
        self._ocr_active_engine = None
        self._busy = False
        self._close_region_outline()

    def _handle_hotkey_status(self, registered_ids, failed_errors):
        self._registered_ids = set(registered_ids)
        self._failed_hotkeys = dict(failed_errors)
        if self._settings_window is not None:
            self._settings_window.refresh_hotkeys()
        failed_ids = tuple(sorted(failed_errors))
        if not failed_ids:
            self._last_hotkey_failure_ids = ()
            return
        if self._settings_window is not None or failed_ids == self._last_hotkey_failure_ids:
            return
        self._last_hotkey_failure_ids = failed_ids
        current = self.settings.get("hotkeys", DEFAULT_APP_SETTINGS["hotkeys"])
        labels = {
            1: _display_hotkey(current["ocr"]),
            2: _display_hotkey(current["history"]),
            3: _display_hotkey(current["new_text"]),
        }
        messagebox.showwarning(
            t("hotkey_register_failed_title"),
            t(
                "hotkey_register_failed",
                hotkeys="\n".join(labels.get(item, str(item)) for item in failed_ids),
            ),
            parent=self.root,
        )

    def _open_new_text_document(self):
        """打开一个独立的内置文本编辑器窗口。"""
        editor = None

        def _on_closed():
            self._text_editors.discard(editor)

        editor = TextDocumentWindow(self.root, on_closed=_on_closed)
        self._text_editors.add(editor)

    def _show_settings(self):
        # 若已存在则前置
        if self._settings_window is not None:
            try:
                if self._settings_window.win.winfo_exists():
                    self._settings_window.win.lift()
                    try:
                        self._settings_window.win.focus_force()
                    except Exception:
                        pass
                    return
            except Exception:
                pass
        self._settings_window = SettingsWindow(
            self.root, self.keylog_store, app=self
        )

    def _show_keylog(self):
        if self._keylog_viewer is not None:
            try:
                if self._keylog_viewer.win.winfo_exists():
                    self._keylog_viewer.win.lift()
                    self._keylog_viewer._reload()
                    try:
                        self._keylog_viewer.win.focus_force()
                    except Exception:
                        pass
                    return
            except Exception:
                pass
        self._keylog_viewer = KeyLogViewer(
            self.root, self.keylog_store, app=self
        )

    def _hotkey_specs(self):
        hotkeys = self.settings.get("hotkeys", DEFAULT_APP_SETTINGS["hotkeys"])
        callbacks = {
            "ocr": self._on_hotkey_ocr,
            "history": self._on_hotkey_history,
            "new_text": self._on_hotkey_new_text,
        }
        specs = {}
        for hotkey_id, name in enumerate(("ocr", "history", "new_text"), 1):
            modifiers, virtual_key, _canonical = _parse_hotkey(hotkeys[name])
            specs[hotkey_id] = (modifiers, virtual_key, callbacks[name])
        return specs

    def apply_app_settings(self, hotkeys, ocr_engine):
        self.settings = _save_app_settings({
            "hotkeys": hotkeys,
            "ocr_engine": ocr_engine,
        })
        if self._tray_icon is not None:
            self._registered_ids.clear()
            self._failed_hotkeys.clear()
            self._tray_icon.set_hotkeys(self._hotkey_specs())
            self._tray_icon.set_menu(self._build_tray_menu_spec())

    def _build_tray_menu_spec(self, switch_lang=None):
        del switch_lang
        settings = getattr(self, "settings", DEFAULT_APP_SETTINGS)
        hotkeys = settings.get("hotkeys", DEFAULT_APP_SETTINGS["hotkeys"])
        return [
            (t("tray_ocr", hotkey=_display_hotkey(hotkeys["ocr"])), lambda: self.event_queue.put("toggle_ocr")),
            (t("tray_history", hotkey=_display_hotkey(hotkeys["history"])), lambda: self.event_queue.put("show_keylog")),
            (t("tray_new_text", hotkey=_display_hotkey(hotkeys["new_text"])), lambda: self.event_queue.put("new_text")),
            (t("tray_settings"), lambda: self.event_queue.put("show_settings")),
        ]

    def _start_tray(self):
        image = _build_tray_icon_image(64)

        def _build_menu_spec():
            return self._build_tray_menu_spec()

        self._tray_icon = NativeTray(
            tooltip=self._compose_tray_tooltip(),
            on_left_click=lambda: self.event_queue.put("toggle_ocr"),
            on_menu_items=_build_menu_spec(),
            on_quit=lambda: self.event_queue.put("quit"),
            hotkeys=self._hotkey_specs(),
            on_hotkey_status=self._on_native_hotkey_status,
        )

        # 语言切换时→重建菜单 & tooltip
        def _on_lang_change():
            try:
                if self._tray_icon is not None:
                    self._tray_icon.set_menu(_build_menu_spec())
                    self._tray_icon.set_tooltip(self._compose_tray_tooltip())
            except Exception:
                pass

        register_lang_listener(_on_lang_change)
        self._tray_lang_listener = _on_lang_change

        self._tray_thread = threading.Thread(
            target=self._tray_icon.run, args=(image,), daemon=True
        )
        self._tray_thread.start()

    def _shutdown(self):
        # Cancelling any prompt keeps every editor and the event pump.
        store = getattr(self, "keylog_store", None)
        if store is not None and store.privacy_unsaved:
            if not messagebox.askyesno(t("settings_title"), t("quit_unsaved"),
                                       parent=self.root, default="no"):
                self._show_settings()
                self._settings_window._show(1)
                return False
        editors = list(self._text_editors)
        for editor in editors:
            if not editor._confirm_save_changes():
                return False
        self._quit_requested = True
        for editor in editors:
            editor._close(confirmed=True)
        try:
            if self.overlay is not None and self.overlay.alive:
                self.overlay.close()
        except Exception:
            pass
        try:
            if self._region_capture is not None and self._region_capture.alive:
                self._region_capture.close()
        except Exception:
            pass
        try:
            if self._splash is not None:
                self._cancel_active_ocr()
        except Exception:
            pass
        self._close_region_outline()
        self._close_region_toast()
        try:
            self.clip_watcher.stop()
        except Exception:
            pass
        try:
            self.uia_watcher.stop()
        except Exception:
            pass
        try:
            if self._tray_icon is not None:
                self._tray_icon.stop()
        except Exception:
            pass
        try:
            keyboard.unhook_all()
        except Exception:
            pass
        try:
            self.root.quit()
        except Exception:
            pass

        return True

    # ---------- OCR 主流程 ----------
    def _toggle_ocr(self):
        if self._busy:
            if self._region_capture is not None and self._region_capture.alive:
                self._region_capture.close()
            return
        if self.overlay is not None and self.overlay.alive:
            self.overlay.close()
            self.overlay = None
        self._start_capture()

    def _start_capture(self):
        """冻结鼠标所在显示器并进入十字光标框选。"""
        self._busy = True
        self._close_region_outline()
        self._close_region_toast()
        try:
            left, top, right, bottom = _monitor_bounds_at_cursor()
            vx, vy = left, top
            vw, vh = right - left, bottom - top
            self._capture_bounds = (vx, vy, vw, vh)
            image = ImageGrab.grab(bbox=(left, top, right, bottom), all_screens=True)
            self._region_capture = RegionCaptureWindow(
                self.root, image, vx, vy, vw, vh,
                on_ocr=self._on_region_ocr,
                on_copy=self._on_region_copy,
                on_close=self._on_region_close,
            )
        except Exception as exc:
            self._busy = False
            self._region_capture = None
            self._toast(t("ocr_screencap_fail", err=exc))

    def _on_region_close(self):
        self._region_capture = None
        self._busy = False

    def _on_region_copy(self, region, image):
        self._region_capture = None
        self._busy = False
        self._show_region_outline(region)
        try:
            _copy_image_to_clipboard(image, self.root)
            self._toast(
                t("region_copy_ok"), region=region,
                on_close=self._close_region_outline,
            )
        except (OSError, MemoryError, tk.TclError):
            self._toast(t("copy_failed"), region=region, retry=lambda: self._on_region_copy(
                region, image), on_close=self._close_region_outline)

    def _on_region_ocr(self, region, image, full_image):
        capture = self._region_capture
        capture_bounds = (capture.vx, capture.vy, capture.vw, capture.vh)
        self._capture_bounds = capture_bounds
        self._region_capture = None
        self._busy = False
        self._show_region_outline(region)
        self._begin_region_ocr(region, image, full_image, capture_bounds)

    def _show_region_outline(self, region):
        self._close_region_outline()
        try:
            self._region_outline = RegionOutlineWindow(self.root, region)
        except Exception:
            self._region_outline = None

    def _close_region_outline(self):
        outline = getattr(self, "_region_outline", None)
        self._region_outline = None
        if outline is not None:
            try:
                outline.close()
            except Exception:
                pass

    def _close_region_toast(self):
        toast = getattr(self, "_region_toast", None)
        self._region_toast = None
        if toast is not None:
            try:
                toast.destroy()
            except Exception:
                pass

    def _choose_ocr_engine(self):
        self._ocr_stuck_threads = {
            name: worker for name, worker in self._ocr_stuck_threads.items()
            if worker is not None and worker.is_alive()
        }
        rapid_ready = (
            getattr(self, "_rapid_ocr", None) is not None
            and "rapid" not in self._ocr_stuck_threads
        )
        preference = self.settings.get("ocr_engine", "auto")
        if preference == "winocr":
            active_engine = "winocr"
        elif preference == "rapid":
            active_engine = "rapid" if rapid_ready else "winocr"
        else:
            active_engine = "rapid" if rapid_ready else "winocr"
        if active_engine in self._ocr_stuck_threads:
            return None
        return active_engine

    def _begin_region_ocr(self, region, image, full_image, capture_bounds):
        active_engine = self._choose_ocr_engine()
        if active_engine is None:
            self._toast(t("ocr_busy"), region=region, retry=self._start_capture,
                        on_close=self._close_region_outline)
            return
        self._busy = True
        vx, vy, vw, vh = capture_bounds

        self._splash = tk.Toplevel(self.root)
        self._splash.overrideredirect(True)
        self._splash.attributes("-topmost", True)
        self._splash.configure(bg=UI_PANEL)
        _label(self._splash, t("ocr_loading"), bold=True).pack(side="left", padx=14, pady=10)
        _button(self._splash, t("btn_cancel"), self._cancel_active_ocr).pack(
            side="right", padx=6, pady=6)
        _position_prompt(self._splash, region, capture_bounds, centered=True)

        self._ocr_result = {}
        self._ocr_deadline = time.monotonic() + OCR_TIMEOUT_SEC
        # 防竞态：每次启动产生一个新 generation，旧线程回写前先比对
        self._ocr_generation += 1
        gen = self._ocr_generation
        result = self._ocr_result

        # RapidOCR 尚未就绪时使用 Windows OCR。
        engine = self._rapid_ocr if active_engine == "rapid" else None
        rgb_img = image.convert("RGB") if engine is not None else None
        self._ocr_active_engine = active_engine

        ocr_lock = self._ocr_lock

        def do_ocr():
            try:
                if engine is not None:
                    with ocr_lock:
                        # 二次确认 generation：拿到锁时已作废则直接退出
                        if gen != self._ocr_generation:
                            return
                        arr = np.array(rgb_img)  # allocate only after acquiring the engine lock
                        out, elapse = engine(arr)
                    if gen != self._ocr_generation:
                        return  # 结果已无主，丢弃
                    result["rapid"] = out
                else:
                    r = winocr.recognize_pil_sync(image, OCR_LANG)
                    if gen != self._ocr_generation:
                        return
                    result["result"] = r
            except Exception as e:
                if gen == self._ocr_generation:
                    result["error"] = e

        self._ocr_thread = threading.Thread(target=do_ocr, daemon=True)
        self._ocr_thread.start()

        self._ocr_ctx = {
            "vx": vx, "vy": vy, "vw": vw, "vh": vh,
            "img": full_image, "region": region,
        }
        self.root.after(30, self._poll_ocr, gen)

    def _poll_ocr(self, gen):
        if not self._busy or gen != self._ocr_generation:
            return
        if self._ocr_thread and self._ocr_thread.is_alive():
            if time.monotonic() > self._ocr_deadline:
                # 超时：提升 generation，旧线程无法再写回任何结果
                self._ocr_generation += 1
                if self._ocr_thread is not None and self._ocr_thread.is_alive():
                    self._ocr_stuck_threads[self._ocr_active_engine] = self._ocr_thread
                self._finish_capture(timeout=True)
                return
            self.root.after(30, self._poll_ocr, gen)
            return
        self._finish_capture(timeout=False)

    def _finish_capture(self, timeout=False):
        try:
            if self._splash is not None:
                self._splash.destroy()
        except Exception:
            pass
        self._splash = None
        capture_region = None
        if self._ocr_ctx is not None:
            capture_region = self._ocr_ctx.get("region")

        try:
            if timeout:
                self._toast(
                    t("ocr_timeout", sec=OCR_TIMEOUT_SEC), region=capture_region,
                    on_close=self._close_region_outline, retry=self._start_capture,
                )
                return

            if "error" in self._ocr_result:
                self._toast(
                    t("ocr_fail", err=self._ocr_result['error']),
                    region=capture_region,
                    on_close=self._close_region_outline, retry=self._start_capture,
                )
                return

            words = []
            lines_index = []
            ctx = self._ocr_ctx or {}
            region = ctx.get("region", (ctx.get("vx", 0), ctx.get("vy", 0), ctx.get("vw", 1), ctx.get("vh", 1)))
            offset_x, offset_y = region[0], region[1]

            if "rapid" in self._ocr_result:
                # ---- RapidOCR 输出解析 ----
                # 格式：[[box(4x2), text, score], ...] 或 None
                out = self._ocr_result["rapid"] or []
                items = []
                for entry in out:
                    try:
                        box, text, score = entry[0], entry[1], entry[2]
                        if not text:
                            continue
                        xs = [p[0] for p in box]
                        ys = [p[1] for p in box]
                        x0 = min(xs); x1 = max(xs)
                        y0 = min(ys); y1 = max(ys)
                        items.append({
                            "text": str(text),
                            "x": float(x0) + offset_x,
                            "y": float(y0) + offset_y,
                            "w": float(x1 - x0),
                            "h": float(y1 - y0),
                            "cy": float((y0 + y1) / 2) + offset_y,
                        })
                    except Exception:
                        continue
                for it, new_row, separator in _rapid_lines(items):
                    if new_row:
                        lines_index.append({"text": "", "char_to_word": [], "word_ids": []})
                    line_idx = len(lines_index) - 1
                    line = lines_index[-1]
                    if separator:
                        line["text"] += " "
                        line["char_to_word"].append(-1)
                    line_word_ids = line["word_ids"]
                    text = it["text"]
                    n = len(text)
                    if n == 0:
                        continue
                    # 按字符类型估算各字宽，再归一到检测框。
                    # 适合 RapidOCR 行 bbox 内 padding + 可能丢失的空格情景：
                    # → 只要行 bbox 左边对齐首字，后面字就能自行堆叠到正确位置，不会因行末 padding 而相对右飘。
                    line_h = max(1.0, float(it["h"]))
                    cjk_w = line_h * 0.98
                    ascii_w = line_h * 0.55
                    space_w = line_h * 0.35
                    def _phys_w(c):
                        if _is_cjk(c):
                            return cjk_w
                        if c == " ":
                            return space_w
                        return ascii_w
                    widths = [_phys_w(c) for c in text]
                    pad_x = min(6.0, line_h * 0.15)
                    x_start = it["x"] + pad_x
                    avail = max(1.0, it["w"] - 2.0 * pad_x)
                    total = sum(widths) or 1.0
                    widths = [w * avail / total for w in widths]
                    # 可见 bbox 居中收缩 22%，防止小偏移时物理跨到邻字
                    VIS_SHRINK = 0.78
                    cursor = x_start
                    for i, ch in enumerate(text):
                        cell_left = cursor
                        cell_w = widths[i]
                        cursor += cell_w
                        cx = cell_left + cell_w * 0.5
                        vis_w = cell_w * VIS_SHRINK
                        vis_x = cx - vis_w * 0.5
                        word_idx = len(words)
                        words.append({
                            "text": ch,
                            "x": vis_x,
                            "y": it["y"],
                            "w": vis_w,
                            "h": it["h"],
                            "line_id": line_idx,
                            "pos_in_line": len(line_word_ids),
                        })
                        line_word_ids.append(word_idx)
                        line["char_to_word"].append(word_idx)
                    line["text"] += text
            else:
                # ---- winocr 回退分支（原逻辑）----
                result = self._ocr_result.get("result") or {}

                for line in result.get("lines", []):
                    line_chars = []
                    line_word_ids = []
                    line_idx = len(lines_index)
                    word_list = line.get("words", []) or []
                    for i, w in enumerate(word_list):
                        br = w.get("bounding_rect") or {}
                        word_idx = len(words)
                        words.append({
                            "text": w.get("text", ""),
                            "x": float(br.get("x", 0)) + offset_x,
                            "y": float(br.get("y", 0)) + offset_y,
                            "w": float(br.get("width", 0)),
                            "h": float(br.get("height", 0)),
                            "line_id": line_idx,
                            "pos_in_line": i,
                        })
                        line_word_ids.append(word_idx)
                        w_text = w.get("text", "") or ""
                        for ch in w_text:
                            line_chars.append((ch, word_idx))
                        if i < len(word_list) - 1:
                            nxt_txt = word_list[i + 1].get("text", "") or ""
                            if _is_cjk(w_text) and _is_cjk(nxt_txt):
                                pass
                            else:
                                line_chars.append((" ", -1))
                    line_text = "".join(c for c, _ in line_chars)
                    char_to_word = [wi for _, wi in line_chars]
                    lines_index.append({
                        "text": line_text,
                        "char_to_word": char_to_word,
                        "word_ids": line_word_ids,
                    })

            if not words:
                self._toast(
                    t("ocr_no_text"), region=region,
                    on_close=self._close_region_outline, retry=self._start_capture,
                )
                return

            self.overlay = OverlayWindow(
                self.root, words, lines_index,
                ctx["vx"], ctx["vy"], ctx["vw"], ctx["vh"],
                bg_image=self._ocr_ctx.get("img"),
                region=region,
                on_close=self._overlay_closed,
            )
            if self._region_outline is not None:
                self._region_outline.lift()
        finally:
            self._busy = False
            self._ocr_thread = None
            self._ocr_result = None
            self._ocr_ctx = None
            self._ocr_active_engine = None

    def _overlay_closed(self):
        self._close_region_outline()
        self.overlay = None

    def _toast(self, text, ms=1500, region=None, on_close=None, retry=None):
        self._close_region_toast()
        bounds = self._capture_bounds or (0, 0, self.root.winfo_screenwidth(),
                                          self.root.winfo_screenheight())
        top = tk.Toplevel(self.root, bg=UI_PANEL)
        self._region_toast = top
        top.overrideredirect(True)
        top.attributes("-topmost", True)

        def dismiss(again=False):
            if self._region_toast is not top:
                return
            self._close_region_toast()
            if on_close:
                on_close()
            if again:
                self.root.after(50, lambda: retry() if not self._busy and self.overlay is None
                                and self._region_toast is None else None)

        _label(top, text, color=UI_ERROR if retry else UI_TEXT,
               wraplength=max(140, min(400, bounds[2] - 60))).pack(padx=14, pady=10)
        if retry:
            row = tk.Frame(top, bg=UI_PANEL)
            row.pack(pady=(0, 8))
            action = "btn_rescan" if retry == self._start_capture else "retry"
            _button(row, t(action), lambda: dismiss(True), primary=True).pack(side="left", padx=4)
            _button(row, t("region_close"), dismiss).pack(side="left", padx=4)
        else:
            top.after(ms, dismiss)
        _position_prompt(top, region or bounds, bounds, centered=True)

    def run(self):
        self._start_tray()
        try:
            self.root.mainloop()
        finally:
            self._busy = False
            try:
                self.clip_watcher.stop()
            except Exception:
                pass
            try:
                self.uia_watcher.stop()
            except Exception:
                pass
            try:
                if self._tray_icon is not None:
                    self._tray_icon.stop()
            except Exception:
                pass
            try:
                keyboard.unhook_all()
            except Exception:
                pass


# ============================================================
#                    OverlayWindow（短文本、查找、连续选词）
# ============================================================
class OverlayWindow:
    def __init__(
        self, root, words, lines_index, vx, vy, vw, vh,
        bg_image=None, region=None, on_close=None,
    ):
        self.root = root
        self.words = words
        self.lines_index = lines_index
        self.vx = vx
        self.vy = vy
        self.vw = vw
        self.vh = vh
        self.region = region or (vx, vy, vw, vh)
        self._on_close_callback = on_close
        self._bg_pil = bg_image        # 选词模式下铺的原截图（PIL Image）
        self._bg_photo = None          # ImageTk.PhotoImage 引用，避免被 GC
        self._bg_canvas_item = None    # canvas image item id
        self.matches = []
        self.match_boxes = []
        self.active_index = -1
        self.alive = True

        self.win = tk.Toplevel(root)
        self.win.overrideredirect(True)
        _place_ocr_window(self.win, vx, vy, vw, vh)
        self.win.attributes("-topmost", True)
        try:
            self.win.attributes("-transparentcolor", TRANSPARENT_COLOR)
        except Exception:
            pass
        self.win.configure(bg=TRANSPARENT_COLOR)

        self.canvas = tk.Canvas(
            self.win, width=vw, height=vh,
            bg=TRANSPARENT_COLOR, highlightthickness=0, bd=0,
        )
        self.canvas.pack(fill="both", expand=True)

        self._select_mode_on = False
        self._short = len(lines_index) == 1
        self._search_enabled = not self._short
        self._sel_mode = None
        self._sel_anchor_wid = self._sel_current_wid = None
        self._sel_word_ids = []
        self._sel_hit_boxes = []
        self._sel_toast = None
        self._previous_match = -1
        self._bar_bounds = None
        self._full_text = "\n".join(line["text"] for line in lines_index)

        self.bar = tk.Frame(self.win, bg=UI_PANEL, highlightthickness=1,
                            highlightbackground="#52667d")
        self._actions = tk.Frame(self.bar, bg=UI_PANEL)
        self._search = tk.Frame(self.bar, bg=UI_FIELD)
        self.entry_var = tk.StringVar(self.win)
        self.entry = tk.Entry(
            self._search, textvariable=self.entry_var, width=4, bg=UI_FIELD, fg=UI_TEXT,
            insertbackground=UI_TEXT, font=(UI_FONT, 11), relief="flat", bd=0,
            highlightthickness=1, highlightcolor=UI_FOCUS, highlightbackground=UI_FIELD,
        )
        self.status = _label(self._search, color=UI_MUTED, size=9)
        wide = self.vw >= _px(self.win, 750)
        prev_label = "↑ " + t("btn_previous") if wide else "↑"
        next_label = "↓ " + t("btn_next") if wide else "↓"
        self._previous = _button(self._search, prev_label, lambda: self._jump(-1))
        self._next = _button(self._search, next_label, lambda: self._jump(1))
        self._next.pack(side="right", padx=(1, 0))
        self._previous.pack(side="right")
        self.status.pack(side="right", padx=5)
        _label(self._search, t("btn_find"), color=UI_MUTED, size=9).pack(side="left", padx=5)
        self.entry.pack(side="left", fill="both", expand=True, padx=(0, 3))
        self.copy_btn = _button(self._actions, "", self._do_copy_selection, primary=True)
        self.find_btn = _button(self._actions, t("btn_find"), self._show_find)
        self.select_btn = _button(self._actions, t("btn_select"), self._toggle_select_mode)
        self.close_btn = _button(self._actions, "×", self.close)
        self._pick_hint = _label(self.bar, t("sel_drag"), color=UI_MUTED)
        self._place_search_bar()
        self._update_navigation()

        self.entry_var.trace_add("write", lambda *_: self._on_query_changed())
        for key in ("<Return>", "<F3>", "<Down>"):
            self.entry.bind(key, lambda e: self._jump(1))
        for key in ("<Shift-Return>", "<Shift-F3>", "<Up>"):
            self.entry.bind(key, lambda e: self._jump(-1))
        self.win.bind("<Control-f>", lambda e: self._show_find())
        for key in ("<Control-c>", "<Control-C>"):
            self.win.bind(key, self._on_ctrl_c)
        self.canvas.bind("<Button-3>", lambda e: self.close())
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.win.focus_force()
        (self.entry if self._search_enabled else self.copy_btn).focus_set()

    def _place_search_bar(self):
        for frame in (self._actions, self._search, self._pick_hint):
            frame.grid_forget()
        for child in self._actions.winfo_children():
            child.pack_forget()
        pick = self._select_mode_on
        show_search = self._search_enabled and not pick
        self.select_btn.config(text=t("btn_select_exit" if pick else "btn_select"))
        self.copy_btn.config(
            text=t("sel_btn_copy", n=len(self._hits_to_text(self._sel_word_ids)))
            if pick else t("btn_copy_text" if self._short else "btn_copy_full"),
            state="disabled" if pick and not self._sel_word_ids else "normal",
        )
        self.close_btn.pack(side="right", padx=2)
        self.copy_btn.pack(side="left", padx=2)
        if not pick and not show_search:
            self.find_btn.pack(side="left", padx=2)
        self.select_btn.pack(side="left", padx=2)
        self.bar.grid_columnconfigure(0, weight=1)
        self._actions.grid(row=0, column=1, sticky="e", padx=4, pady=5)
        self.bar.update_idletasks()
        action_width = self._actions.winfo_reqwidth() + 12
        if show_search or pick:
            leading = self._search if show_search else self._pick_hint
            leading.grid(row=0, column=0, sticky="ew", padx=5, pady=5)
            self.bar.update_idletasks()
            required = (max(_px(self.win, 260), leading.winfo_reqwidth() + _px(self.win, 84))
                        if show_search else leading.winfo_reqwidth() + 14)
            if action_width + required > self.vw - 12:
                self._actions.grid(row=1, column=0, sticky="e", padx=4, pady=5)
                width = max(required, action_width)
            else:
                width = action_width + required
        else:
            self._actions.grid(row=0, column=0, sticky="e", padx=4, pady=5)
            width = action_width
        self.bar.update_idletasks()
        self._bar_size = min(max(1, self.vw - 4), width), self.bar.winfo_reqheight()
        self._position_bar()

    def _position_bar(self):
        width, height = self._bar_size
        avoid = None
        if self._select_mode_on and self._sel_word_ids:
            ids = self._sel_word_ids[-1:]
        elif 0 <= self.active_index < len(self.matches):
            ids = self.matches[self.active_index]
        else:
            ids = []
        if ids:
            first, last = self.words[ids[0]], self.words[ids[-1]]
            avoid = (first["x"], first["y"], last["x"] + last["w"] - first["x"], first["h"])
        x, y = _float_position(self.region, (self.vx, self.vy, self.vw, self.vh),
                               width, height, avoid=avoid)
        bounds = (x, y, width, height)
        if bounds != self._bar_bounds:
            self.bar.place(x=x-self.vx, y=y-self.vy, width=width, height=height)
            self._bar_bounds = bounds
        self.bar.lift()

    def _show_find(self):
        if self._select_mode_on:
            self._exit_select_mode()
        else:
            self._search_enabled = True
            self._place_search_bar()
            self.entry.focus_set()
        return "break"

    def _update_navigation(self):
        state = "normal" if len(self.matches) > 1 else "disabled"
        self._previous.configure(state=state)
        self._next.configure(state=state)

    def _on_query_changed(self):
        for group in self.match_boxes:
            for item in group:
                self.canvas.delete(item)
        self.match_boxes.clear()
        self.matches.clear()
        self.active_index = self._previous_match = -1
        self.status.config(fg=UI_MUTED)
        self._update_navigation()

        q = self.entry_var.get().strip()
        if not q:
            self.status.config(text="")
            self._position_bar()
            return

        q_lower = q.lower()
        for line in self.lines_index:
            text_l = line["text"].lower()
            char_map = line["char_to_word"]
            if not text_l:
                continue
            start = 0
            while True:
                pos = text_l.find(q_lower, start)
                if pos < 0:
                    break
                end = pos + len(q_lower)
                word_ids = []
                seen = set()
                for i in range(pos, end):
                    if i >= len(char_map):
                        break
                    wid = char_map[i]
                    if wid >= 0 and wid not in seen:
                        seen.add(wid)
                        word_ids.append(wid)
                if word_ids:
                    self.matches.append(word_ids)
                    self._draw_match_boxes(word_ids, active=len(self.matches) == 1)
                start = pos + max(1, len(q_lower))

        self._update_navigation()
        if self.matches:
            self.active_index = self._previous_match = 0
            self.status.config(text=f"1/{len(self.matches)}")
        else:
            self.status.config(text=t("overlay_no_match"), fg=UI_ERROR)
        self._position_bar()

    def _draw_match_boxes(self, word_ids, active=False):
        if not word_ids:
            self.match_boxes.append([])
            return []
        outline = HIGHLIGHT_ACTIVE if active else HIGHLIGHT_OUTLINE
        width = 2 if active else 1
        xs1, ys1, xs2, ys2 = [], [], [], []
        for wid in word_ids:
            w = self.words[wid]
            xs1.append(w["x"])
            ys1.append(w["y"])
            xs2.append(w["x"] + w["w"])
            ys2.append(w["y"] + w["h"])
        x1 = min(xs1) - self.vx - 3
        y1 = min(ys1) - self.vy - 3
        x2 = max(xs2) - self.vx + 3
        y2 = max(ys2) - self.vy + 3
        item = self.canvas.create_rectangle(
            x1, y1, x2, y2,
            fill="",
            outline=outline,
            width=width, tags=("match",),
        )
        self.match_boxes.append([item])
        return [item]

    def _highlight_active(self):
        for index, active in ((self._previous_match, False), (self.active_index, True)):
            if 0 <= index < len(self.match_boxes):
                for item in self.match_boxes[index]:
                    self.canvas.itemconfigure(
                        item, outline=HIGHLIGHT_ACTIVE if active else HIGHLIGHT_OUTLINE,
                        width=2 if active else 1,
                    )
        self._previous_match = self.active_index
        self.status.config(text=f"{self.active_index+1}/{len(self.matches)}")
        self._position_bar()

    def _jump(self, direction):
        if not self.matches:
            return "break"
        self.active_index = (self.active_index + direction) % len(self.matches)
        self._highlight_active()
        word_ids = self.matches[self.active_index]
        if word_ids:
            w = self.words[word_ids[0]]
            cx = int(w["x"] + w["w"] / 2)
            cy = int(w["y"] + w["h"] / 2)
            try:
                ctypes.windll.user32.SetCursorPos(cx, cy)
            except Exception:
                pass
        return "break"

    # ============================================================
    #             文本选择（选词模式下拖动）
    # ============================================================
    def _word_at(self, x, y):
        """先 canvas 坐标 (x,y) 射中的 word 索引；未命中返回 None。"""
        # 反向遍历：后画的在上
        for wid in range(len(self.words) - 1, -1, -1):
            w = self.words[wid]
            wx = w["x"] - self.vx
            wy = w["y"] - self.vy
            if wx <= x <= wx + w["w"] and wy <= y <= wy + w["h"]:
                return wid
        return None

    def _toggle_select_mode(self):
        if self._select_mode_on:
            self._exit_select_mode()
        else:
            self._enter_select_mode()

    def _on_escape(self):
        # 选词模式下 Esc 只退出选词；否则关闭 overlay
        if self._select_mode_on:
            self._exit_select_mode()
            return "break"
        self.close()
        return "break"

    def _enter_select_mode(self):
        self._select_mode_on = True
        self.canvas.itemconfigure("match", state="hidden")
        self._install_screenshot_backdrop()
        self.canvas.config(cursor="xterm")
        self._place_search_bar()
        self.canvas.focus_set()

    def _exit_select_mode(self):
        self._select_mode_on = False
        self._search_enabled = True
        self._sel_mode = None
        self.canvas.itemconfigure("match", state="normal")
        self._remove_screenshot_backdrop()
        self._clear_selection_visuals()
        self.canvas.config(cursor="")
        self._place_search_bar()
        self.entry.focus_set()

    def _install_screenshot_backdrop(self):
        """把 OCR 时拍的原截图铺到 canvas 最底层，作为“锁屏”背景。"""
        if self._bg_pil is None or self._bg_canvas_item is not None:
            return
        try:
            img = self._bg_pil
            # 截图应与激活时选定的显示器尺寸一致；尺寸不符时自适应。
            if img.size != (self.vw, self.vh):
                img = img.resize((self.vw, self.vh), Image.LANCZOS)
            self._bg_photo = ImageTk.PhotoImage(img, master=self.win)
            iid = self.canvas.create_image(0, 0, anchor="nw", image=self._bg_photo)
            # 一定要沉到最底，避免遮住匹配框 / 选区框
            self.canvas.tag_lower(iid)
            self._bg_canvas_item = iid
        except Exception:
            self._bg_photo = None
            self._bg_canvas_item = None

    def _remove_screenshot_backdrop(self):
        if self._bg_canvas_item is not None:
            try:
                self.canvas.delete(self._bg_canvas_item)
            except Exception:
                pass
            self._bg_canvas_item = None
        self._bg_photo = None

    def _on_motion(self, event):
        # 拖拽中：更新选择终点
        if self._sel_mode == "text-select":
            wid = self._word_at(event.x, event.y)
            if wid is not None:
                if self._sel_anchor_wid is None:
                    self._sel_anchor_wid = wid
                if wid != self._sel_current_wid:
                    self._sel_current_wid = wid
                    self._update_text_selection()
            return

    def _on_press(self, event):
        wid = self._word_at(event.x, event.y)
        if self._select_mode_on:
            # 选词模式：拖拽选择；不关闭 overlay
            self._clear_selection_visuals()
            self.copy_btn.config(state="disabled", text=t("sel_btn_copy", n=0))
            self._sel_mode = "text-select"
            self._sel_anchor_wid = wid  # 可能为 None，motion 会履新
            self._sel_current_wid = wid
            if wid is not None:
                self._update_text_selection()
            return "break"
        # 普通左键：记录待定 click，release 时走原逻辑
        self._sel_mode = "click"
        # 不返回 "break"，保留默认行为

    def _on_release(self, event):
        mode = self._sel_mode
        self._sel_mode = None
        if mode == "text-select":
            # 拖拽结束后按实际复制字数重新测量工具条。
            wid = self._word_at(event.x, event.y)
            if wid is not None:
                if self._sel_anchor_wid is None:
                    self._sel_anchor_wid = wid
                self._sel_current_wid = wid
                self._update_text_selection()
            self._place_search_bar()
            return "break"
        # click 或 None → 走原 click 逻辑
        self._on_canvas_click(event)

    def _selected_word_ids_in_range(self, a, b):
        """从 word a 到 word b 按阅读顺序取中间所有 word id。"""
        if a is None or b is None:
            return []
        lo, hi = (a, b) if a <= b else (b, a)
        return list(range(lo, hi + 1))

    def _update_text_selection(self):
        hits = self._selected_word_ids_in_range(self._sel_anchor_wid, self._sel_current_wid)
        self._sel_word_ids = hits
        self._draw_selection_highlight(hits)
        self.copy_btn.config(text=t("sel_btn_copy", n=len(self._hits_to_text(hits))),
                             state="normal" if hits else "disabled")

    def _hits_to_text(self, hits):
        """按阅读顺序拼回文本。
        利用 line.char_to_word：找到命中 word 对应的字符区间，直接从 line.text 切片。
        既避免 RapidOCR 单字拆分后 query→"q u e r y"，又保留 winocr 英文词间空格。"""
        if not hits:
            return ""
        hit_set = set(hits)
        parts = []
        for line in self.lines_index:
            char_map = line.get("char_to_word") or []
            line_text = line.get("text", "") or ""
            if not char_map:
                continue
            idxs = [i for i, wid in enumerate(char_map) if wid in hit_set]
            if not idxs:
                continue
            c_lo = min(idxs)
            c_hi = max(idxs)
            sub = line_text[c_lo:c_hi + 1]
            if sub:
                parts.append(sub)
        return "\n".join(parts)

    def _draw_selection_highlight(self, hits):
        for iid in self._sel_hit_boxes:
            try:
                self.canvas.delete(iid)
            except Exception:
                pass
        self._sel_hit_boxes.clear()
        # One continuous outline per row keeps the letters legible.
        rows = {}
        for wid in hits:
            word = self.words[wid]
            rows.setdefault(word["line_id"], []).append(word)
        for row in rows.values():
            x1 = min(w["x"] for w in row) - self.vx - 2
            y1 = min(w["y"] for w in row) - self.vy - 2
            x2 = max(w["x"] + w["w"] for w in row) - self.vx + 2
            y2 = max(w["y"] + w["h"] for w in row) - self.vy + 2
            self._sel_hit_boxes.append(self.canvas.create_rectangle(
                x1, y1, x2, y2, outline="#287ada", width=2, fill="",
            ))

    def _clear_selection_visuals(self):
        for iid in self._sel_hit_boxes:
            try:
                self.canvas.delete(iid)
            except Exception:
                pass
        self._sel_hit_boxes.clear()
        self._sel_word_ids = []
        self._sel_anchor_wid = None
        self._sel_current_wid = None
        if self._sel_toast is not None:
            self._sel_toast.destroy()
            self._sel_toast = None

    def _do_copy_selection(self):
        text = (self._hits_to_text(self._sel_word_ids)
                if self._select_mode_on else self._full_text)
        if not text:
            self._show_sel_toast(t("sel_toast_empty"), error=True)
            return
        try:
            _copy_text_to_clipboard(self.win, text)
        except (OSError, MemoryError, UnicodeError, tk.TclError):
            self._show_sel_toast(t("copy_failed"), error=True)
            return
        self._show_sel_toast(t("sel_toast_copied", n=len(text)))

    def _on_ctrl_c(self, event=None):
        if event and event.widget is self.entry and self.entry.selection_present():
            return None
        if not self._select_mode_on or self._sel_word_ids:
            self._do_copy_selection()
        return "break"

    def _show_sel_toast(self, message, error=False):
        if self._sel_toast is not None:
            self._sel_toast.destroy()
        note = tk.Label(self.win, text=message, bg=UI_PANEL, fg=UI_ERROR if error else UI_OK,
                        padx=12, pady=7, font=(UI_FONT, 10), wraplength=self.vw-40)
        self._sel_toast = note
        note.update_idletasks()
        x, y = _float_position(self._bar_bounds, (self.vx, self.vy, self.vw, self.vh),
                               note.winfo_reqwidth(), note.winfo_reqheight(), 4)
        note.place(x=x-self.vx, y=y-self.vy)
        note.lift()

        def dismiss():
            if self._sel_toast is note:
                self._sel_toast = None
                note.destroy()

        note.after(3000 if error else 1500, dismiss)

    def _on_canvas_click(self, event):
        items = self.canvas.find_overlapping(event.x, event.y, event.x, event.y)
        if not items:
            self.close()
            return
        for i, group in enumerate(self.match_boxes):
            for iid in group:
                if iid in items:
                    self.active_index = i
                    self._highlight_active()
                    return
        self.close()

    def close(self):
        if not self.alive:
            return
        self.alive = False
        # 清选择面板
        try:
            self._clear_selection_visuals()
        except Exception:
            pass
        # 选词背景图引用清掉
        try:
            self._remove_screenshot_backdrop()
        except Exception:
            pass
        try:
            self.win.destroy()
        except Exception:
            pass
        callback = self._on_close_callback
        self._on_close_callback = None
        if callback is not None:
            try:
                callback()
            except Exception:
                pass


# ============================================================
#              开机自启（管理员计划任务）
# ============================================================
AUTOSTART_TASK_BASE = "ScreenSearch"
AUTOSTART_TASK_ADMIN_SUFFIX = "_Full"     # 高权限任务（旧行为）
AUTOSTART_TASK_USER_SUFFIX = "_UserOnly"  # 普通用户任务（新增安全档）


def _script_signature():
    """基于脚本路径的 SHA1 前 8 位，避免多份安装互相覆盖。"""
    try:
        import hashlib
        h = hashlib.sha1(os.path.abspath(__file__).encode("utf-8", errors="replace")).hexdigest()
        return "_" + h[:8]
    except Exception:
        return ""


def _task_name(privileged):
    suffix = AUTOSTART_TASK_ADMIN_SUFFIX if privileged else AUTOSTART_TASK_USER_SUFFIX
    return AUTOSTART_TASK_BASE + suffix + _script_signature()


# 向后兼容：旧安装可能写的是不带后缀的 "ScreenSearch"，存在时亦视为已安装
AUTOSTART_TASK_NAME_LEGACY = AUTOSTART_TASK_BASE


def _task_query(task_name):
    try:
        r = subprocess.run(
            ["schtasks", "/Query", "/TN", task_name],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=0x08000000,
        )
        return r.returncode == 0
    except Exception:
        return False


def is_admin():
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def autostart_exists(privileged=True):
    """privileged=True 查高权限档（兼容旧名）；False 查普通档。"""
    if _task_query(_task_name(privileged)):
        return True
    if privileged and _task_query(AUTOSTART_TASK_NAME_LEGACY):
        return True
    return False


def autostart_install(privileged=True):
    """创建登录启动任务。privileged=True: 高权限(需当前进程为管理员)；
    False: 普通用户权限(无 /RL HIGHEST，无需 UAC)。成功返回 True。"""
    py = _find_pythonw()
    script = os.path.abspath(__file__)
    tr = f'"{py}" "{script}"'
    tn = _task_name(privileged)
    args = [
        "schtasks", "/Create",
        "/TN", tn,
        "/TR", tr,
        "/SC", "ONLOGON",
        "/F",
    ]
    if privileged:
        args += ["/RL", "HIGHEST"]
    try:
        r = subprocess.run(
            args, capture_output=True, text=True,
            creationflags=0x08000000,
        )
        return r.returncode == 0
    except Exception:
        return False


def autostart_remove(privileged=True):
    """删除指定档任务。高权限档同时尝试清理旧名字任务。"""
    ok = False
    tn = _task_name(privileged)
    try:
        r = subprocess.run(
            ["schtasks", "/Delete", "/TN", tn, "/F"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            creationflags=0x08000000,
        )
        ok = r.returncode == 0
    except Exception:
        ok = False
    if privileged:
        try:
            subprocess.run(
                ["schtasks", "/Delete", "/TN", AUTOSTART_TASK_NAME_LEGACY, "/F"],
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                creationflags=0x08000000,
            )
        except Exception:
            pass
    return ok


# 任务管理器显示的可执行名
# 全角 U+FF06 (＆) 避开 cmd/shell 的 & 转义，普通 Unicode 文件名安全
# ⚠ 品牌副本必须与 python314.dll 同目录（真解释器目录，如 pythoncore-3.14-64）
#   Python\bin\ 里的是 py-install shim，不能直接改名（改后加载不到 DLL）
BRANDED_EXE_NAME = "OCR＆Keyboard Record.exe"


def _find_pythonw():
    """定位当前环境的 GUI 解释器（避免开机自启后弹控制台窗口）。
    顺序：
    1) 同目录下的品牌化副本 BRANDED_EXE_NAME（任务管理器友好显示）
    2) 相邻 pythoncore-* 真解释器目录里的品牌副本
    3) 同目录 pythonw.exe
    4) sys.executable 本身（实在找不到 pythonw 时就用 python.exe）"""
    exe = sys.executable
    exe_dir = os.path.dirname(exe)
    branded = os.path.join(exe_dir, BRANDED_EXE_NAME)
    if os.path.exists(branded):
        return branded
    # 若当前跑在 shim 目录（例如 Python\bin），真解释器通常在 Python\pythoncore-*
    try:
        parent = os.path.dirname(exe_dir)
        if parent and os.path.isdir(parent):
            for name in os.listdir(parent):
                if name.lower().startswith("pythoncore-"):
                    cand = os.path.join(parent, name, BRANDED_EXE_NAME)
                    if os.path.exists(cand):
                        return cand
    except Exception:
        pass
    cand = os.path.join(exe_dir, "pythonw.exe")
    if os.path.exists(cand):
        return cand
    return exe


def relaunch_as_admin(extra_args=None):
    """以管理员方式重新启动自己，弹 UAC。成功则返回 True（调用方应 sys.exit）。"""
    py = _find_pythonw()
    script = os.path.abspath(__file__)
    args = [script] + list(extra_args or [])
    params = " ".join(f'"{a}"' for a in args)
    try:
        # ShellExecuteW with 'runas' verb triggers UAC
        hinst = ctypes.windll.shell32.ShellExecuteW(
            None, "runas", py, params, os.path.dirname(script), 1
        )
        # ShellExecuteW returns > 32 on success
        return int(hinst) > 32
    except Exception:
        return False


class SingleInstanceGuard:
    """Per-installation Windows mutex preventing duplicate hooks and log writers."""

    ERROR_ALREADY_EXISTS = 183

    def __init__(self):
        import hashlib
        signature = hashlib.sha256(
            os.path.abspath(__file__).casefold().encode("utf-8", errors="replace")
        ).hexdigest()[:16]
        self.name = f"Local\\OCRKeyboardRecord_{signature}"
        self.handle = None

    def acquire(self):
        kernel32 = ctypes.windll.kernel32
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wt.BOOL, wt.LPCWSTR]
        kernel32.CreateMutexW.restype = wt.HANDLE
        kernel32.CloseHandle.argtypes = [wt.HANDLE]
        kernel32.CloseHandle.restype = wt.BOOL
        kernel32.SetLastError(0)
        handle = kernel32.CreateMutexW(None, False, self.name)
        if not handle:
            return False
        if kernel32.GetLastError() == self.ERROR_ALREADY_EXISTS:
            kernel32.CloseHandle(handle)
            return False
        self.handle = handle
        return True

    def release(self):
        if self.handle:
            try:
                ctypes.windll.kernel32.CloseHandle(self.handle)
            finally:
                self.handle = None


def main():
    # 子命令：管理员重启后自动安装开机启动（高权限档）
    if "--set-autostart" in sys.argv:
        if is_admin():
            autostart_install(privileged=True)
        return

    guard = SingleInstanceGuard()
    if not guard.acquire():
        return
    try:
        app = ScreenSearchApp()
        configured_hotkeys = app.settings["hotkeys"]
        print(t(
            "startup_line",
            ocr=configured_hotkeys["ocr"].upper(),
            history=configured_hotkeys["history"].upper(),
            nt=configured_hotkeys["new_text"].upper(),
        ))
        try:
            app.run()
        except KeyboardInterrupt:
            pass
    finally:
        guard.release()


if __name__ == "__main__":
    main()
