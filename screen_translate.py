# -*- coding: utf-8 -*-
"""无声翻译 SilentTranslate（纯 CPU 离线屏幕翻译；文档正文质量优先）

功能：
  1. 截图翻译：全局热键框选屏幕区域 → OCR → 翻译 → 原位显示译文卡片（可拖选复制）；
  2. 剪贴板翻译：复制文本后按热键 → 鼠标旁显示进度 → 自动把译文粘贴回原窗口。

引擎：
  - 默认「智能（文档精翻）」：长正文（非空白 ≥ 120 字符）走 HY-MT1.5-1.8B（llama.cpp Q4_K_M），
    短文本走极速 Opus；正文精翻时先出 Opus 速览，再自动替换为 HY-MT1.5 精翻结果；
  - 可选档：「HY-MT1.5 精翻」（一律精翻）/「极速 Opus」（一律极速）；
  - OCR：Windows OCR（英文毫秒级）+ RapidOCR small（中文/兜底）+ 版面重建 + 轻量纠错；
  - 自动判断中/英文：汉字占字母类字符 ≥20% 视为中文；下拉仍可手动指定目标语言；
  - 全程离线、仅 CPU；HY-MT1.5 启动后后台加载预热，不阻塞界面与极速翻译。

命令行（不打开界面）：
  python screen_translate.py --cli-image shot.png --engine fast
  python screen_translate.py --cli-text "Could you send the report by Friday?" --engine fast
"""
from __future__ import annotations

import argparse
import ctypes
import json
import os
import queue
import sys
import threading
import time
import tkinter as tk
import winreg
from pathlib import Path
from tkinter import messagebox, ttk

from PIL import Image, ImageDraw, ImageFont

from app_paths import app_root, is_frozen, resource_path
from clipboard_toast import (
    ClipToast,
    ensure_foreground,
    foreground_window,
    get_clipboard_text,
    key_down,
    send_ctrl_v,
    set_clipboard_text,
    wait_modifiers_released,
)
from floating_icon import FloatingIcon
from ocr_engine import OcrEngine
from overlay import RegionSelector, enable_dpi_awareness
from hotkey import GlobalHotkey, format_hotkey, parse_hotkey
from result_overlay import InplaceResultWindow
from theme_util import FONT_TEXT, FONT_UI, apply_ttk_style, palette
from tray import TrayController
from translator import (
    DEFAULT_ENGINE,
    ENGINE_LABELS,
    ENGINES,
    LABEL_TO_ENGINE,
    LANG_NAME,
    TranslationCancelled,
    TranslatorManager,
)

APP_NAME = "无声翻译"
VERSION = "1.0.0"
WINDOW_TITLE = f"{APP_NAME} v{VERSION}"   # 窗口/托盘标题：无声翻译 v1.0.0
STATUS_IDLE = "就绪：点击「框选屏幕区域并翻译」开始"
# 全局快捷键默认值 + 可编辑配置（程序目录 hotkeys.json，改后重启生效）
HOTKEY_CONFIG_NAME = "hotkeys.json"
DEFAULT_HOTKEYS = {
    "screenshot_translate": "Ctrl+Alt+D",
    "clipboard_translate": "Ctrl+Alt+F",
}
VK_ESCAPE = 0x1B
# 底部说明（左右两列：技术说明 / 使用说明；不写快捷键）
HINT_TECH = (
    "• 全程离线、纯 CPU，不上传截图或文本\n"
    "• 英文：Windows 原生 OCR（毫秒级）；中文：RapidOCR small\n"
    "• 翻译：Opus-MT 极速 + HY-MT1.5 精翻，英↔中自动判断\n"
    "• 智能档：长正文精翻约 4–7 秒（先出速览），短文本约 0.1–0.3 秒"
)
HINT_USAGE = (
    "• 常驻托盘；桌面顶部悬浮图标可拖动，左键框选翻译、右键关闭\n"
    "• 框选屏幕区域即可翻译；复制后可翻译剪贴板\n"
    "• 剪贴板翻译时，鼠标旁显示实时进度，完成后自动粘贴译文\n"
    "• 译文可拖选复制；快捷键可在 hotkeys.json 修改（重启生效）"
)
# 开机自启：写当前用户注册表 Run 项（无需管理员权限）
APP_ID = "SilentTranslate"
LEGACY_APP_IDS = ("ScreenTranslate", "ScreenTranslateV01")   # 旧版本用过的值名：读取兼容、写入/删除时顺手清理
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"


def _autostart_command() -> str:
    """开机自启命令：打包版直接启动 exe，源码版用 pythonw 启动脚本；都带 --autostart。"""
    if is_frozen():
        return f'"{sys.executable}" --autostart'
    pyw = Path(sys.executable).with_name("pythonw.exe")
    launcher = pyw if pyw.exists() else Path(sys.executable)
    return f'"{launcher}" "{Path(__file__).resolve()}" --autostart'


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            for name in (APP_ID,) + LEGACY_APP_IDS:
                try:
                    value, _kind = winreg.QueryValueEx(key, name)
                except FileNotFoundError:
                    continue
                if str(value).strip():
                    return True
            return False
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    """开启/关闭开机自启；失败抛异常由调用方提示。"""
    with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
        if enabled:
            winreg.SetValueEx(key, APP_ID, 0, winreg.REG_SZ, _autostart_command())
        for name in ((APP_ID,) + LEGACY_APP_IDS if not enabled else LEGACY_APP_IDS):
            try:
                winreg.DeleteValue(key, name)
            except FileNotFoundError:
                pass


# ---------- 单实例（命名互斥体 + 唤醒事件；不写系统配置） ----------
SINGLE_MUTEX_NAME = "Local\\SilentTranslate_SingleInstance"
SHOW_EVENT_NAME = "Local\\SilentTranslate_ShowRequest"
_ERROR_ALREADY_EXISTS = 183
_EVENT_MODIFY_STATE = 0x0002


class SingleInstanceGuard:
    """保证只运行一个实例：再次启动时通知已有实例恢复主窗口，然后自己退出。"""

    def __init__(self) -> None:
        self._k32 = None
        self._mutex = None
        self._event = None
        self._stop = False

    @staticmethod
    def _activate_existing_window() -> None:
        """兜底：事件通知失败时（例如不同权限级别），直接找到已有窗口并恢复/置前。"""
        try:
            user32 = ctypes.WinDLL("user32", use_last_error=True)
            hwnd = user32.FindWindowW(None, WINDOW_TITLE)
            if hwnd:
                user32.ShowWindow(hwnd, 9)       # SW_RESTORE
                user32.SetForegroundWindow(hwnd)  # 置前
        except Exception:
            pass

    def acquire(self, signal_existing: bool = True) -> bool:
        """拿到单例锁返回 True；已有实例返回 False（并按需唤醒其主窗口）。"""
        try:
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.CreateMutexW.restype = ctypes.c_void_p
            k32.CreateMutexW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_wchar_p]
            k32.CreateEventW.restype = ctypes.c_void_p
            k32.CreateEventW.argtypes = [ctypes.c_void_p, ctypes.c_bool, ctypes.c_bool, ctypes.c_wchar_p]
            k32.OpenEventW.restype = ctypes.c_void_p
            k32.OpenEventW.argtypes = [ctypes.c_uint32, ctypes.c_bool, ctypes.c_wchar_p]
            k32.SetEvent.argtypes = [ctypes.c_void_p]
            k32.WaitForSingleObject.restype = ctypes.c_uint32
            k32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
            k32.CloseHandle.argtypes = [ctypes.c_void_p]
            mutex = k32.CreateMutexW(None, False, SINGLE_MUTEX_NAME)
            err = ctypes.get_last_error()
            if not mutex:
                # ERROR_ACCESS_DENIED(5)：互斥体已存在但权限不同（如一个管理员启动、一个普通启动）→ 同样按已有实例处理
                if err == 5:
                    if signal_existing:
                        self._activate_existing_window()
                    return False
                return True   # 极端情况下拿不到锁也不阻塞启动
            if err == _ERROR_ALREADY_EXISTS:
                k32.CloseHandle(ctypes.c_void_p(mutex))
                if signal_existing:
                    ev = k32.OpenEventW(_EVENT_MODIFY_STATE, False, SHOW_EVENT_NAME)
                    if ev:
                        k32.SetEvent(ctypes.c_void_p(ev))
                        k32.CloseHandle(ctypes.c_void_p(ev))
                    else:
                        self._activate_existing_window()
                return False
            self._k32 = k32
            self._mutex = mutex
            self._event = k32.CreateEventW(None, False, False, SHOW_EVENT_NAME)
            return True
        except Exception:
            return True

    def start_listener(self, on_show) -> None:
        """监听「再次启动」事件，收到后调用 on_show（如恢复主窗口）。"""
        if self._k32 is None or not self._event:
            return
        k32, ev = self._k32, self._event

        def loop() -> None:
            while not self._stop:
                try:
                    r = k32.WaitForSingleObject(ctypes.c_void_p(ev), 500)
                except Exception:
                    break
                if self._stop:
                    break
                if r == 0:
                    try:
                        on_show()
                    except Exception:
                        pass

        threading.Thread(target=loop, daemon=True, name="single-instance-listener").start()

    def release(self) -> None:
        self._stop = True
        k32 = self._k32
        if k32 is None:
            return
        for h in (self._event, self._mutex):
            if h:
                try:
                    k32.CloseHandle(ctypes.c_void_p(h))
                except Exception:
                    pass
        self._event = None
        self._mutex = None
        self._k32 = None


def _neutralize_std_streams() -> None:
    """windowed 打包（pythonw）下 stdout/stderr 为 None，重定向到空设备避免第三方库写日志报错。"""
    for name in ("stdout", "stderr"):
        if getattr(sys, name) is None:
            try:
                setattr(sys, name, open(os.devnull, "w", encoding="utf-8", errors="replace"))
            except OSError:
                pass


# ---------- 轻量配置（仅写程序目录，exe/脚本同位置：config.json；不在系统目录/注册表写配置） ----------
def _state_file() -> Path:
    return app_root() / "config.json"


def _load_state() -> dict:
    try:
        data = json.loads(_state_file().read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _save_state(state: dict) -> None:
    try:
        path = _state_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")
    except Exception:
        pass


def _hotkeys_file() -> Path:
    return app_root() / HOTKEY_CONFIG_NAME


def _write_default_hotkeys() -> None:
    path = _hotkeys_file()
    if path.exists():
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(DEFAULT_HOTKEYS, ensure_ascii=False, indent=2) + "\n",
                        encoding="utf-8")
    except Exception:
        pass


def load_hotkey_config() -> tuple[dict, list[str]]:
    """读取程序目录 hotkeys.json（没有则自动生成默认配置），返回 (配置, 提示列表)。"""
    cfg = dict(DEFAULT_HOTKEYS)
    notes: list[str] = []
    path = _hotkeys_file()
    if not path.exists():
        _write_default_hotkeys()
        return cfg, notes
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict):
            raise ValueError("根节点必须是 JSON 对象")
    except Exception as exc:
        notes.append(f"{HOTKEY_CONFIG_NAME} 解析失败，已用默认快捷键：{type(exc).__name__}: {exc}")
        return cfg, notes
    for key, default in DEFAULT_HOTKEYS.items():
        val = data.get(key)
        if isinstance(val, str) and val.strip():
            cfg[key] = val.strip()
        elif val is not None:
            notes.append(f"{HOTKEY_CONFIG_NAME} 的 {key} 应为字符串，已用默认 {default}")
    return cfg, notes


class SilentTranslateApp:
    _INITIAL_W = 880
    _INITIAL_H = 660

    def __init__(self, root: tk.Tk, preload: bool = True, enable_tray: bool = True):
        self.root = root
        self.ocr: OcrEngine | None = None
        self.translator: TranslatorManager | None = None
        self.model_lock = threading.Lock()
        self.events: queue.Queue = queue.Queue()
        self.busy = False
        self._status_text = STATUS_IDLE
        self._activity = None          # None / "warmup" / "job"
        self._activity_since = None
        self.result_win: InplaceResultWindow | None = None   # 选区上的在位结果浮层
        self._last_result_text = ""
        self._hidden_to_tray = False   # 主窗口当前是否缩在托盘（关闭/最小化按钮 / --autostart）
        self._quitting = False
        # 任务取消/抢占（新请求优先：新的截屏或剪贴板请求会中断后台精翻）
        self._job_seq = 0
        self._job_id: int | None = None
        self._job_cancel: threading.Event | None = None
        self._job_kind: str | None = None        # "screen" / "clip"
        self._suppress_overlay_restore = False
        # 剪贴板翻译提示框与 Esc 监视
        self._clip_toast: ClipToast | None = None
        self._clip_watch_id = None
        self._clip_esc_down = False
        self._clip_target_hwnd = 0
        self.tray: TrayController | None = None
        self._tray_error = ""
        self._enable_tray = enable_tray
        # 界面固定深色（不走系统浅色主题）
        self._dark = True
        self._state = _load_state()
        self._balloon_shown = bool(self._state.get("tray_tip_shown"))
        # 桌面顶部悬浮图标：默认显示；用户右键关闭后记到 config.json，之后不再自动出现，
        # 只有主界面勾选 / 托盘右键菜单重新勾选才会再显示
        self._float_enabled = bool(self._state.get("floating_icon", True))
        self._float_pos = self._parse_pos(self._state.get("floating_icon_pos"))
        # 位置坐标版本：旧版 48px 色键图标 → 新版 60px 逐像素透明画布（B 方案）
        # 窗口左上角换算 (-6, -5)，让球体在屏幕上的位置保持不动；只迁移一次
        if self._float_pos is not None and self._state.get("floating_icon_pos_v") != 2:
            nx = max(0, self._float_pos[0] - 6)
            ny = max(0, self._float_pos[1] - 5)
            self._float_pos = (nx, ny)
            self._state["floating_icon_pos"] = [nx, ny]
            self._state["floating_icon_pos_v"] = 2
            _save_state(self._state)
        self.floating: FloatingIcon | None = None

        # 快捷键配置（hotkeys.json 可自行修改；不合法时回退默认值并在状态栏提示）
        self._hotkey_cfg, self._hotkey_notes = load_hotkey_config()
        self._hotkey_parsed: dict[str, tuple[int, int]] = {}
        self._hotkey_display: dict[str, str] = {}
        self._resolve_hotkeys()

        self._apply_window_icon()
        self._build_ui()
        self.selector = RegionSelector(
            root,
            on_selected=self._on_region_selected,
            on_cancelled=self._on_selection_cancelled,
            keep_root_hidden=True,     # 选完后先不显示主窗口，由在位结果浮层关闭时再恢复
        )

        # 注册系统全局快捷键：截屏翻译 / 剪贴板翻译（来自 hotkeys.json，默认 Ctrl+Alt+D / Ctrl+Alt+F）
        screen_vk, screen_mods = self._hotkey_parsed["screenshot_translate"]
        clip_vk, clip_mods = self._hotkey_parsed["clipboard_translate"]
        self.hotkey = GlobalHotkey(self._on_hotkey)
        self.hotkey.start(screen_vk, screen_mods)
        self.hotkey_clip = GlobalHotkey(self._on_clip_hotkey)
        self.hotkey_clip.start(clip_vk, clip_mods)
        hot_ok = self.hotkey.wait_ready(1.5)
        clip_ok = self.hotkey_clip.wait_ready(1.5)
        problems = list(self._hotkey_notes)
        if not hot_ok:
            problems.append(f"{self._hotkey_display['screenshot_translate']} 注册失败（错误码 "
                            f"{self.hotkey.error_code}，可能被其他程序占用）")
        if not clip_ok:
            problems.append(f"{self._hotkey_display['clipboard_translate']} 注册失败（错误码 "
                            f"{self.hotkey_clip.error_code}，可能被其他程序占用）")
        if problems:
            self._status_text = "；".join(problems)
            self.status_var.set(self._status_text)

        root.protocol("WM_DELETE_WINDOW", self._on_close)
        root.bind("<Unmap>", self._on_root_unmap, add="+")   # 点最小化也缩到托盘
        if enable_tray:
            self._ensure_tray()   # 启动即常驻托盘图标（关闭/最小化后仍可恢复）
        root.after(80, self._drain_events)
        root.after(200, self._tick_elapsed)
        if preload:
            self._start_warmup()
        # 主循环启动后再显示悬浮图标（此时主窗口已一次性显示完成）
        self.root.after(0, self._apply_floating_visibility)

    def _resolve_hotkeys(self) -> None:
        """解析 hotkeys.json 里的快捷键；非法项回退默认值并记录提示。"""
        for key, default in DEFAULT_HOTKEYS.items():
            spec = self._hotkey_cfg.get(key, default)
            try:
                vk, mods = parse_hotkey(spec)
            except Exception as exc:
                self._hotkey_notes.append(
                    f"{HOTKEY_CONFIG_NAME} 的 {key} 无效（{spec!r}：{exc}），已回退默认 {default}")
                vk, mods = parse_hotkey(default)
            self._hotkey_parsed[key] = (vk, mods)
            self._hotkey_display[key] = format_hotkey(vk, mods)
        if self._hotkey_parsed["screenshot_translate"] == self._hotkey_parsed["clipboard_translate"]:
            self._hotkey_notes.append(f"{HOTKEY_CONFIG_NAME} 中两项快捷键相同，后注册的会失败")

    # ---------- 托盘 / 开机自启 ----------
    def _apply_window_icon(self) -> None:
        ico = resource_path("assets/app.ico")
        if ico.exists():
            try:
                self.root.iconbitmap(str(ico))
            except tk.TclError:
                pass

    def _load_tray_image(self):
        png = resource_path("assets/app_256.png")
        ico = resource_path("assets/app.ico")
        for path in (png, ico):
            if path.exists():
                try:
                    return Image.open(path).convert("RGBA")
                except Exception:
                    continue
        return None

    def _ensure_tray(self) -> bool:
        """创建并显示托盘图标；成功返回 True。"""
        if self.tray is not None and self.tray.available:
            return True
        if not self._enable_tray:
            self._tray_error = "托盘已禁用"
            return False
        image = self._load_tray_image()
        if image is None:
            self._tray_error = "缺少托盘图标资源"
            return False
        tray = TrayController(
            WINDOW_TITLE, image, self._on_tray_action,
            select_text=f"框选翻译  ({self._hotkey_display['screenshot_translate']})",
            clip_text=f"翻译剪贴板  ({self._hotkey_display['clipboard_translate']})",
            float_text="显示桌面悬浮图标",
            float_checked=lambda: self._float_enabled,
        )
        if tray.start():
            self.tray = tray
            self._tray_error = ""
            return True
        self.tray = tray
        self._tray_error = tray.error or "未知错误"
        return False

    def _on_tray_action(self, kind: str) -> None:
        """托盘线程回调：只入队，交给 UI 线程执行。"""
        self.events.put(("tray", kind))

    def _on_tray_action_ui(self, kind: str) -> None:
        if kind == "show":
            self.show_from_tray()
        elif kind == "select":
            self._on_hotkey_pressed()
        elif kind == "clip":
            self.show_from_tray()
            self.translate_clipboard()
        elif kind == "exit":
            self.quit_app()
        elif kind == "toggle_float":
            self._set_floating_enabled(not self._float_enabled)

    # ---------- 桌面顶部悬浮图标 ----------
    @staticmethod
    def _parse_pos(value) -> tuple[int, int] | None:
        if isinstance(value, (list, tuple)) and len(value) == 2:
            try:
                return int(value[0]), int(value[1])
            except (TypeError, ValueError):
                return None
        return None

    def _ensure_floating(self) -> FloatingIcon | None:
        if self.floating is not None and self.floating.alive:
            return self.floating
        try:
            self.floating = FloatingIcon(
                self.root,
                on_left_click=self._on_float_clicked,
                on_close=self._on_float_close_request,
                on_moved=self._on_float_moved,
                pos=self._float_pos,
            )
        except Exception as exc:
            self.floating = None
            self._status_text = f"悬浮图标创建失败：{type(exc).__name__}: {exc}"
            try:
                self.status_var.set(self._status_text)
            except tk.TclError:
                pass
        return self.floating

    def _apply_floating_visibility(self) -> None:
        """按当前状态显示/隐藏悬浮图标：框选期间与结果浮层打开期间隐藏，避免被截进画面或挡住译文。"""
        if self._quitting:
            return
        try:
            want = self._float_enabled and not self.selector.active and self.result_win is None
        except Exception:
            want = self._float_enabled
        if want:
            icon = self._ensure_floating()
            if icon is not None:
                icon.show()
        elif self.floating is not None:
            self.floating.hide()

    def _on_float_clicked(self) -> None:
        """悬浮图标左键单击：等同全局热键（框选屏幕并翻译，前台优先）。"""
        self._on_hotkey_pressed()

    def _on_float_close_request(self) -> None:
        """悬浮图标右键「关闭悬浮图标」：关闭并记住，之后不再自动出现。"""
        self._set_floating_enabled(False)

    def _on_float_moved(self, x: int, y: int) -> None:
        self._float_pos = (int(x), int(y))
        self._state["floating_icon_pos"] = [int(x), int(y)]
        self._state["floating_icon_pos_v"] = 2
        _save_state(self._state)

    def _on_float_toggle(self) -> None:
        self._set_floating_enabled(bool(self.float_var.get()))

    def _set_floating_enabled(self, enabled: bool) -> None:
        enabled = bool(enabled)
        changed = enabled != self._float_enabled
        self._float_enabled = enabled
        self._state["floating_icon"] = enabled
        _save_state(self._state)
        try:
            if bool(self.float_var.get()) != enabled:
                self.float_var.set(enabled)
        except Exception:
            pass
        self._apply_floating_visibility()
        if self.tray is not None:
            try:
                self.tray.refresh_menu()
            except Exception:
                pass
        if changed and not self.busy:
            msg = ("已显示桌面悬浮图标：左键截图翻译，可拖动到任意位置，右键可关闭"
                   if enabled else "已关闭桌面悬浮图标；可在主界面或托盘右键菜单重新勾选")
            self._status_text = msg
            try:
                self.status_var.set(msg)
            except tk.TclError:
                pass

    def _on_close(self) -> None:
        """窗口关闭按钮：不退出，缩到系统托盘继续在后台工作。"""
        self.hide_to_tray()

    def _on_root_unmap(self, event=None) -> None:
        """窗口被最小化（state=iconic）→ 同样缩到托盘；withdraw 等其它隐藏不处理。"""
        if event is not None and event.widget is not self.root:
            return
        if self._quitting or self._hidden_to_tray:
            return
        try:
            if self.root.state() == "iconic":
                self.root.after(10, self._hide_if_minimized)
        except tk.TclError:
            pass

    def _hide_if_minimized(self) -> None:
        if self._quitting or self._hidden_to_tray:
            return
        try:
            if self.root.state() == "iconic":
                self.hide_to_tray()
        except tk.TclError:
            pass

    def hide_to_tray(self, notify: bool = True) -> None:
        if self._quitting:
            return
        if not self._ensure_tray():
            messagebox.showwarning(APP_NAME, f"系统托盘不可用（{self._tray_error}），程序将退出。",
                                   parent=self.root)
            self.quit_app()
            return
        self._hidden_to_tray = True
        try:
            self.root.withdraw()
        except tk.TclError:
            pass
        # 气泡提示只在首次缩到托盘时弹一次（记录在 exe 同目录的 config.json）
        if notify and self.tray is not None and not self._balloon_shown:
            self._balloon_shown = True
            self._state["tray_tip_shown"] = True
            _save_state(self._state)
            self.tray.notify("程序已缩到托盘，仍在后台运行：左键单击托盘图标恢复主窗口，"
                             f"全局快捷键 {self._hotkey_display['screenshot_translate']} 随时截图翻译；"
                             "托盘右键菜单可退出。", APP_NAME)

    def show_from_tray(self, activate: bool = True) -> None:
        self._hidden_to_tray = False
        try:
            # 窗口可能被最小化或缩到托盘：先恢复普通状态，再提到最前
            if self.root.state() == "iconic":
                self.root.state("normal")
            self.root.deiconify()
            if activate:
                self.root.lift()
                try:
                    self.root.attributes("-topmost", True)
                    self.root.after(250, self._drop_topmost)
                except tk.TclError:
                    pass
                self.root.focus_force()
        except tk.TclError:
            pass

    def _drop_topmost(self) -> None:
        try:
            self.root.attributes("-topmost", False)
            self.root.lift()
        except tk.TclError:
            pass

    def quit_app(self) -> None:
        """真正退出：注销热键、关闭浮层与托盘图标、销毁窗口。"""
        if self._quitting:
            return
        self._quitting = True
        for hk_name in ("hotkey", "hotkey_clip"):
            try:
                hk = getattr(self, hk_name, None)
                if hk is not None:
                    hk.stop()
            except Exception:
                pass
        try:
            self._cancel_current_job()
        except Exception:
            pass
        try:
            self._stop_clip_watch()
        except Exception:
            pass
        self._close_clip_toast()
        if self.floating is not None:
            try:
                self.floating.destroy()
            except Exception:
                pass
            self.floating = None
        win = self.result_win
        if win is not None and not win.closed:
            try:
                win.close()
            except Exception:
                pass
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        if self.translator is not None:
            try:
                self.translator.close()
            except Exception:
                pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _on_autostart_toggle(self) -> None:
        want = bool(self.autostart_var.get())
        try:
            set_autostart(want)
        except Exception as exc:
            self.autostart_var.set(not want)
            self.status_var.set(f"开机自启设置失败：{type(exc).__name__}: {exc}")
            return
        if want:
            self.status_var.set("已开启开机自启：开机后自动启动并缩到系统托盘")
        else:
            self.status_var.set("已关闭开机自启")

    # ---------- 界面 ----------
    def _build_ui(self) -> None:
        root = self.root
        root.title(WINDOW_TITLE)
        # 启动阶段窗口保持隐藏：先把布局/尺寸/位置全部算好，再一次性显示（见 center_on_startup / show_main_window）
        root.geometry(f"{self._INITIAL_W}x{self._INITIAL_H}")
        root.minsize(760, 560)

        font_ui = FONT_UI
        font_text = FONT_TEXT
        self._style = ttk.Style(root)
        # 统一用 clam 主题 + 两套调色板：深浅主题可实时切换（vista 主题无法自定义深色配色）
        p = apply_ttk_style(root, self._style, self._dark)
        root.configure(bg=p["bg"])

        top = ttk.Frame(root, padding=(10, 10, 10, 4))
        top.pack(fill="x")
        # 两个功能按钮，下方各写自己的快捷键（来自 hotkeys.json）
        btn_box1 = ttk.Frame(top)
        btn_box1.pack(side="left")
        self.btn_select = ttk.Button(btn_box1, text="框选屏幕区域并翻译", command=self.start_selection)
        self.btn_select.pack(side="top", fill="x")
        self.lbl_hotkey_screen = ttk.Label(
            btn_box1, text=self._hotkey_display["screenshot_translate"],
            font=("Microsoft YaHei UI", 8), foreground=p["muted"], anchor="center",
        )
        self.lbl_hotkey_screen.pack(side="top", pady=(2, 0))
        btn_box2 = ttk.Frame(top)
        btn_box2.pack(side="left", padx=(8, 0))
        self.btn_clip = ttk.Button(btn_box2, text="翻译剪贴板", command=self.translate_clipboard)
        self.btn_clip.pack(side="top", fill="x")
        self.lbl_hotkey_clip = ttk.Label(
            btn_box2, text=self._hotkey_display["clipboard_translate"],
            font=("Microsoft YaHei UI", 8), foreground=p["muted"], anchor="center",
        )
        self.lbl_hotkey_clip.pack(side="top", pady=(2, 0))
        ttk.Label(top, text="方向:").pack(side="left", padx=(12, 4))
        self.direction = tk.StringVar(value="自动")
        self.cmb_dir = ttk.Combobox(
            top, textvariable=self.direction, values=["自动", "译为中文", "译为英文"],
            width=8, state="readonly", font=font_ui,
        )
        self.cmb_dir.pack(side="left")
        ttk.Label(top, text="引擎:").pack(side="left", padx=(10, 4))
        # 默认「智能（文档精翻）」：长正文走 HY-MT1.5，短文本走极速 Opus
        self.engine_var = tk.StringVar(value=ENGINES[DEFAULT_ENGINE]["label"])
        self.cmb_engine = ttk.Combobox(
            top, textvariable=self.engine_var, values=ENGINE_LABELS,
            width=19, state="readonly", font=font_ui,
        )
        self.cmb_engine.pack(side="left")
        self.cmb_engine.bind("<<ComboboxSelected>>", self._on_engine_changed)
        self.btn_copy = ttk.Button(top, text="复制译文", command=self.copy_result)
        self.btn_copy.pack(side="right")
        # 开机自启（写 HKCU Run 注册表；开启后开机直接缩到系统托盘）
        self.autostart_var = tk.BooleanVar(value=is_autostart_enabled())
        self.chk_autostart = ttk.Checkbutton(
            top, text="开机自启", variable=self.autostart_var,
            command=self._on_autostart_toggle,
        )
        self.chk_autostart.pack(side="right", padx=(0, 10))
        # 桌面顶部悬浮图标开关（与托盘右键菜单里的勾选项联动）
        self.float_var = tk.BooleanVar(value=self._float_enabled)
        self.chk_float = ttk.Checkbutton(
            top, text="桌面悬浮图标", variable=self.float_var,
            command=self._on_float_toggle,
        )
        self.chk_float.pack(side="right", padx=(0, 6))

        self.status_var = tk.StringVar(value=self._status_text)
        self.lbl_status = ttk.Label(root, textvariable=self.status_var, padding=(10, 2, 10, 6),
                                    foreground=p["status"])
        self.lbl_status.pack(fill="x")

        body = ttk.Frame(root, padding=(10, 0, 10, 8))
        body.pack(fill="both", expand=True)

        frm_src = ttk.LabelFrame(body, text="识别文字", padding=6)
        frm_src.pack(fill="both", expand=False, pady=(0, 8))
        self.txt_src = tk.Text(frm_src, height=5, wrap="word", font=font_text, relief="flat",
                               bg=p["src_bg"], fg=p["fg"], insertbackground=p["fg"],
                               selectbackground=p["select_bg"], selectforeground=p["select_fg"],
                               padx=6, pady=4)
        self.txt_src.pack(fill="both", expand=True)
        self.txt_src.configure(state="disabled")

        frm_dst = ttk.LabelFrame(body, text="翻译结果", padding=6)
        frm_dst.pack(fill="both", expand=True)
        self.txt_dst = tk.Text(frm_dst, height=9, wrap="word", font=font_text, relief="flat",
                               bg=p["dst_bg"], fg=p["fg"], insertbackground=p["fg"],
                               selectbackground=p["select_bg"], selectforeground=p["select_fg"],
                               padx=6, pady=4)
        self.txt_dst.pack(fill="both", expand=True)
        self.txt_dst.configure(state="disabled")

        # 底部说明：左右两列（技术说明 / 使用说明），对齐排版
        self.hint_frame = ttk.Frame(root, padding=(10, 0, 10, 8))
        self.hint_frame.pack(fill="x")
        self.hint_frame.grid_columnconfigure(0, weight=1, uniform="hintcol")
        self.hint_frame.grid_columnconfigure(1, weight=1, uniform="hintcol")

        col_left = ttk.Frame(self.hint_frame)
        col_left.grid(row=0, column=0, sticky="nw", padx=(0, 14))
        col_right = ttk.Frame(self.hint_frame)
        col_right.grid(row=0, column=1, sticky="nw", padx=(14, 0))

        self.lbl_hint_tech_title = ttk.Label(
            col_left, text="技术说明", foreground=p["fg"], font=("Microsoft YaHei UI", 9, "bold"),
        )
        self.lbl_hint_tech_title.pack(anchor="w")
        self.lbl_hint_tech = ttk.Label(
            col_left, text=HINT_TECH, foreground=p["muted"], justify="left",
            wraplength=self._hint_col_width(self._INITIAL_W - 20), font=("Microsoft YaHei UI", 9),
        )
        self.lbl_hint_tech.pack(anchor="w", fill="x", pady=(2, 0))

        self.lbl_hint_usage_title = ttk.Label(
            col_right, text="使用说明", foreground=p["fg"], font=("Microsoft YaHei UI", 9, "bold"),
        )
        self.lbl_hint_usage_title.pack(anchor="w")
        self.lbl_hint_usage = ttk.Label(
            col_right, text=HINT_USAGE, foreground=p["muted"], justify="left",
            wraplength=self._hint_col_width(self._INITIAL_W - 20), font=("Microsoft YaHei UI", 9),
        )
        self.lbl_hint_usage.pack(anchor="w", fill="x", pady=(2, 0))
        self.hint_frame.bind("<Configure>", self._on_hint_configure)

    @staticmethod
    def _hint_col_width(frame_width: int) -> int:
        """底部两列说明在给定区域宽度（hint_frame 宽度 = 窗口内容宽度 - 左右 padding）下的换行宽度。"""
        width = max(320, int(frame_width) - 28)
        return max(150, width // 2 - 14)

    def _apply_hint_wrap(self, frame_width: int) -> None:
        col_w = self._hint_col_width(frame_width)
        for lbl in (self.lbl_hint_tech, self.lbl_hint_usage):
            cur = int(lbl.cget("wraplength") or 0)
            if abs(col_w - cur) > 4:
                lbl.configure(wraplength=col_w)

    def _on_hint_configure(self, event) -> None:
        """底部两列说明随窗口宽度自动换行，保持两列等宽对齐。"""
        try:
            self._apply_hint_wrap(event.width)
        except tk.TclError:
            pass

    def _apply_dark_titlebar(self) -> None:
        """把 Windows 标题栏也切到深色（Win10 20H1+/Win11 的 DwmSetWindowAttribute）。"""
        try:
            self.root.update_idletasks()
            user32 = ctypes.WinDLL("user32")
            hwnd = user32.GetParent(self.root.winfo_id()) or self.root.winfo_id()
            value = ctypes.c_int(1)
            for attr in (20, 19):
                try:
                    ctypes.windll.dwmapi.DwmSetWindowAttribute(
                        hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
                except Exception:
                    pass
        except Exception:
            pass

    # ---------- 主题（深浅色自跟随） ----------
    def _apply_theme(self, dark: bool) -> None:
        self._dark = bool(dark)
        p = apply_ttk_style(self.root, self._style, self._dark)
        try:
            self.root.configure(bg=p["bg"])
        except tk.TclError:
            pass
        for widget, bg in ((self.txt_src, p["src_bg"]), (self.txt_dst, p["dst_bg"])):
            try:
                widget.configure(bg=bg, fg=p["fg"], insertbackground=p["fg"],
                                 selectbackground=p["select_bg"], selectforeground=p["select_fg"])
            except tk.TclError:
                pass
        try:
            self.lbl_status.configure(foreground=p["status"])
            for lbl in (self.lbl_hint_tech, self.lbl_hint_usage):
                lbl.configure(foreground=p["muted"])
            for lbl in (self.lbl_hint_tech_title, self.lbl_hint_usage_title):
                lbl.configure(foreground=p["fg"])
            for lbl in (self.lbl_hotkey_screen, self.lbl_hotkey_clip):
                lbl.configure(foreground=p["muted"])
        except tk.TclError:
            pass
        win = self.result_win
        if win is not None and not win.closed:
            try:
                win.apply_theme(self._dark)
            except Exception:
                pass

    def _watch_theme(self) -> None:
        # 界面固定深色，不跟随系统浅色主题
        return

    # ---------- 启动窗口位置（隐藏时一次算好尺寸/位置/标题栏，再一次性显示） ----------
    def _center_window(self) -> None:
        try:
            self.root.update_idletasks()
            w = max(int(self.root.winfo_reqwidth()), self._INITIAL_W)
            h = max(int(self.root.winfo_reqheight()), self._INITIAL_H)
            sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
            # 按最终窗口宽度调整底部说明换行宽度（hint_frame 宽 = 内容宽 - 20），并复算高度，避免显示后文字重排跳动
            self._apply_hint_wrap(w - 20)
            self.root.update_idletasks()
            w = max(w, int(self.root.winfo_reqwidth()))
            h = max(h, int(self.root.winfo_reqheight()))
            w = min(w, max(760, sw - 40))
            h = min(h, max(560, sh - 80))
            x = max(0, (sw - w) // 2)
            y = max(0, (sh - h) // 2)
            self.root.geometry(f"{w}x{h}+{x}+{y}")
            self.root.update_idletasks()
        except tk.TclError:
            pass

    def center_on_startup(self) -> None:
        """启动前（窗口仍隐藏）确定最终尺寸与居中位置，显示时直接出现完整窗口。"""
        self._center_window()

    def show_main_window(self) -> None:
        """首次显示主窗口：先切好深色标题栏再显示，避免「小窗→展开」与标题栏闪白。"""
        try:
            self._apply_dark_titlebar()   # 隐藏状态下先设好 DWM 属性，显示即深色
            self.root.deiconify()
            self.root.lift()
            self._apply_dark_titlebar()
        except tk.TclError:
            pass

    def _set_text(self, widget: tk.Text, text: str) -> None:
        widget.configure(state="normal")
        widget.delete("1.0", "end")
        widget.insert("1.0", text)
        widget.configure(state="disabled")

    def _set_busy(self, busy: bool) -> None:
        self.busy = busy
        state = "disabled" if busy else "normal"
        self.btn_select.configure(state=state)
        self.btn_clip.configure(state=state)
        self.cmb_dir.configure(state="disabled" if busy else "readonly")
        self.cmb_engine.configure(state="disabled" if busy else "readonly")

    def _current_engine(self) -> str:
        return LABEL_TO_ENGINE.get(self.engine_var.get(), DEFAULT_ENGINE)

    def _on_engine_changed(self, _event=None) -> None:
        if self.busy:
            return
        cur = self._current_engine()
        if cur == "smart":
            tip = "文档/邮件 1–2 段正文走 HY-MT1.5 精翻（约 4–7 秒），短文本走极速 Opus"
        elif cur == "hy":
            tip = "一律 HY-MT1.5 精翻，约 4–7 秒/段，质量最高"
        else:
            tip = "极速 Opus 常驻内存，0.1–0.3 秒出结果"
        self._status_text = f"已切换翻译引擎：{self.engine_var.get()}（{tip}）"
        self.status_var.set(self._status_text)

    # ---------- 预热与模型加载 ----------
    def _start_warmup(self) -> None:
        self._begin_activity("warmup", "正在预热本地模型（首次启动稍慢，之后秒开）…")
        threading.Thread(target=self._warmup_worker, daemon=True).start()

    def _warmup_worker(self) -> None:
        q = self.events
        try:
            with self.model_lock:
                q.put(("phase", "正在加载 OCR 模型（Windows OCR + RapidOCR small）…"))
                if self.ocr is None:
                    self.ocr = OcrEngine()
                    self.ocr.load()
                if self.translator is None:
                    self.translator = TranslatorManager()
                q.put(("phase", "正在加载翻译模型：极速 Opus（英↔中，约 160MB）…"))
                self.translator.load_fast()

                # 预热：英文走 WinOCR、中文走 RapidOCR，确保第一张截图不吃首次调用延迟
                q.put(("phase", "正在预热 OCR 与翻译（首次 CPU 编译）…"))
                for sample in (self._make_warmup_image("Warmup 123", arial=True),
                               self._make_warmup_image("预热测试 123", arial=False)):
                    if sample is not None:
                        try:
                            self.ocr.recognize(sample)
                        except Exception:
                            pass
                try:
                    self.translator.translate("OK", engine="fast")
                    self.translator.translate("好的", engine="fast")
                except Exception:
                    pass

            ocr_mode = "WinOCR+RapidOCR" if self.ocr.win.available else "RapidOCR"
            msg = (f"模型已就绪（OCR {self.ocr.load_time:.1f}s [{ocr_mode}]，"
                   f"极速 Opus {self.translator.fast_load_time:.1f}s；"
                   "HY-MT1.5 文档精翻在后台加载）")
            q.put(("ready", msg))
            # 后台继续加载 HY-MT1.5（不占 model_lock、不阻塞界面与极速翻译）
            q.put(("status", "后台加载文档精翻模型：HY-MT1.5-1.8B（首次约 5–15 秒，期间短文本仍可用极速 Opus）…"))
            try:
                self.translator.start_hy()
                q.put(("status", f"模型已就绪：HY-MT1.5-1.8B 文档精翻可用（加载 {self.translator.hy_load_time:.1f}s），"
                                 "正文走精翻、短文本走 Opus"))
            except Exception as exc:
                q.put(("status", f"HY-MT1.5 加载失败，长文本将回落 Opus：{type(exc).__name__}: {exc}"))
        except Exception as exc:
            q.put(("warn", f"模型预热失败：{type(exc).__name__}: {exc}"))

    @staticmethod
    def _make_warmup_image(text: str, arial: bool = True):
        try:
            image = Image.new("RGB", (440, 90), "white")
            draw = ImageDraw.Draw(image)
            font = None
            candidates = ((r"C:\Windows\Fonts\arial.ttf",) if arial
                          else (r"C:\Windows\Fonts\msyh.ttc", r"C:\Windows\Fonts\simsun.ttc"))
            for fp in candidates:
                try:
                    font = ImageFont.truetype(fp, 34)
                    break
                except Exception:
                    continue
            draw.text((14, 24), text, fill="black", font=font)
            return image
        except Exception:
            return None

    # ---------- 状态与事件循环 ----------
    def _begin_activity(self, kind: str, text: str) -> None:
        self._activity = kind
        self._activity_since = time.perf_counter()
        self._status_text = text
        self.status_var.set(text)

    def _end_activity(self) -> None:
        self._activity = None
        self._activity_since = None

    def _tick_elapsed(self) -> None:
        if self._activity_since is not None:
            elapsed = time.perf_counter() - self._activity_since
            self.status_var.set(f"{self._status_text}  已用 {elapsed:.1f}s")
        self.root.after(200, self._tick_elapsed)

    def _drain_events(self) -> None:
        try:
            while True:
                kind, payload = self.events.get_nowait()
                self._handle_event(kind, payload)
        except queue.Empty:
            pass
        self.root.after(80, self._drain_events)

    def _handle_event(self, kind: str, payload) -> None:
        # 任务事件（job:*）带着 job_id：旧任务被抢占后残留的事件一律丢弃
        if kind.startswith("job:"):
            job_id, payload = payload
            if job_id != self._job_id:
                return
            kind = kind[4:]
        if kind == "phase":
            self._status_text = payload
            if self.result_win is not None and not self.result_win.closed:
                self.result_win.set_phase(payload)
        elif kind == "ocr":
            self._set_text(self.txt_src, payload)
        elif kind == "trans":
            self._set_text(self.txt_dst, payload)
            self._last_result_text = payload or ""
        elif kind == "status":
            self._status_text = payload
            self.status_var.set(payload)
        elif kind == "preview":
            # Opus 速览：结果浮层先显示极速译文（仍在等 HY-MT1.5 精翻）
            text, header = payload
            win = self.result_win
            if win is not None and not win.closed:
                win.show_result(text, header)
        elif kind == "ready":
            if self._activity == "warmup":
                self._end_activity()
                self._status_text = payload
                self.status_var.set(payload)
            elif self._activity is None:
                self._status_text = payload
                self.status_var.set(payload)
        elif kind == "warn":
            if self._activity == "warmup":
                self._end_activity()
                self._status_text = payload + "（点击时会再试一次）"
                self.status_var.set(self._status_text)
        elif kind == "done":
            self._clear_job_state()
            self._end_activity()
            self._set_busy(False)
            self._status_text = payload
            self.status_var.set(payload)
            win = self.result_win
            if win is not None and not win.closed:
                if self._last_result_text.strip():
                    win.show_result(self._last_result_text, payload)
                else:
                    win.show_message("没有识别到文字", payload)
        elif kind == "error":
            self._clear_job_state()
            self._end_activity()
            self._set_busy(False)
            self._status_text = "出错：" + payload
            self.status_var.set(self._status_text)
            win = self.result_win
            if win is not None and not win.closed:
                win.show_message("翻译失败", payload)
            else:
                messagebox.showerror(APP_NAME, payload, parent=self.root)
        # ---------- 剪贴板翻译（提示框跟随鼠标 → 完成后消失并自动粘贴） ----------
        elif kind == "clip_stage":
            if self._clip_toast is not None:
                self._clip_toast.set_sub(payload)
        elif kind == "clip_preview":
            if self._clip_toast is not None:
                preview = " ".join(str(payload).split())
                if len(preview) > 26:
                    preview = preview[:26] + "…"
                self._clip_toast.set_sub(f"速览：{preview}")
        elif kind == "clip_done":
            text, status = payload
            self._finish_clip_job(text, status)
        elif kind == "clip_error":
            self._fail_clip_job(payload)
        elif kind == "hotkey":
            self._on_hotkey_pressed()
        elif kind == "hotkey_clip":
            self._on_clip_hotkey_pressed()
        elif kind == "tray":
            self._on_tray_action_ui(payload)

    def _on_hotkey(self) -> None:
        """全局热键回调（在热键线程里执行，只入队，交给 UI 线程处理）。"""
        self.events.put(("hotkey", None))

    def _on_clip_hotkey(self) -> None:
        """Ctrl+Alt+F 剪贴板翻译热键回调（热键线程，只入队）。"""
        self.events.put(("hotkey_clip", None))

    def _on_hotkey_pressed(self) -> None:
        """UI 线程：全局热键触发，等同于点「框选屏幕区域并翻译」。
        前台优先：若后台正在精翻/剪贴板翻译，立即中断并把 CPU 让给新的框选。
        """
        if self.selector.active:
            return
        had_job = self._job_id is not None
        if had_job or self.result_win is not None or self._clip_toast is not None or self.busy:
            self._cancel_current_job()
            self._stop_clip_watch()
            self._close_clip_toast()
            self._dismiss_result_overlay()
            self._set_busy(False)
            if self._activity == "job":
                self._end_activity()
            if had_job:
                self._status_text = "已中断后台翻译，请重新框选…"
                self.status_var.set(self._status_text)
        if self.busy:
            return
        self.start_selection()

    def copy_result(self) -> None:
        text = self.txt_dst.get("1.0", "end").strip()
        if text:
            self.root.clipboard_clear()
            self.root.clipboard_append(text)
            self.status_var.set("已复制译文到剪贴板")

    # ---------- 框选 ----------
    def start_selection(self) -> None:
        """开始框选：后台精翻若是唯一在忙的任务，自动中断它，保证前台响应优先。"""
        if self.selector.active:
            return
        if self._job_id is not None and self._job_kind == "screen":
            self._cancel_current_job()
            self._dismiss_result_overlay()
            self._set_busy(False)
            if self._activity == "job":
                self._end_activity()
        if self.busy:
            return
        # 截屏前先藏起悬浮图标（否则会被截进冻结画面里），选完/取消后再按状态恢复
        if self.floating is not None:
            self.floating.hide()
            try:
                self.root.update_idletasks()
            except tk.TclError:
                pass
        try:
            self.selector.start()
        except Exception as exc:
            self._apply_floating_visibility()
            messagebox.showerror(APP_NAME, f"截屏失败：{exc}", parent=self.root)

    def _on_region_selected(self, image: Image.Image, rect: tuple) -> None:
        """框选完成：在原选区位置盖出「翻译中... xx 秒」浮层，翻译完成后原地显示可选择译文。"""
        self._last_result_text = ""
        # 主窗口交给浮层接管显示：选完后不立即弹回
        try:
            self.result_win = InplaceResultWindow(self.root, rect, on_closed=self._on_result_closed,
                                                  dark=self._dark)
            self.result_win.begin_loading("正在识别文字…")
        except Exception:
            self.result_win = None
            if not self._hidden_to_tray:
                self.root.deiconify()
            messagebox.showwarning(APP_NAME, "在位结果浮层创建失败，结果将显示在主窗口。", parent=self.root)
        self.start_ocr_translate(image=image)
        self._apply_floating_visibility()

    def _on_result_closed(self) -> None:
        """在位结果浮层关闭：正常情况下恢复主窗口；若主窗口在托盘里/被新请求抢占则保持隐藏。"""
        self.result_win = None
        if not (self._suppress_overlay_restore or self._quitting or self._hidden_to_tray):
            try:
                self.root.deiconify()
            except tk.TclError:
                pass
        self._apply_floating_visibility()

    def _on_selection_cancelled(self) -> None:
        if not self.busy:
            self._status_text = "已取消框选"
            self.status_var.set(self._status_text)
        self._apply_floating_visibility()

    # ---------- 任务取消 / 抢占（新请求优先） ----------
    def _new_job(self, kind: str):
        self._job_seq += 1
        job_id = self._job_seq
        cancel = threading.Event()
        self._job_id = job_id
        self._job_cancel = cancel
        self._job_kind = kind
        return job_id, cancel

    def _clear_job_state(self) -> None:
        self._job_id = None
        self._job_cancel = None
        self._job_kind = None

    def _cancel_current_job(self) -> None:
        """中断当前后台任务：置取消标志 + 断开 HY 请求 + 作废旧任务事件。"""
        cancel = self._job_cancel
        if cancel is not None:
            cancel.set()
        if self.translator is not None:
            try:
                self.translator.cancel_current()
            except Exception:
                pass
        self._job_seq += 1      # 让旧任务已入队/在途事件全部失效
        self._clear_job_state()

    def _emitter(self, job_id: int, cancel_event: threading.Event):
        q = self.events

        def emit(kind: str, payload) -> bool:
            if cancel_event.is_set() or job_id != self._job_id:
                return False
            q.put(("job:" + kind, (job_id, payload)))
            return True

        return emit

    def _ensure_translator(self) -> TranslatorManager:
        with self.model_lock:
            if self.translator is None:
                self.translator = TranslatorManager()
                self.translator.load_fast()
            return self.translator

    def _dismiss_result_overlay(self) -> None:
        """关闭截屏结果浮层且不触发主窗口恢复。"""
        win = self.result_win
        self.result_win = None
        if win is not None and not win.closed:
            self._suppress_overlay_restore = True
            try:
                win.close()
            except Exception:
                pass
            finally:
                self._suppress_overlay_restore = False
        self._apply_floating_visibility()

    # ---------- 剪贴板快捷翻译（Ctrl+Alt+F） ----------
    def _on_clip_hotkey_pressed(self) -> None:
        """Ctrl+Alt+F：翻译剪贴板 → 提示框跟随鼠标显示进度 → 完成后隐藏并 Ctrl+V 粘贴译文。"""
        if self.selector.active:
            return
        text = self._read_clipboard_text()
        if not text:
            self._show_clip_toast_message("剪贴板里没有文本", "请先 Ctrl+C 或 Ctrl+X 复制要翻译的内容")
            return
        target_hwnd = foreground_window()
        # 前台优先：中断正在进行的截屏翻译/剪贴板翻译及浮层
        self._cancel_current_job()
        self._stop_clip_watch()
        self._close_clip_toast()
        self._dismiss_result_overlay()
        self._set_busy(False)
        if self._activity == "job":
            self._end_activity()

        self._clip_target_hwnd = target_hwnd
        target = self._target_lang()
        engine = self._current_engine()
        label = ENGINES[engine]["label"]
        job_id, cancel = self._new_job("clip")
        self._set_busy(True)
        self._begin_activity("job", f"正在翻译剪贴板（{label}）…")
        try:
            self._clip_toast = ClipToast(self.root, dark=self._dark)
            self._clip_toast.set_sub(f"引擎：{label} · Esc 取消")
        except Exception:
            self._clip_toast = None
        self._clip_esc_down = key_down(VK_ESCAPE)
        self._clip_watch_id = self.root.after(50, self._watch_clip_esc)
        threading.Thread(
            target=self._clip_job,
            args=(text, target, engine, job_id, cancel),
            daemon=True,
            name="clipboard-translate",
        ).start()

    def _read_clipboard_text(self) -> str:
        text = ""
        try:
            text = get_clipboard_text()
        except Exception:
            text = ""
        if not text:
            try:
                text = self.root.clipboard_get()
            except Exception:
                text = ""
        return (text or "").strip()

    def _clip_job(self, text: str, target, engine: str, job_id: int, cancel_event: threading.Event) -> None:
        emit = self._emitter(job_id, cancel_event)
        label = ENGINES[engine]["label"]
        try:
            if self.translator is None:
                emit("clip_stage", "首次运行：正在加载翻译模型：极速 Opus（英↔中）…")
            tr = self._ensure_translator()
            if cancel_event.is_set():
                raise TranslationCancelled()
            actual = tr.route(text, engine)
            if actual == "hy" and not tr.cached_preview(text, target):
                # 与截屏翻译一致：先 Opus 速览（提示在提示框里），再 HY 精翻
                try:
                    res0 = tr.translate(text, target, "fast", cancel_event=cancel_event)
                    if res0.text and not res0.passthrough and not cancel_event.is_set():
                        emit("clip_preview", res0.text)
                        emit("clip_stage", "Opus 速览已出 · HY-MT1.5 精翻中…")
                except TranslationCancelled:
                    raise
                except Exception:
                    pass
            if cancel_event.is_set():
                raise TranslationCancelled()
            emit("clip_stage", "正在精翻（HY-MT1.5-1.8B，约 4–7 秒）…" if actual == "hy"
                               else f"正在翻译（{label}）…")
            res = tr.translate(text, target, engine, cancel_event=cancel_event)
            if cancel_event.is_set():
                raise TranslationCancelled()
            out = res.text
            emit("ocr", text)
            emit("trans", out)
            parts = []
            if res.passthrough:
                parts.append("无需翻译（已是目标语言）")
            elif res.cached:
                parts.append("翻译 0.00s（缓存命中）")
            else:
                if res.load_elapsed > 0.05:
                    parts.append(f"加载 {res.load_elapsed:.1f}s")
                parts.append(f"翻译 {res.elapsed:.2f}s")
            parts.append(res.engine_used or ENGINES[engine]["short"])
            parts.append(f"{LANG_NAME.get(res.src, res.src)}→{LANG_NAME.get(res.tgt, res.tgt)}")
            emit("clip_done", (out, "完成：" + "  |  ".join(parts)))
        except TranslationCancelled:
            return
        except Exception as exc:
            if cancel_event.is_set():
                return
            emit("clip_error", f"{type(exc).__name__}: {exc}")

    def _finish_clip_job(self, text: str, status: str) -> None:
        """剪贴板翻译完成：先让提示框消失，再写剪贴板并自动粘贴。"""
        self._clear_job_state()
        self._stop_clip_watch()
        self._close_clip_toast()
        self._set_busy(False)
        if self._activity == "job":
            self._end_activity()
        self._status_text = status + " · 已粘贴译文"
        self.status_var.set(self._status_text)
        target_hwnd = self._clip_target_hwnd
        self.root.after(15, lambda: self._paste_clipboard_result(text, target_hwnd, status))

    def _paste_clipboard_result(self, text: str, target_hwnd: int, status: str) -> None:
        if self._quitting:
            return

        def work() -> None:
            try:
                if not set_clipboard_text(text):
                    self.events.put(("status", f"翻译完成，但写入剪贴板失败：{status}"))
                    return
                wait_modifiers_released(0.9)   # 等用户松开 Ctrl+Alt+F
                if target_hwnd:
                    ensure_foreground(target_hwnd)
                time.sleep(0.04)
                if not send_ctrl_v():
                    self.events.put(("status", f"翻译完成，但自动粘贴失败：{status}"))
            except Exception as exc:
                self.events.put(("status", f"自动粘贴失败：{type(exc).__name__}: {exc}"))

        threading.Thread(target=work, daemon=True, name="clipboard-paste").start()

    def _fail_clip_job(self, msg: str) -> None:
        self._clear_job_state()
        self._stop_clip_watch()
        self._set_busy(False)
        if self._activity == "job":
            self._end_activity()
        self._status_text = "剪贴板翻译失败：" + msg
        self.status_var.set(self._status_text)
        toast = self._clip_toast
        if toast is not None:
            short = msg if len(msg) <= 60 else msg[:60] + "…"
            toast.freeze("剪贴板翻译失败", short)
            self.root.after(1800, lambda t=toast: self._close_clip_toast_if(t))

    def _watch_clip_esc(self) -> None:
        """剪贴板翻译期间轮询 Esc（全局按键，不抢焦点也能响应）。"""
        self._clip_watch_id = None
        if self._job_kind != "clip" or self._quitting:
            return
        now_down = key_down(VK_ESCAPE)
        if now_down and not self._clip_esc_down:
            self._cancel_clip_by_esc()
            return
        self._clip_esc_down = now_down
        self._clip_watch_id = self.root.after(50, self._watch_clip_esc)

    def _cancel_clip_by_esc(self) -> None:
        self._cancel_current_job()
        self._stop_clip_watch()
        self._close_clip_toast()
        self._set_busy(False)
        if self._activity == "job":
            self._end_activity()
        self._status_text = "已取消剪贴板翻译（Esc）"
        self.status_var.set(self._status_text)

    def _stop_clip_watch(self) -> None:
        if self._clip_watch_id is not None:
            try:
                self.root.after_cancel(self._clip_watch_id)
            except Exception:
                pass
            self._clip_watch_id = None

    def _close_clip_toast(self) -> None:
        toast = self._clip_toast
        self._clip_toast = None
        if toast is not None:
            try:
                toast.close()
            except Exception:
                pass

    def _close_clip_toast_if(self, toast) -> None:
        if self._clip_toast is toast:
            self._close_clip_toast()

    def _show_clip_toast_message(self, main_text: str, sub_text: str = "", duration_ms: int = 1600) -> None:
        if self._job_kind == "clip":
            return
        self._close_clip_toast()
        try:
            toast = ClipToast(self.root, dark=self._dark)
            toast.freeze(main_text, sub_text)
            self._clip_toast = toast
            self.root.after(duration_ms, lambda t=toast: self._close_clip_toast_if(t))
        except Exception:
            self._status_text = main_text
            self.status_var.set(main_text)

    # ---------- 任务 ----------
    def translate_clipboard(self) -> None:
        if self.busy:
            return
        try:
            text = self.root.clipboard_get().strip()
        except Exception:
            text = ""
        if not text:
            self.status_var.set("剪贴板里没有文本")
            return
        self.start_ocr_translate(text=text)

    def _target_lang(self):
        return {"译为中文": "zh", "译为英文": "en"}.get(self.direction.get())

    def start_ocr_translate(self, image: Image.Image | None = None, text: str | None = None) -> None:
        if self.busy:
            return
        self._set_busy(True)
        engine = self._current_engine()
        label = ENGINES[engine]["label"]
        self._begin_activity("job", "正在准备识别…" if image is not None else f"正在翻译（{label}）…")
        target = self._target_lang()
        job_id, cancel = self._new_job("screen")
        threading.Thread(target=self._job, args=(image, text, target, engine, job_id, cancel),
                         daemon=True, name="screen-translate").start()

    def _job(self, image, text, target, engine: str, job_id: int,
             cancel_event: threading.Event) -> None:
        emit = self._emitter(job_id, cancel_event)
        label = ENGINES[engine]["label"]
        try:
            ocr_engine = ""
            if image is not None:
                with self.model_lock:
                    if cancel_event.is_set():
                        raise TranslationCancelled()
                    if self.ocr is None:
                        emit("phase", "首次运行：正在加载 OCR 模型（Windows OCR + RapidOCR small）…")
                        self.ocr = OcrEngine()
                        self.ocr.load()
                    emit("phase", "正在识别文字…")
                    ocr_res = self.ocr.recognize(image)
                if cancel_event.is_set():
                    raise TranslationCancelled()
                text = ocr_res.text.strip()
                t_ocr = ocr_res.elapsed
                ocr_engine = ocr_res.engine
                emit("ocr", text)
                if not text:
                    emit("trans", "")
                    emit("done", f"没有识别到文字（{t_ocr:.2f}s）")
                    return
            else:
                emit("ocr", text)
                t_ocr = 0.0

            if self.translator is None:
                emit("phase", "首次运行：正在加载翻译模型：极速 Opus（英↔中）…")
            tr = self._ensure_translator()
            if cancel_event.is_set():
                raise TranslationCancelled()
            actual = tr.route(text, engine)
            if actual == "hy" and not tr.cached_preview(text, target):
                # 先出 Opus 速览（约 0.1–0.3s），随后用 HY-MT1.5 精翻并在同一浮层替换
                try:
                    res0 = tr.translate(text, target, "fast", cancel_event=cancel_event)
                    if res0.text and not res0.passthrough and not cancel_event.is_set():
                        emit("trans", res0.text)
                        emit("preview", (res0.text, "Opus 速览 · 正在精翻（HY-MT1.5，约 4–7 秒）…"))
                except TranslationCancelled:
                    raise
                except Exception:
                    pass
            if cancel_event.is_set():
                raise TranslationCancelled()
            emit("phase", "正在精翻（HY-MT1.5-1.8B，约 4–7 秒）…" if actual == "hy"
                            else f"正在翻译（{label}）…")
            res = tr.translate(text, target, engine, cancel_event=cancel_event)
            if cancel_event.is_set():
                raise TranslationCancelled()
            out = res.text
            emit("trans", out)

            parts = []
            if image is not None:
                parts.append(f"识别 {t_ocr:.2f}s [{ocr_engine}]")
            if res.passthrough:
                parts.append("无需翻译（已是目标语言）")
            elif res.cached:
                parts.append("翻译 0.00s（缓存命中）")
            else:
                if res.load_elapsed > 0.05:
                    parts.append(f"加载 {res.load_elapsed:.1f}s")
                parts.append(f"翻译 {res.elapsed:.2f}s")
            parts.append(res.engine_used or ENGINES[engine]["short"])
            parts.append(f"{LANG_NAME.get(res.src, res.src)}→{LANG_NAME.get(res.tgt, res.tgt)}")
            emit("done", "完成：" + "  |  ".join(parts))
        except TranslationCancelled:
            return
        except Exception as exc:
            if cancel_event.is_set():
                return
            emit("error", f"{type(exc).__name__}: {exc}")


# ---------- 命令行模式 ----------
def run_cli(args) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    out_lines: list[str] = []

    def emit(line: str = "") -> None:
        out_lines.append(str(line))
        try:
            print(line)
        except Exception:
            pass

    def flush_out() -> None:
        if not args.out:
            return
        try:
            Path(args.out).write_text("\n".join(out_lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    ocr_engine = ""
    if args.cli_image:
        ocr = OcrEngine()
        ocr.load()
        res_ocr = ocr.recognize(args.cli_image)
        emit(f"[OCR] {res_ocr.engine} | 自动语种 {LANG_NAME.get(res_ocr.lang, res_ocr.lang)} | "
             f"识别 {res_ocr.elapsed:.2f}s，{len(res_ocr.lines)} 行：")
        for line in res_ocr.lines:
            emit(f"   {line}")
        text = res_ocr.text.strip()
        ocr_engine = res_ocr.engine
    else:
        text = (args.cli_text or "").strip()
    if not text:
        emit("没有可翻译的文本")
        flush_out()
        return 1
    engine_label = ENGINES[args.engine]["label"]
    if args.model:
        engine_label += f"（自定义 HY 模型 {Path(args.model).name}）"
    manager = TranslatorManager(hy_model_path=args.model or None)
    t0 = time.perf_counter()
    res = manager.translate(text, None if args.to == "auto" else args.to, args.engine)
    total = time.perf_counter() - t0
    manager.close()
    direction = f"{LANG_NAME.get(res.src, res.src)}→{LANG_NAME.get(res.tgt, res.tgt)}"
    emit(f"[翻译] {engine_label}（实际引擎 {res.engine_used}）| 方向 {direction} | 生成 {res.elapsed:.2f}s"
         + (f" | 加载/预热 {res.load_elapsed:.1f}s" if res.load_elapsed > 0.05 else "")
         + f" | 总耗时 {total:.2f}s"
         + (" | 缓存命中" if res.cached else "")
         + (" | 无需翻译（已是目标语言）" if res.passthrough else ""))
    emit(res.text)
    flush_out()
    return 0


# ---------- 自检（打包产物验证用：不需要人工操作，结果写文件） ----------
def run_selftest(report_path: str) -> int:
    """预热模型 → 验证托盘隐藏/恢复 → 跑一遍 OCR+翻译 → 写报告并退出。"""
    lines: list[str] = []

    def log(msg: str) -> None:
        lines.append(str(msg))

    def flush() -> None:
        try:
            Path(report_path).write_text("\n".join(lines) + "\n", encoding="utf-8")
        except OSError:
            pass

    root = None
    app = None
    state = {"phase": "warmup", "t0": time.perf_counter(), "tj": 0.0}
    result = {"ok": False}

    try:
        import ctranslate2
        import openvino
        import pystray
        import rapidocr
        import sentencepiece
        import winrt.windows.media.ocr  # noqa: F401

        log(f"frozen={is_frozen()} executable={sys.executable}")
        log(f"app_root={app_root()}")
        log(f"python={sys.version.split()[0]} openvino={openvino.get_version()} "
            f"rapidocr={getattr(rapidocr, '__version__', '?')} ctranslate2={ctranslate2.__version__} "
            f"pystray={getattr(pystray, '__version__', '?')}")
        dlls = sorted(p.name.lower() for p in app_root().iterdir() if p.is_file() and p.suffix.lower() == ".dll")
        log(f"vc_runtime_dlls_next_to_exe={dlls}")
        det = app_root() / "models" / "rapidocr_small" / "PP-OCRv6_det_small.onnx"
        rec = app_root() / "models" / "rapidocr_small" / "PP-OCRv6_rec_small.onnx"
        opus1 = app_root() / "models" / "opus-mt-en-zh-int8" / "model.bin"
        opus2 = app_root() / "models" / "opus-mt-zh-en-int8" / "model.bin"
        hy_gguf = app_root() / "models" / "hy" / "HY-MT1.5-1.8B-Q4_K_M.gguf"
        llama_exe = app_root() / "models" / "llama" / "llama-server.exe"
        log(f"models: det={det.exists()} rec={rec.exists()} opus_en_zh={opus1.exists()} "
            f"opus_zh_en={opus2.exists()} hy_gguf={hy_gguf.exists()} llama_server={llama_exe.exists()}")
        log(f"config_file={_state_file()} (next_to_app_dir={_state_file().parent == app_root()})")

        enable_dpi_awareness()
        root = tk.Tk()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        root.geometry(f"780x620+{sw + 300}+{sh + 300}")
        root.withdraw()
        app = SilentTranslateApp(root, preload=True, enable_tray=True)

        def finish(ok: bool) -> None:
            result["ok"] = ok
            log(f"RESULT: {'PASS' if ok else 'FAIL'}")
            flush()
            try:
                if app is not None:
                    app.quit_app()
            except Exception as exc:
                log(f"quit error: {type(exc).__name__}: {exc}")
            try:
                if root is not None:
                    root.quit()
            except Exception:
                pass

        def tick() -> None:
            now = time.perf_counter()
            status = app.status_var.get()
            if state["phase"] == "warmup":
                if "模型已就绪" in status:
                    log(f"[warmup] {now - state['t0']:.1f}s: {status}")
                    log(f"[hotkey] error_code={app.hotkey.error_code} clip_error_code={app.hotkey_clip.error_code}")
                    log(f"[tray] available={app.tray.available if app.tray else None} error={app._tray_error!r}")
                    app.hide_to_tray(notify=False)
                    root.update()
                    hidden_state = root.state()
                    log(f"[tray] hide -> state={hidden_state} hidden_flag={app._hidden_to_tray}")
                    app.show_from_tray(activate=False)
                    root.update()
                    shown_state = root.state()
                    log(f"[tray] show -> state={shown_state} hidden_flag={app._hidden_to_tray}")
                    root.withdraw()
                    if hidden_state != "withdrawn" or shown_state != "normal":
                        log("[tray] FAILED state transition")
                        finish(False)
                        return
                    if app.tray is None or not app.tray.available:
                        log("[tray] FAILED tray not available")
                        finish(False)
                        return
                    state["phase"] = "job"
                    state["tj"] = now
                    # 强制走 HY-MT1.5，验证文档精翻链路
                    app.engine_var.set(ENGINES["hy"]["label"])
                    img = Image.new("RGB", (480, 110), "white")
                    draw = ImageDraw.Draw(img)
                    try:
                        font = ImageFont.truetype(r"C:\Windows\Fonts\arial.ttf", 36)
                    except Exception:
                        font = ImageFont.load_default()
                    draw.text((16, 30), "Immediate Actions Required", fill="black", font=font)
                    app.start_ocr_translate(image=img)
                elif "预热失败" in status or now - state["t0"] > 240:
                    log(f"[warmup] FAILED or TIMEOUT: {status}")
                    finish(False)
                    return
            elif state["phase"] == "job":
                if not app.busy and app._activity is None:
                    dst = app.txt_dst.get("1.0", "end").strip()
                    src = app.txt_src.get("1.0", "end").strip()
                    log(f"[job en->zh] status: {status}")
                    log(f"[job en->zh] src: {src!r}")
                    log(f"[job en->zh] dst: {dst!r}")
                    cjk = sum(1 for ch in dst if "\u4e00" <= ch <= "\u9fff")
                    ok = (status.startswith("完成") and "英文→中文" in status and cjk >= 2
                          and "HY-MT1.5" in status)
                    if not ok:
                        finish(False)
                        return
                    # 第二轮：中文截图 → 自动判断为中→英（切回智能：短文本走极速 Opus）
                    state["phase"] = "job_zh"
                    state["tj"] = now
                    app.engine_var.set(ENGINES["smart"]["label"])
                    img2 = Image.new("RGB", (480, 110), "#202024")
                    draw2 = ImageDraw.Draw(img2)
                    try:
                        font2 = ImageFont.truetype(r"C:\Windows\Fonts\msyh.ttc", 34)
                    except Exception:
                        font2 = ImageFont.load_default()
                    draw2.text((16, 30), "有可用更新，请重启。", fill="white", font=font2)
                    app.start_ocr_translate(image=img2)
                elif now - state["tj"] > 120:
                    log(f"[job en->zh] TIMEOUT: {status}")
                    finish(False)
                    return
            elif state["phase"] == "job_zh":
                if not app.busy and app._activity is None:
                    dst = app.txt_dst.get("1.0", "end").strip()
                    src = app.txt_src.get("1.0", "end").strip()
                    log(f"[job zh->en] status: {status}")
                    log(f"[job zh->en] src: {src!r}")
                    log(f"[job zh->en] dst: {dst!r}")
                    latin = sum(1 for ch in dst if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
                    ok = status.startswith("完成") and "中文→英文" in status and latin >= 4
                    finish(ok)
                    return
                if now - state["tj"] > 120:
                    log(f"[job zh->en] TIMEOUT: {status}")
                    finish(False)
                    return
            root.after(100, tick)

        root.after(100, tick)
        root.mainloop()
        if app is not None:
            app.quit_app()
    except Exception as exc:
        import traceback
        log("EXCEPTION: " + "".join(traceback.format_exception(exc)))
        flush()
        result["ok"] = False
    flush()
    return 0 if result["ok"] else 1


def main() -> None:
    ap = argparse.ArgumentParser(description=WINDOW_TITLE)
    ap.add_argument("--cli-image", help="命令行模式：识别这张图片并翻译")
    ap.add_argument("--cli-text", help="命令行模式：翻译这段文字")
    ap.add_argument("--to", default="auto", choices=["auto", "zh", "en"])
    ap.add_argument("--engine", default=DEFAULT_ENGINE, choices=list(ENGINES.keys()),
                    help="翻译引擎：smart=智能（文档精翻，默认），hy=HY-MT1.5 精翻，fast=极速 Opus")
    ap.add_argument("--model", default=None, help="命令行模式：自定义 HY-MT1.5 GGUF 路径（可选）")
    ap.add_argument("--out", default=None, help="命令行模式：把输出同时写入该 UTF-8 文本文件（windowed 打包版用）")
    ap.add_argument("--autostart", action="store_true",
                    help="开机自启模式：启动后直接缩到系统托盘，不显示主窗口")
    ap.add_argument("--selftest", metavar="REPORT_FILE", default=None,
                    help="自检：预热模型、验证托盘与 OCR+翻译，结果写入文件后退出")
    ap.add_argument("--selftest-gui", action="store_true", help="只验证 GUI 能创建后立即退出")
    args = ap.parse_args()

    _neutralize_std_streams()

    if args.selftest:
        sys.exit(run_selftest(args.selftest))
    if args.cli_image or args.cli_text:
        sys.exit(run_cli(args))

    if args.selftest_gui:
        enable_dpi_awareness()
        root = tk.Tk()
        root.withdraw()
        root.update_idletasks()
        root.destroy()
        print("GUI OK")
        return

    # 单实例：已有实例在运行时（主窗口或托盘里），通知它恢复窗口后本次启动直接退出
    guard = SingleInstanceGuard()
    if not guard.acquire(signal_existing=not args.autostart):
        return

    enable_dpi_awareness()
    root = tk.Tk()
    root.withdraw()   # 整个构建期间保持隐藏：布局/尺寸/居中/深色标题栏都就绪后再一次性显示
    app = SilentTranslateApp(root, preload=True, enable_tray=True)
    guard.start_listener(lambda: app.events.put(("tray", "show")))
    app.center_on_startup()   # 在隐藏状态下算好最终尺寸并居中
    if args.autostart:
        # 开机自启：不弹主窗口，直接待命在系统托盘（桌面悬浮图标照常在顶部）
        app.hide_to_tray(notify=False)
    else:
        app.show_main_window()   # 直接显示完整窗口，不再出现「先小窗再展开」的过程
    try:
        root.mainloop()
    finally:
        guard.release()


if __name__ == "__main__":
    main()
