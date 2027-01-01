# -*- coding: utf-8 -*-
"""桌面顶部悬浮图标：直接使用主程序图标（assets/app_256.png），无底板，空白处逐像素透明。

渲染：
  - WS_EX_LAYERED + UpdateLayeredWindow 逐像素 Alpha：图标等比缩放后居中放进 60px 透明画布
    （图标 52px，四周各留 4px 透明边距；随系统 DPI 缩放）；
  - 不画圆形底板、不加投影，图标以外的区域 alpha=0，直接透出桌面，也不拦截鼠标点击。

交互：
  - 常驻屏幕最上层、无边框，默认贴在主屏顶部居中；
  - 左键单击 → 截图翻译（框选屏幕区域）；按住左键拖动 → 任意位置（松手回调上层保存）；
  - 右键 → 菜单：框选翻译 / 贴顶居中 / 关闭悬浮图标；
  - 关闭后不再自动出现，是否显示由上层（config.json 的 floating_icon）决定；
  - WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE：不占任务栏、不进 Alt+Tab、点击不抢焦点。
"""
from __future__ import annotations

import ctypes
import tkinter as tk
from ctypes import wintypes
from typing import Callable, Optional

from PIL import Image

from app_paths import resource_path

# ---------- 设计基准（1x，100% DPI） ----------
BASE_CANVAS = 60.0       # 透明画布边长（窗口尺寸）
LOGO_SIZE = 40.0         # 主程序图标绘制边长（居中，四周留透明边距）
ICON_REL = "assets/app_256.png"

_MENU_BG = "#2a3038"
_MENU_FG = "#f2f4f8"
_MENU_ACTIVE_BG = "#3b82f6"

# ---------- Win32 ----------
_GWL_EXSTYLE = -20
_WS_EX_TOOLWINDOW = 0x00000080
_WS_EX_NOACTIVATE = 0x08000000
_WS_EX_APPWINDOW = 0x00040000
_WS_EX_LAYERED = 0x00080000

_SW_HIDE = 0
_SW_SHOWNOACTIVATE = 4
_ULW_ALPHA = 2
_AC_SRC_OVER = 0
_AC_SRC_ALPHA = 1

_user32 = ctypes.WinDLL("user32", use_last_error=True)
_gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)


class _BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


class _BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", wintypes.LONG),
        ("biHeight", wintypes.LONG),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", wintypes.LONG),
        ("biYPelsPerMeter", wintypes.LONG),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class _BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", _BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 3)]


_user32.UpdateLayeredWindow.argtypes = [
    wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT), ctypes.POINTER(wintypes.SIZE),
    wintypes.HDC, ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
    ctypes.POINTER(_BLENDFUNCTION), wintypes.DWORD,
]
_user32.UpdateLayeredWindow.restype = wintypes.BOOL
_user32.GetDC.argtypes = [wintypes.HWND]
_user32.GetDC.restype = wintypes.HDC
_user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
_user32.GetParent.argtypes = [wintypes.HWND]
_user32.GetParent.restype = wintypes.HWND
_user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.GetWindowLongW.restype = ctypes.c_long
_user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_long]
_user32.SetWindowLongW.restype = ctypes.c_long
_user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
_user32.ShowWindow.restype = wintypes.BOOL

_gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
_gdi32.CreateCompatibleDC.restype = wintypes.HDC
_gdi32.CreateDIBSection.argtypes = [
    wintypes.HDC, ctypes.POINTER(_BITMAPINFO), wintypes.UINT,
    ctypes.POINTER(ctypes.c_void_p), wintypes.HANDLE, wintypes.DWORD,
]
_gdi32.CreateDIBSection.restype = wintypes.HBITMAP
_gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
_gdi32.SelectObject.restype = wintypes.HGDIOBJ
_gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
_gdi32.DeleteDC.argtypes = [wintypes.HDC]


def make_badge_image(canvas_px: int) -> Image.Image:
    """与主程序相同的图标（app_256.png）等比缩放并居中放入透明画布，空白处 alpha=0。"""
    canvas_px = max(24, int(canvas_px))
    logo_px = max(16, int(round(canvas_px * LOGO_SIZE / BASE_CANVAS)))
    src = Image.open(resource_path(ICON_REL)).convert("RGBA")
    logo = src.resize((logo_px, logo_px), Image.LANCZOS)
    out = Image.new("RGBA", (canvas_px, canvas_px), (0, 0, 0, 0))
    off = (canvas_px - logo_px) // 2
    out.alpha_composite(logo, (off, off))
    return out


def _premultiplied_bgra(img: Image.Image) -> bytes:
    """RGBA → UpdateLayeredWindow 需要的预乘 Alpha、BGRA 字节序。"""
    # 延迟导入避免顶层多带依赖
    from PIL import ImageChops

    r, g, b, a = img.convert("RGBA").split()
    rp = ImageChops.multiply(r, a)
    gp = ImageChops.multiply(g, a)
    bp = ImageChops.multiply(b, a)
    return Image.merge("RGBA", (bp, gp, rp, a)).tobytes()


class FloatingIcon:
    """桌面顶部悬浮图标（主程序图标本体，逐像素透明，无底板）。"""

    def __init__(
        self,
        root: tk.Misc,
        on_left_click: Optional[Callable[[], None]] = None,
        on_close: Optional[Callable[[], None]] = None,
        on_moved: Optional[Callable[[int, int], None]] = None,
        pos: Optional[tuple[int, int]] = None,
    ):
        self.root = root
        self._on_left_click = on_left_click
        self._on_close = on_close
        self._on_moved = on_moved
        self._alive = True
        self._visible = False
        self._press: Optional[tuple[int, int]] = None
        self._moved = False
        self._orig = (0, 0)
        self._x = self._y = 0

        try:
            scale = float(root.winfo_fpixels("1i")) / 96.0
        except Exception:
            scale = 1.0
        self._scale = max(1.0, min(2.5, scale))
        self.size = int(round(BASE_CANVAS * self._scale))
        self._surfaces: dict[int, bytes] = {}

        top = tk.Toplevel(root)
        self.top = top
        top.withdraw()
        top.overrideredirect(True)
        top.configure(bg="#101216")
        try:
            top.attributes("-topmost", True)
        except tk.TclError:
            pass

        self.canvas = tk.Canvas(top, width=self.size, height=self.size, bg="#101216",
                                highlightthickness=0, bd=0, cursor="hand2")
        self.canvas.pack(fill="both", expand=True)

        self._build_menu()
        self._place_initial(pos)
        top.geometry(f"{self.size}x{self.size}+{self._x}+{self._y}")
        top.update_idletasks()
        self._hwnd = int(_user32.GetParent(top.winfo_id()) or top.winfo_id())
        self._apply_ex_styles()

        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        # 用 ButtonRelease-3 弹出菜单：Tk 右键菜单是模态循环，若在按下时就弹出，
        # 同一次点击的松开事件会被菜单当成「点在菜单外」立刻关掉；松开时再弹最稳。
        self.canvas.bind("<ButtonRelease-3>", self._on_context)

    # ---------- 对外 ----------
    @property
    def alive(self) -> bool:
        if not self._alive:
            return False
        try:
            return bool(self.top.winfo_exists())
        except tk.TclError:
            return False

    @property
    def visible(self) -> bool:
        return self.alive and self._visible

    def icon_center(self) -> tuple[int, int]:
        """图标在屏幕上的中心坐标。"""
        return int(round(self._x + self.size / 2)), int(round(self._y + self.size / 2))

    # 兼容旧调用名
    ball_center = icon_center

    def show(self) -> bool:
        """显示悬浮图标（保留上次位置，越界自动拉回屏幕内）。"""
        if not self.alive:
            return False
        if self._visible:
            return True
        try:
            x, y = self._clamp(self._x, self._y)
            self._x, self._y = x, y
            # 先画好分层表面并显示，再置顶，避免出现空白方框闪烁
            self._present_surface(x, y)
            _user32.ShowWindow(self._hwnd, _SW_SHOWNOACTIVATE)
            try:
                self.top.attributes("-topmost", True)
            except tk.TclError:
                pass
            self._visible = True
        except Exception:
            self._visible = False
        return self._visible

    def hide(self) -> None:
        """临时隐藏（框选截屏 / 结果浮层期间），不改变用户的开关状态。"""
        if not self.alive:
            return
        try:
            _user32.ShowWindow(self._hwnd, _SW_HIDE)
        except Exception:
            pass
        self._visible = False

    def reset_position(self) -> None:
        """贴回主屏顶部居中。"""
        x, y = self._default_pos()
        self._set_pos(x, y, force_present=True)
        self._notify_moved()

    def destroy(self) -> None:
        self._alive = False
        self._visible = False
        try:
            self.top.destroy()
        except tk.TclError:
            pass

    # ---------- 内部：窗口样式 / 位置 ----------
    def _build_menu(self) -> None:
        self.menu = tk.Menu(
            self.top, tearoff=0, bg=_MENU_BG, fg=_MENU_FG,
            activebackground=_MENU_ACTIVE_BG, activeforeground="#ffffff",
            disabledforeground="#6c7480", bd=0, relief="flat",
        )
        self.menu.add_command(label="框选翻译", command=self._clicked)
        self.menu.add_separator()
        self.menu.add_command(label="贴顶居中", command=self.reset_position)
        self.menu.add_command(label="关闭悬浮图标", command=self._closed_by_user)

    def _apply_ex_styles(self) -> None:
        """逐像素透明分层窗口 + 工具窗 + 不抢焦点。"""
        ex = _user32.GetWindowLongW(self._hwnd, _GWL_EXSTYLE)
        ex = (ex & ~_WS_EX_APPWINDOW) | _WS_EX_LAYERED | _WS_EX_TOOLWINDOW | _WS_EX_NOACTIVATE
        _user32.SetWindowLongW(self._hwnd, _GWL_EXSTYLE, ex)

    def _screen_size(self) -> tuple[int, int]:
        try:
            return int(self.top.winfo_screenwidth()), int(self.top.winfo_screenheight())
        except tk.TclError:
            return 1920, 1080

    def _clamp(self, x, y) -> tuple[int, int]:
        sw, sh = self._screen_size()
        x = max(0, min(int(x), max(0, sw - self.size)))
        y = max(0, min(int(y), max(0, sh - self.size)))
        return x, y

    def _default_pos(self) -> tuple[int, int]:
        sw, _sh = self._screen_size()
        return max(0, (sw - self.size) // 2), max(0, int(round(2 * self._scale)))

    def _place_initial(self, pos) -> None:
        x, y = self._default_pos()
        if isinstance(pos, (list, tuple)) and len(pos) == 2:
            try:
                x, y = int(pos[0]), int(pos[1])
            except (TypeError, ValueError):
                pass
        x, y = self._clamp(x, y)
        self._x, self._y = x, y

    def _set_pos(self, x, y, force_present: bool = False) -> bool:
        x, y = self._clamp(x, y)
        if (x, y) == (self._x, self._y) and not force_present:
            return False
        self._x, self._y = x, y
        if self._visible:
            self._present_surface(x, y)
        return True

    # ---------- 内部：逐像素透明绘制 ----------
    def _surface_bytes(self) -> bytes:
        data = self._surfaces.get(self.size)
        if data is None:
            data = _premultiplied_bgra(make_badge_image(self.size))
            self._surfaces[self.size] = data
        return data

    def _present_surface(self, x: int, y: int) -> bool:
        """把图标（主程序图标 + 透明背景）画到分层窗口并定位（x,y 为窗口左上角）。"""
        data = self._surface_bytes()
        w = h = self.size
        bmi = _BITMAPINFO()
        bmi.bmiHeader.biSize = ctypes.sizeof(_BITMAPINFOHEADER)
        bmi.bmiHeader.biWidth = w
        bmi.bmiHeader.biHeight = -h
        bmi.bmiHeader.biPlanes = 1
        bmi.bmiHeader.biBitCount = 32
        bmi.bmiHeader.biCompression = 0  # BI_RGB

        screen_dc = _user32.GetDC(0)
        mem_dc = _gdi32.CreateCompatibleDC(screen_dc)
        bits = ctypes.c_void_p()
        hbmp = _gdi32.CreateDIBSection(mem_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
        if not hbmp or not bits:
            if hbmp:
                _gdi32.DeleteObject(hbmp)
            if mem_dc:
                _gdi32.DeleteDC(mem_dc)
            if screen_dc:
                _user32.ReleaseDC(0, screen_dc)
            return False
        try:
            ctypes.memmove(bits, data, min(len(data), w * h * 4))
            old = _gdi32.SelectObject(mem_dc, hbmp)
            size = wintypes.SIZE(w, h)
            src = wintypes.POINT(0, 0)
            dst = wintypes.POINT(int(x), int(y))
            blend = _BLENDFUNCTION(_AC_SRC_OVER, 0, 255, _AC_SRC_ALPHA)
            ok = _user32.UpdateLayeredWindow(
                self._hwnd, screen_dc, ctypes.byref(dst), ctypes.byref(size),
                mem_dc, ctypes.byref(src), 0, ctypes.byref(blend), _ULW_ALPHA)
            _gdi32.SelectObject(mem_dc, old)
            return bool(ok)
        finally:
            _gdi32.DeleteObject(hbmp)
            _gdi32.DeleteDC(mem_dc)
            _user32.ReleaseDC(0, screen_dc)

    # ---------- 内部：鼠标事件 ----------
    def _on_press(self, e) -> None:
        self._press = (int(e.x_root), int(e.y_root))
        self._orig = (self._x, self._y)
        self._moved = False

    def _on_drag(self, e) -> None:
        if self._press is None:
            return
        dx = int(e.x_root) - self._press[0]
        dy = int(e.y_root) - self._press[1]
        if not self._moved and abs(dx) + abs(dy) < 4:
            return
        self._moved = True
        self._set_pos(self._orig[0] + dx, self._orig[1] + dy)

    def _on_release(self, _e) -> None:
        press = self._press
        self._press = None
        if press is None:
            return
        if not self._moved:
            self._clicked()
            return
        self._notify_moved()

    def _on_context(self, e) -> None:
        self._press = None
        try:
            self.menu.tk_popup(int(e.x_root), int(e.y_root))
        finally:
            try:
                self.menu.grab_release()
            except tk.TclError:
                pass

    def _clicked(self) -> None:
        if self._on_left_click is not None:
            try:
                self._on_left_click()
            except Exception:
                pass

    def _closed_by_user(self) -> None:
        if self._on_close is not None:
            try:
                self._on_close()
            except Exception:
                pass

    def _notify_moved(self) -> None:
        if self._on_moved is not None:
            try:
                self._on_moved(self._x, self._y)
            except Exception:
                pass
