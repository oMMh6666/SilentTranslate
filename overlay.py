# -*- coding: utf-8 -*-
"""屏幕冻结框选遮罩。

压暗实现：
  旧版用 Tk Canvas 的 stipple="gray50" 黑色矩形当遮罩，Tk 的 stipple 是 50% 网点，
  整屏看上去是一层粗颗粒/麻点。
  新版把整屏截图逐像素乘以固定系数（DIM_FACTOR）生成平滑的暗色底图，选区内部再用
  Tk 原生 photo copy 从原始截图还原为原始亮度 —— 选区外是均匀变暗，没有颗粒；
  拖动时只拷贝受影响的矩形区域，更新开销与选区大小成正比，跟手不卡。
"""
from __future__ import annotations

import ctypes
import time
import tkinter as tk
from typing import Callable, Optional

from PIL import Image, ImageGrab, ImageTk

# 选区外压暗系数（0~1，越小越暗）。0.45 ≈ 压暗 55%，观感接近常见截图工具。
DIM_FACTOR = 0.45
# 选区边框
BORDER_COLOR = "#ff3b30"
BORDER_WIDTH = 2
# 选区尺寸标签配色
LABEL_FG = "#ffe066"
LABEL_BG = "#1b1b1b"
LABEL_FONT = ("Microsoft YaHei UI", 10, "bold")


def enable_dpi_awareness() -> None:
    """让 Tk 坐标与屏幕物理像素一致，避免 Windows 缩放导致框选偏移。"""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # PROCESS_PER_MONITOR_DPI_AWARE
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def primary_screen_size() -> tuple[int, int]:
    user32 = ctypes.windll.user32
    return int(user32.GetSystemMetrics(0)), int(user32.GetSystemMetrics(1))


def grab_primary_screen() -> Image.Image:
    """截取主显示器当前画面（RGB）。"""
    sw, sh = primary_screen_size()
    return ImageGrab.grab(bbox=(0, 0, sw, sh)).convert("RGB")


def dim_image(shot: Image.Image, factor: float = DIM_FACTOR) -> Image.Image:
    """平滑压暗：每个通道按固定系数相乘（LUT 一次性映射，无网点、无颗粒）。"""
    factor = max(0.0, min(1.0, float(factor)))
    lut = [round(v * factor) for v in range(256)]
    return shot.point(lut * len(shot.getbands()))


class RegionSelector:
    """冻结主屏画面并让用户拖拽框选，回调返回裁切后的原始亮度截图。"""

    def __init__(
        self,
        root: tk.Misc,
        on_selected: Callable[[Image.Image, tuple], None],
        on_cancelled: Optional[Callable[[], None]] = None,
        dim: float = DIM_FACTOR,
        keep_root_hidden: bool = False,
    ):
        self.root = root
        self.on_selected = on_selected
        self.on_cancelled = on_cancelled
        self.dim = dim
        # True：选完后不自动显示主窗口，由上层（如在位结果浮层）决定何时恢复主窗口
        self.keep_root_hidden = keep_root_hidden
        # 开启框选前主窗口是否本来就隐藏（在托盘里）：取消框选时保持原状，不把主窗口弹出来
        self._root_was_hidden = False
        self._overlay: Optional[tk.Toplevel] = None

    @property
    def active(self) -> bool:
        return self._overlay is not None

    # ---------- 打开遮罩 ----------
    def start(self) -> None:
        if self._overlay is not None:
            return
        root = self.root

        # 先把自己的窗口藏掉，等它真正从屏幕消失后再截屏，避免截到自己
        try:
            self._root_was_hidden = root.state() in ("withdrawn", "iconic")
        except tk.TclError:
            self._root_was_hidden = False
        root.withdraw()
        root.update_idletasks()
        time.sleep(0.18)
        try:
            shot = grab_primary_screen()
        except Exception:
            if not self._root_was_hidden:
                root.deiconify()
            raise

        sw, sh = shot.size
        overlay = tk.Toplevel(root)
        self._overlay = overlay
        overlay.overrideredirect(True)
        overlay.geometry(f"{sw}x{sh}+0+0")
        try:
            overlay.attributes("-topmost", True)
        except tk.TclError:
            pass

        canvas = tk.Canvas(overlay, width=sw, height=sh, bg="black",
                           highlightthickness=0, bd=0, cursor="crosshair")
        canvas.pack(fill="both", expand=True)

        # 三张 Tk 图像：原始亮图 / 平滑暗图 / 当前显示图（初始为全屏压暗）
        dark = dim_image(shot, self.dim)
        photo_bright = ImageTk.PhotoImage(shot, master=overlay)
        photo_dark = ImageTk.PhotoImage(dark, master=overlay)
        photo_display = ImageTk.PhotoImage(dark, master=overlay)
        overlay._photos = (photo_bright, photo_dark, photo_display)  # 防止被回收
        canvas.create_image(0, 0, image=photo_display, anchor="nw")

        border = canvas.create_rectangle(0, 0, 0, 0, outline=BORDER_COLOR,
                                         width=BORDER_WIDTH, state="hidden")
        label_bg = canvas.create_rectangle(0, 0, 0, 0, fill=LABEL_BG, outline="",
                                           state="hidden")
        label = canvas.create_text(0, 0, text="", anchor="nw", fill=LABEL_FG,
                                   font=LABEL_FONT, state="hidden")

        shown: dict = {"rect": None}           # 当前高亮为原始亮度的选区
        drag = {"x0": 0, "y0": 0, "down": False}
        tk_call = overlay.tk.call

        def clamp_rect(x0: int, y0: int, x1: int, y1: int):
            x0 = min(max(x0, 0), sw)
            y0 = min(max(y0, 0), sh)
            x1 = min(max(x1, 0), sw)
            y1 = min(max(y1, 0), sh)
            a, b, c, d = min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)
            if c - a < 1 or d - b < 1:
                return None
            return a, b, c, d

        def apply_rect(rect) -> None:
            """更新显示图：rect 内还原为原始亮度，其余保持平滑压暗。"""
            old = shown["rect"]
            if rect == old:
                return
            disp = str(photo_display)
            if old is not None:
                x1, y1, x2, y2 = old
                tk_call(disp, "copy", str(photo_dark), "-from", x1, y1, x2, y2, "-to", x1, y1)
            if rect is not None:
                x1, y1, x2, y2 = rect
                tk_call(disp, "copy", str(photo_bright), "-from", x1, y1, x2, y2, "-to", x1, y1)
            shown["rect"] = rect

        def draw_markers(rect) -> None:
            if rect is None:
                for item in (border, label_bg, label):
                    canvas.itemconfigure(item, state="hidden")
                return
            x1, y1, x2, y2 = rect
            canvas.coords(border, x1, y1, x2, y2)
            canvas.itemconfigure(border, state="normal")

            text = f"{x2 - x1} × {y2 - y1}"
            canvas.itemconfigure(label, text=text)
            # 标签放在选区上方；上方放不下就放到选区内部左上角
            lx = min(x1, sw - 110)
            ly = y1 - 28 if y1 >= 32 else y1 + 6
            canvas.coords(label, lx + 6, ly + 3)
            bx = canvas.bbox(label)
            if bx is not None:
                canvas.coords(label_bg, bx[0] - 6, bx[1] - 3, bx[2] + 6, bx[3] + 3)
            canvas.itemconfigure(label_bg, state="normal")
            canvas.itemconfigure(label, state="normal")

        def close(restore_root: bool = True) -> None:
            self._overlay = None
            try:
                overlay.destroy()
            except tk.TclError:
                pass
            if restore_root:
                root.deiconify()

        def cancel(_event=None) -> None:
            if self._overlay is None:
                return
            # 取消（Esc / 右键）：只在开启前主窗口本来就显示时才恢复，托盘隐藏态保持隐藏
            close(restore_root=not self._root_was_hidden)
            if self.on_cancelled is not None:
                self.on_cancelled()

        def on_press(e) -> None:
            drag["x0"], drag["y0"] = e.x, e.y
            drag["down"] = True

        def on_motion(e) -> None:
            if not drag["down"]:
                return
            rect = clamp_rect(drag["x0"], drag["y0"], e.x, e.y)
            apply_rect(rect)
            draw_markers(rect)

        def on_release(e) -> None:
            if not drag["down"]:
                return
            drag["down"] = False
            if self._overlay is None:
                return
            rect = clamp_rect(drag["x0"], drag["y0"], e.x, e.y)
            ok = rect is not None and (rect[2] - rect[0]) >= 8 and (rect[3] - rect[1]) >= 8
            # 有效选区：保持「选完先不显示主窗口」；无效/误点取消：同 Esc，托盘隐藏态不弹主窗口
            close(restore_root=(not self.keep_root_hidden) if ok else (not self._root_was_hidden))
            if not ok:
                if self.on_cancelled is not None:
                    self.on_cancelled()
                return
            self.on_selected(shot.crop(rect), rect)

        def translate_all(_event=None) -> None:
            """不框选，直接翻译整屏（Enter 触发）。"""
            if self._overlay is None:
                return
            close(restore_root=not self.keep_root_hidden)
            self.on_selected(shot, (0, 0, sw, sh))

        canvas.bind("<ButtonPress-1>", on_press)
        canvas.bind("<B1-Motion>", on_motion)
        canvas.bind("<ButtonRelease-1>", on_release)
        canvas.bind("<ButtonPress-3>", cancel)
        overlay.bind("<Escape>", cancel)
        overlay.bind("<Return>", translate_all)
        overlay.bind("<KP_Enter>", translate_all)
        overlay.focus_force()
        overlay.grab_set()
