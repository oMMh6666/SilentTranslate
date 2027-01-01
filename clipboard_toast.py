# -*- coding: utf-8 -*-
"""剪贴板翻译的跟随鼠标小提示框 + Win32 剪贴板/粘贴辅助。

设计要点：
  - 提示框是不抢焦点的置顶小卡片（WS_EX_NOACTIVATE + WS_EX_TOOLWINDOW），
    跟随鼠标移动，显示「剪贴板翻译中… 0.4 秒」与当前阶段/速览；
  - 翻译完成后提示框直接销毁，再由 send_ctrl_v() 向原前台窗口粘贴译文；
  - Esc 取消由主程序轮询 GetAsyncKeyState(VK_ESCAPE) 检测（见 screen_translate.py）。
"""
from __future__ import annotations

import ctypes
import time
import tkinter as tk
from ctypes import wintypes
from typing import Optional

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)

# ---------- 常量 ----------
VK_CONTROL = 0x11
VK_MENU = 0x12
VK_SHIFT = 0x10
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_ESCAPE = 0x1B
VK_V = 0x56

INPUT_KEYBOARD = 1
KEYEVENTF_KEYUP = 0x0002
CF_UNICODETEXT = 13
GMEM_MOVEABLE = 0x0002

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_APPWINDOW = 0x00040000
WS_EX_NOACTIVATE = 0x08000000

PALETTE = {
    "dark": {
        "bg": "#1e2228", "header_bg": "#2a3038", "border": "#4c8bf5", "fg": "#f2f4f8",
        "muted": "#aeb7c4",
    },
    "light": {
        "bg": "#ffffff", "header_bg": "#eef1f5", "border": "#4c8bf5", "fg": "#1b1b1b",
        "muted": "#5b6674",
    },
}

# ---------- Win32 结构体 ----------
ULONG_PTR = ctypes.c_size_t


class _POINT(ctypes.Structure):
    _fields_ = [("x", wintypes.LONG), ("y", wintypes.LONG)]


class _KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", wintypes.WORD),
        ("wScan", wintypes.WORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", wintypes.LONG),
        ("dy", wintypes.LONG),
        ("mouseData", wintypes.DWORD),
        ("dwFlags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ULONG_PTR),
    ]


class _HARDWAREINPUT(ctypes.Structure):
    _fields_ = [("uMsg", wintypes.DWORD), ("wParamL", wintypes.WORD), ("wParamH", wintypes.WORD)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("ki", _KEYBDINPUT), ("mi", _MOUSEINPUT), ("hi", _HARDWAREINPUT)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


# ---------- 基础函数 ----------
def cursor_pos() -> tuple[int, int]:
    pt = _POINT()
    try:
        _user32.GetCursorPos(ctypes.byref(pt))
        return int(pt.x), int(pt.y)
    except Exception:
        return 0, 0


def key_down(vk: int) -> bool:
    """全局按键是否处于按下状态（无需窗口焦点）。"""
    try:
        return bool(_user32.GetAsyncKeyState(vk) & 0x8000)
    except Exception:
        return False


def wait_modifiers_released(timeout: float = 0.9) -> bool:
    """等待 Ctrl/Alt/Shift/Win 松开，避免程序发送的 Ctrl+V 与用户按住的组合键打架。"""
    deadline = time.perf_counter() + timeout
    mods = (VK_CONTROL, VK_MENU, VK_SHIFT, VK_LWIN, VK_RWIN)
    while time.perf_counter() < deadline:
        if not any(key_down(v) for v in mods):
            return True
        time.sleep(0.01)
    return False


def foreground_window() -> int:
    try:
        _user32.GetForegroundWindow.restype = ctypes.c_void_p
        h = _user32.GetForegroundWindow()
        return int(h) if h else 0
    except Exception:
        return 0


def ensure_foreground(hwnd: int) -> bool:
    """尽量把原目标窗口恢复到前台（通常本来就在前台，退化为空操作）。"""
    if not hwnd:
        return False
    try:
        _user32.IsWindow.argtypes = [ctypes.c_void_p]
        _user32.IsWindow.restype = wintypes.BOOL
        _user32.IsIconic.argtypes = [ctypes.c_void_p]
        _user32.IsIconic.restype = wintypes.BOOL
        _user32.ShowWindow.argtypes = [ctypes.c_void_p, ctypes.c_int]
        _user32.ShowWindow.restype = wintypes.BOOL
        _user32.SetForegroundWindow.argtypes = [ctypes.c_void_p]
        _user32.SetForegroundWindow.restype = wintypes.BOOL
        _user32.BringWindowToTop.argtypes = [ctypes.c_void_p]
        _user32.BringWindowToTop.restype = wintypes.BOOL
        _user32.SetActiveWindow.argtypes = [ctypes.c_void_p]
        _user32.SetActiveWindow.restype = ctypes.c_void_p
        _user32.GetWindowThreadProcessId.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
        _user32.GetWindowThreadProcessId.restype = wintypes.DWORD
        _user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
        _user32.AttachThreadInput.restype = wintypes.BOOL
        h = ctypes.c_void_p(hwnd)
        if not _user32.IsWindow(h):
            return False
        if foreground_window() == hwnd:
            return True
        if _user32.IsIconic(h):
            _user32.ShowWindow(h, 9)  # SW_RESTORE
        if _user32.SetForegroundWindow(h) and foreground_window() == hwnd:
            return True
        # AttachThreadInput 绕过前台锁（调用方不在前台时的常见失败场景）
        cur_tid = _kernel32.GetCurrentThreadId()
        fg = foreground_window()
        fg_tid = _user32.GetWindowThreadProcessId(ctypes.c_void_p(fg), None) if fg else 0
        tgt_tid = _user32.GetWindowThreadProcessId(h, None)
        attached = []
        try:
            for tid in (fg_tid, tgt_tid):
                if tid and tid != cur_tid:
                    if _user32.AttachThreadInput(cur_tid, tid, True):
                        attached.append(tid)
            _user32.BringWindowToTop(h)
            _user32.SetForegroundWindow(h)
            _user32.SetActiveWindow(h)
            _user32.SetFocus(h)
        finally:
            for tid in attached:
                try:
                    _user32.AttachThreadInput(cur_tid, tid, False)
                except Exception:
                    pass
        if foreground_window() == hwnd:
            return True
        # 最后尝试：轻点 Alt 解除前台锁后再置前
        try:
            _user32.keybd_event(0x12, 0, 0, 0)
            _user32.keybd_event(0x12, 0, KEYEVENTF_KEYUP, 0)
            _user32.SetForegroundWindow(h)
        except Exception:
            pass
        return foreground_window() == hwnd
    except Exception:
        return False


def send_ctrl_v() -> bool:
    """向当前前台窗口发送 Ctrl+V（SendInput，失败回落 keybd_event）。"""
    seq = [
        (VK_CONTROL, 0),
        (VK_V, 0),
        (VK_V, KEYEVENTF_KEYUP),
        (VK_CONTROL, KEYEVENTF_KEYUP),
    ]
    try:
        arr = (_INPUT * len(seq))()
        for i, (vk, flags) in enumerate(seq):
            inp = arr[i]
            inp.type = INPUT_KEYBOARD
            inp.ki.wVk = vk
            inp.ki.wScan = 0
            inp.ki.dwFlags = flags
            inp.ki.time = 0
            inp.ki.dwExtraInfo = 0
        _user32.SendInput.argtypes = [wintypes.UINT, ctypes.POINTER(_INPUT), ctypes.c_int]
        _user32.SendInput.restype = wintypes.UINT
        sent = _user32.SendInput(len(seq), arr, ctypes.sizeof(_INPUT))
        if sent == len(seq):
            return True
    except Exception:
        pass
    try:
        for vk, flags in seq:
            _user32.keybd_event(vk, 0, flags, 0)
        return True
    except Exception:
        return False


def get_clipboard_text() -> str:
    """读取剪贴板 Unicode 文本；没有文本返回空串。"""
    _user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.GetClipboardData.argtypes = [wintypes.UINT]
    _user32.GetClipboardData.restype = ctypes.c_void_p
    _user32.CloseClipboard.restype = wintypes.BOOL
    _kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL

    opened = False
    for _ in range(12):
        if _user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if not opened:
        return ""
    try:
        h = _user32.GetClipboardData(CF_UNICODETEXT)
        if not h:
            return ""
        p = _kernel32.GlobalLock(ctypes.c_void_p(h))
        if not p:
            return ""
        try:
            return ctypes.wstring_at(p)
        finally:
            _kernel32.GlobalUnlock(ctypes.c_void_p(h))
    except Exception:
        return ""
    finally:
        try:
            _user32.CloseClipboard()
        except Exception:
            pass


def set_clipboard_text(text: str) -> bool:
    """把 Unicode 文本写入系统剪贴板（不依赖 Tk 剪贴板所有权）。"""
    _user32.OpenClipboard.argtypes = [ctypes.c_void_p]
    _user32.OpenClipboard.restype = wintypes.BOOL
    _user32.EmptyClipboard.restype = wintypes.BOOL
    _user32.SetClipboardData.argtypes = [wintypes.UINT, ctypes.c_void_p]
    _user32.SetClipboardData.restype = ctypes.c_void_p
    _user32.CloseClipboard.restype = wintypes.BOOL
    _kernel32.GlobalAlloc.argtypes = [wintypes.UINT, ctypes.c_size_t]
    _kernel32.GlobalAlloc.restype = ctypes.c_void_p
    _kernel32.GlobalLock.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalLock.restype = ctypes.c_void_p
    _kernel32.GlobalUnlock.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalUnlock.restype = wintypes.BOOL
    _kernel32.GlobalFree.argtypes = [ctypes.c_void_p]
    _kernel32.GlobalFree.restype = ctypes.c_void_p

    data = (text + "\0").encode("utf-16-le")
    opened = False
    for _ in range(12):
        if _user32.OpenClipboard(None):
            opened = True
            break
        time.sleep(0.02)
    if not opened:
        return False
    hmem = None
    try:
        _user32.EmptyClipboard()
        hmem = _kernel32.GlobalAlloc(GMEM_MOVEABLE, len(data))
        if not hmem:
            return False
        p = _kernel32.GlobalLock(ctypes.c_void_p(hmem))
        if not p:
            _kernel32.GlobalFree(ctypes.c_void_p(hmem))
            return False
        try:
            ctypes.memmove(p, data, len(data))
        finally:
            _kernel32.GlobalUnlock(ctypes.c_void_p(hmem))
        if not _user32.SetClipboardData(CF_UNICODETEXT, ctypes.c_void_p(hmem)):
            _kernel32.GlobalFree(ctypes.c_void_p(hmem))
            return False
        hmem = None   # 系统接管所有权
        return True
    except Exception:
        if hmem:
            try:
                _kernel32.GlobalFree(ctypes.c_void_p(hmem))
            except Exception:
                pass
        return False
    finally:
        try:
            _user32.CloseClipboard()
        except Exception:
            pass


def _apply_no_activate(win: tk.Toplevel) -> None:
    """不占任务栏、不抢焦点。"""
    try:
        win.update_idletasks()
        hwnd = _user32.GetParent(win.winfo_id()) or win.winfo_id()
        style = _user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        _user32.SetWindowLongW(
            hwnd, GWL_EXSTYLE,
            (style & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE,
        )
    except Exception:
        pass


class ClipToast:
    """跟随鼠标的小提示框：显示「剪贴板翻译中… x.x 秒」与阶段/速览信息。"""

    WIDTH = 286

    def __init__(self, root: tk.Misc, dark: bool = True):
        self.root = root
        self._closed = False
        self._follow_id: Optional[str] = None
        self._timer_id: Optional[str] = None
        self._t0 = time.perf_counter()
        self._x = self._y = self._h = -1

        p = PALETTE["dark" if dark else "light"]
        top = tk.Toplevel(root)
        self.top = top
        try:
            top.overrideredirect(True)
            top.attributes("-topmost", True)
        except tk.TclError:
            pass
        top.configure(bg=p["border"])
        container = tk.Frame(top, bg=p["bg"], bd=0, highlightthickness=0)
        container.pack(fill="both", expand=True, padx=1, pady=1)
        self._container = container
        self.lbl_main = tk.Label(container, text="剪贴板翻译中… 0.0 秒", bg=p["bg"], fg=p["fg"],
                                 font=("Microsoft YaHei UI", 10, "bold"), anchor="w", justify="left",
                                 padx=10, pady=0)
        self.lbl_main.pack(fill="x", pady=(6, 0))
        self.lbl_sub = tk.Label(container, text="", bg=p["bg"], fg=p["muted"],
                                font=("Microsoft YaHei UI", 8), anchor="w", justify="left",
                                padx=10, wraplength=self.WIDTH - 20)
        self.lbl_sub.pack(fill="x", pady=(2, 6))
        _apply_no_activate(top)
        self._place()
        self._tick()
        self._follow()

    # ---------- 对外 ----------
    def set_sub(self, text: str) -> None:
        if self._closed:
            return
        try:
            self.lbl_sub.configure(text=text or "")
        except tk.TclError:
            pass

    def freeze(self, main_text: str, sub_text: str = "") -> None:
        """停止计时并固定文案（用于无文本/出错等提示）。"""
        if self._closed:
            return
        if self._timer_id is not None:
            try:
                self.top.after_cancel(self._timer_id)
            except tk.TclError:
                pass
            self._timer_id = None
        try:
            self.lbl_main.configure(text=main_text)
            self.lbl_sub.configure(text=sub_text)
        except tk.TclError:
            pass

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        for attr in ("_follow_id", "_timer_id"):
            tid = getattr(self, attr, None)
            if tid is not None:
                try:
                    self.top.after_cancel(tid)
                except tk.TclError:
                    pass
                setattr(self, attr, None)
        try:
            self.top.destroy()
        except tk.TclError:
            pass

    # ---------- 内部 ----------
    def _tick(self) -> None:
        if self._closed:
            return
        elapsed = time.perf_counter() - self._t0
        try:
            self.lbl_main.configure(text=f"剪贴板翻译中… {elapsed:.1f} 秒")
            self._timer_id = self.top.after(100, self._tick)
        except tk.TclError:
            self._timer_id = None

    def _place(self) -> None:
        if self._closed:
            return
        try:
            cx, cy = cursor_pos()
            sw = int(self.top.winfo_screenwidth())
            sh = int(self.top.winfo_screenheight())
            self.top.update_idletasks()
            h = max(40, int(self.top.winfo_reqheight()))
            x = max(0, min(cx + 16, max(0, sw - self.WIDTH - 4)))
            y = max(0, min(cy + 20, max(0, sh - h - 4)))
            if (x, y, h) != (self._x, self._y, self._h):
                self.top.geometry(f"{self.WIDTH}x{h}+{x}+{y}")
                self._x, self._y, self._h = x, y, h
        except tk.TclError:
            pass

    def _follow(self) -> None:
        if self._closed:
            return
        self._place()
        try:
            self._follow_id = self.top.after(40, self._follow)
        except tk.TclError:
            self._follow_id = None
