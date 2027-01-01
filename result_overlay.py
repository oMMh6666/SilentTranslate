# -*- coding: utf-8 -*-
"""在位覆盖结果浮层。

流程：
  框选松手后，在原选区位置盖出一个与选区同大小的置顶卡片：
    - 识别/翻译过程中显示「翻译中... x.x 秒」（标题栏同步显示当前阶段）；
    - 完成后原地换成可选择的译文文本框（拖选文字、Ctrl+C / 右键复制、Ctrl+A 全选）；
    - Esc / 右上角 × / 右键菜单「关闭」退出浮层（退出后恢复主窗口）。
"""
from __future__ import annotations

import ctypes
import time
import tkinter as tk
import tkinter.font as tkfont
from typing import Callable, Optional

# 配色：深色卡片 / 浅色卡片（跟随系统深浅主题切换）
PALETTES = {
    "dark": {
        "bg": "#1e2228", "header_bg": "#2a3038", "border": "#4c8bf5", "fg": "#f2f4f8",
        "muted": "#aeb7c4", "select_bg": "#3b82f6", "select_fg": "#ffffff",
        "close_hover": "#ffffff", "scroll_bg": "#4a5260", "scroll_active": "#6b7686",
        "menu_bg": "#2a3038", "menu_fg": "#f2f4f8", "menu_active": "#3b82f6",
    },
    "light": {
        "bg": "#ffffff", "header_bg": "#eef1f5", "border": "#4c8bf5", "fg": "#1b1b1b",
        "muted": "#5b6674", "select_bg": "#3b82f6", "select_fg": "#ffffff",
        "close_hover": "#000000", "scroll_bg": "#c9ced6", "scroll_active": "#a9b1bc",
        "menu_bg": "#ffffff", "menu_fg": "#1b1b1b", "menu_active": "#dbeafe",
    },
}
# 兼容旧引用（默认深色）
BG = PALETTES["dark"]["bg"]
HEADER_BG = PALETTES["dark"]["header_bg"]
BORDER = PALETTES["dark"]["border"]
FG = PALETTES["dark"]["fg"]
MUTED = PALETTES["dark"]["muted"]
SELECT_BG = PALETTES["dark"]["select_bg"]

FONT_UI = ("Microsoft YaHei UI", 9)
FONT_HEADER = ("Microsoft YaHei UI", 8)
FONT_BIG = ("Microsoft YaHei UI", 13, "bold")
FONT_TEXT = ("Microsoft YaHei UI", 11)
HEADER_H = 19   # 顶部信息条高度（非重要信息，尽量压薄）


def _hide_from_taskbar(win: tk.Toplevel) -> None:
    """让无边框浮层不占用任务栏按钮。"""
    try:
        user32 = ctypes.windll.user32
        win.update_idletasks()
        hwnd = user32.GetParent(win.winfo_id()) or win.winfo_id()
        GWL_EXSTYLE = -20
        WS_EX_TOOLWINDOW = 0x00000080
        WS_EX_APPWINDOW = 0x00040000
        style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
        user32.SetWindowLongW(hwnd, GWL_EXSTYLE, (style & ~WS_EX_APPWINDOW) | WS_EX_TOOLWINDOW)
    except Exception:
        pass


class InplaceResultWindow:
    """盖在选区上的置顶结果卡片：翻译中计时 → 可选择的译文文本框。"""

    MIN_W = 260
    MIN_H = 96

    def __init__(self, root: tk.Misc, rect, on_closed: Optional[Callable[[], None]] = None,
                 dark: bool = True):
        self.root = root
        self.on_closed = on_closed
        self._closed = False
        self._loading = False
        self._timer_id = None
        self._t0 = 0.0
        self._header_text = ""
        self._dark = bool(dark)
        p = self._pal()
        self._p = p

        sw = int(root.winfo_screenwidth())
        sh = int(root.winfo_screenheight())
        self.sw, self.sh = sw, sh
        x1, y1, x2, y2 = rect
        x = max(0, min(int(x1), sw - 1))
        y = max(0, min(int(y1), sh - 1))
        w = max(self.MIN_W, int(x2 - x1))
        h = max(self.MIN_H, int(y2 - y1))
        w = max(160, min(w, sw - x))
        h = max(64, min(h, sh - y))
        self.x, self.y, self.w, self.h = x, y, w, h

        top = tk.Toplevel(root)
        self.top = top
        top.overrideredirect(True)
        top.configure(bg=p["border"])
        top.geometry(f"{w}x{h}+{x}+{y}")
        try:
            top.attributes("-topmost", True)
        except tk.TclError:
            pass

        container = tk.Frame(top, bg=p["bg"], bd=0, highlightthickness=0)
        container.pack(fill="both", expand=True, padx=2, pady=2)
        self._container = container

        # 标题栏：左侧阶段/完成信息，右侧关闭按钮（压薄，少占正文空间）
        header = tk.Frame(container, bg=p["header_bg"], height=HEADER_H)
        header.pack(fill="x")
        header.pack_propagate(False)
        self._header = header
        self.lbl_header = tk.Label(header, text="", bg=p["header_bg"], fg=p["muted"], font=FONT_HEADER,
                                   anchor="w", padx=6, pady=0)
        self.lbl_header.pack(side="left", fill="both", expand=True)
        self.lbl_close = tk.Label(header, text="×", bg=p["header_bg"], fg=p["muted"],
                                  font=("Microsoft YaHei UI", 10, "bold"), cursor="hand2", padx=8, pady=0)
        self.lbl_close.pack(side="right", fill="y")
        self.lbl_close.bind("<Button-1>", lambda _e: self.close())
        self.lbl_close.bind("<Enter>", lambda _e: self.lbl_close.configure(fg=self._pal()["close_hover"]))
        self.lbl_close.bind("<Leave>", lambda _e: self.lbl_close.configure(fg=self._pal()["muted"]))

        # 内容区：加载提示 / 结果文本框 二选一显示
        body = tk.Frame(container, bg=p["bg"])
        body.pack(fill="both", expand=True)
        self.body = body

        self.lbl_loading = tk.Label(body, text="翻译中... 0.0 秒", bg=p["bg"], fg=p["fg"], font=FONT_BIG,
                                    justify="center", wraplength=max(80, w - 32))

        self.text_frame = tk.Frame(body, bg=p["bg"])
        self.txt = tk.Text(
            self.text_frame, wrap="word", bg=p["bg"], fg=p["fg"], relief="flat", bd=0, highlightthickness=0,
            padx=10, pady=8, font=FONT_TEXT, insertwidth=2, insertbackground=p["fg"],
            selectbackground=p["select_bg"], selectforeground=p["select_fg"],
            inactiveselectbackground=p["select_bg"],
            exportselection=False, spacing1=2, spacing3=2, cursor="xterm",
        )
        self._drag_anchor = None      # 拖选锚点（Text 索引）
        self._dragging = False
        self.scroll = tk.Scrollbar(self.text_frame, orient="vertical", command=self.txt.yview,
                                   width=10, bg=p["scroll_bg"], troughcolor=p["header_bg"],
                                   activebackground=p["scroll_active"],
                                   relief="flat", bd=0, highlightthickness=0)
        self.txt.configure(yscrollcommand=self.scroll.set)
        self.txt.pack(side="left", fill="both", expand=True)

        # 只读但可像普通文本框一样用鼠标拖选/双击选词/三击选行：按键拦截编辑、鼠标自己处理选区
        self.txt.bind("<Key>", self._on_key)
        self.txt.bind("<ButtonPress-1>", self._on_mouse_down)
        self.txt.bind("<B1-Motion>", self._on_mouse_drag)
        self.txt.bind("<ButtonRelease-1>", self._on_mouse_up)
        self.txt.bind("<Double-Button-1>", self._on_double_click)
        self.txt.bind("<Triple-Button-1>", self._on_triple_click)
        self.txt.bind("<Motion>", self._on_mouse_hover)

        # 右键菜单
        self.menu = tk.Menu(self.top, tearoff=0, bg=p["menu_bg"], fg=p["menu_fg"],
                            activebackground=p["menu_active"], activeforeground=p["menu_fg"],
                            bd=0, relief="flat")
        self.menu.add_command(label="复制选中/全部  (Ctrl+C)", command=self._copy_selection)
        self.menu.add_command(label="全选  (Ctrl+A)", command=self._select_all)
        self.menu.add_separator()
        self.menu.add_command(label="关闭  (Esc)", command=self.close)
        self.txt.bind("<Button-3>", self._popup_menu)
        container.bind("<Button-3>", self._popup_menu)

        top.bind("<Escape>", lambda _e: self.close())
        top.bind("<Control-c>", lambda _e: self._copy_selection())
        top.bind("<Control-C>", lambda _e: self._copy_selection())
        top.bind("<Control-a>", lambda _e: self._select_all())
        top.bind("<Control-A>", lambda _e: self._select_all())
        top.bind("<Button-1>", self._focus_self, add="+")

        _hide_from_taskbar(top)
        try:
            top.focus_force()
        except tk.TclError:
            pass

    # ---------- 对外接口 ----------
    @property
    def closed(self) -> bool:
        return self._closed

    def _pal(self) -> dict:
        return PALETTES["dark" if self._dark else "light"]

    def apply_theme(self, dark: bool) -> None:
        """跟随系统深浅主题切换卡片配色（浮层开着时也能实时变）。"""
        self._dark = bool(dark)
        if self._closed:
            return
        p = self._pal()
        self._p = p
        try:
            self.top.configure(bg=p["border"])
            for w in (self._container, self.body, self.text_frame):
                w.configure(bg=p["bg"])
            self._header.configure(bg=p["header_bg"])
            self.lbl_header.configure(bg=p["header_bg"], fg=p["muted"])
            self.lbl_close.configure(bg=p["header_bg"], fg=p["muted"])
            self.lbl_loading.configure(bg=p["bg"], fg=p["fg"])
            self.txt.configure(bg=p["bg"], fg=p["fg"], insertbackground=p["fg"],
                               selectbackground=p["select_bg"], selectforeground=p["select_fg"],
                               inactiveselectbackground=p["select_bg"])
            self.scroll.configure(bg=p["scroll_bg"], troughcolor=p["header_bg"],
                                  activebackground=p["scroll_active"])
            self.menu.configure(bg=p["menu_bg"], fg=p["menu_fg"],
                                activebackground=p["menu_active"], activeforeground=p["menu_fg"])
        except tk.TclError:
            pass

    def begin_loading(self, phase: str = "正在识别文字…") -> None:
        """进入「翻译中... xx 秒」计时状态。"""
        if self._closed:
            return
        self._loading = True
        self._set_header(phase)
        self.text_frame.pack_forget()
        self.lbl_loading.configure(text="翻译中... 0.0 秒", font=FONT_BIG)
        self.lbl_loading.pack(fill="both", expand=True)
        self._t0 = time.perf_counter()
        self._tick()

    def set_phase(self, phase: str) -> None:
        """更新标题栏的阶段文案（不影响计时主文案）。"""
        if self._closed or not self._loading:
            return
        self._set_header(phase)

    def show_result(self, text: str, header: str = "") -> None:
        """完成：原地换成可选择的译文文本框。"""
        if self._closed:
            return
        self._stop_timer()
        self._set_header(header)
        self.lbl_loading.pack_forget()
        self.text_frame.pack(fill="both", expand=True)
        self.txt.delete("1.0", "end")
        self.txt.insert("1.0", text)
        self.txt.mark_set("insert", "1.0")
        self.txt.tag_remove("sel", "1.0", "end")
        self.top.update_idletasks()
        self._fit_height_and_scroll()
        try:
            self.top.lift()
            self.txt.focus_force()
        except tk.TclError:
            pass

    def show_message(self, title: str, header: str = "") -> None:
        """无文字/出错等提示状态（保持浮层，等用户关闭）。"""
        if self._closed:
            return
        self._stop_timer()
        self._set_header(header)
        self.text_frame.pack_forget()
        self.lbl_loading.configure(text=title, font=FONT_BIG)
        self.lbl_loading.pack(fill="both", expand=True)

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        self._stop_timer()
        try:
            self.top.destroy()
        except tk.TclError:
            pass
        if self.on_closed is not None:
            self.on_closed()

    # ---------- 内部 ----------
    def _set_header(self, text: str) -> None:
        self._header_text = text or ""
        self.lbl_header.configure(text=self._header_text)

    def _tick(self) -> None:
        if self._closed or not self._loading:
            return
        elapsed = time.perf_counter() - self._t0
        self.lbl_loading.configure(text=f"翻译中... {elapsed:.1f} 秒")
        self._timer_id = self.top.after(100, self._tick)

    def _stop_timer(self) -> None:
        self._loading = False
        if self._timer_id is not None:
            try:
                self.top.after_cancel(self._timer_id)
            except tk.TclError:
                pass
            self._timer_id = None

    def _on_key(self, event):
        # Ctrl+C 复制、Ctrl+A 全选
        if event.state & 0x4:
            key = event.keysym.lower()
            if key == "c":
                self._copy_selection()
                return "break"
            if key == "a":
                self._select_all()
                return "break"
            return "break"
        # 放行 Esc（交给顶层绑定关闭浮层）与纯导航键（移动光标/Shift 扩选，不修改内容）
        if event.keysym in ("Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next",
                            "Escape", "Shift_L", "Shift_R", "Control_L", "Control_R"):
            return None
        return "break"

    # ---------- 鼠标选择（模拟普通文本框的行为，不依赖窗口/控件是否持有键盘焦点） ----------
    def _index_at(self, x: int, y: int) -> str:
        """把鼠标坐标换算成 Text 索引，坐标越界时夹到控件边界内。"""
        w = max(1, self.txt.winfo_width())
        h = max(1, self.txt.winfo_height())
        cx = max(0, min(int(x), w - 1))
        cy = max(0, min(int(y), h - 1))
        return self.txt.index(f"@{cx},{cy}")

    def _set_sel(self, a: str, b: str, caret: str) -> None:
        """设置选区 a..b（自动排序）并把光标/插入点放到 caret 处。"""
        try:
            if self.txt.compare(a, ">", b):
                a, b = b, a
            self.txt.tag_remove("sel", "1.0", "end")
            if a != b:
                self.txt.tag_add("sel", a, b)
            self.txt.mark_set("insert", caret)
            self.txt.see(caret)
        except tk.TclError:
            pass

    def _on_mouse_hover(self, event):
        # 悬停在文本上时始终显示 I 形光标，像普通文本框一样提示可拖选
        if str(self.txt.cget("cursor")) != "xterm":
            self.txt.configure(cursor="xterm")

    def _on_mouse_down(self, event):
        try:
            self.txt.focus_force()
        except tk.TclError:
            pass
        idx = self._index_at(event.x, event.y)
        self._drag_anchor = idx
        self._dragging = True
        try:
            self.txt.tag_remove("sel", "1.0", "end")
            self.txt.mark_set("insert", idx)
        except tk.TclError:
            pass
        self.txt.configure(cursor="xterm")
        return "break"

    def _on_mouse_drag(self, event):
        if not self._dragging or self._drag_anchor is None:
            return "break"
        # 拖出文本框上下边界时自动滚动
        h = max(1, self.txt.winfo_height())
        w = max(1, self.txt.winfo_width())
        if event.y < 0:
            self.txt.yview_scroll(-1, "units")
        elif event.y >= h:
            self.txt.yview_scroll(1, "units")
        cx = max(0, min(int(event.x), w - 1))
        cy = max(0, min(int(event.y), h - 1))
        try:
            idx = self.txt.index(f"@{cx},{cy}")
        except tk.TclError:
            return "break"
        # 选区内文字：锚点不动，活动端跟随鼠标；插入点固定在锚点，松手时再放到终点
        a, b = self._drag_anchor, idx
        try:
            if self.txt.compare(a, ">", b):
                a, b = b, a
            self.txt.tag_remove("sel", "1.0", "end")
            if a != b:
                self.txt.tag_add("sel", a, b)
            self.txt.mark_set("insert", idx)
            self.txt.see(idx)
        except tk.TclError:
            pass
        return "break"

    def _on_mouse_up(self, event):
        if self._dragging and self._drag_anchor is not None:
            idx = self._index_at(event.x, event.y)
            self._set_sel(self._drag_anchor, idx, idx)
        self._dragging = False
        return "break"

    def _on_double_click(self, event):
        """双击选词（中英文均按 Tk 的词边界）。"""
        try:
            self.txt.focus_force()
            a = self.txt.index(f"@{max(0, event.x)},{max(0, event.y)} wordstart")
            b = self.txt.index(f"@{max(0, event.x)},{max(0, event.y)} wordend")
        except tk.TclError:
            return "break"
        if a == b:
            return "break"
        self._drag_anchor = a
        self._dragging = False
        self._set_sel(a, b, b)
        return "break"

    def _on_triple_click(self, event):
        """三击选中整行。"""
        try:
            self.txt.focus_force()
            y = max(0, min(event.y, max(1, self.txt.winfo_height()) - 1))
            x = max(0, min(event.x, max(1, self.txt.winfo_width()) - 1))
            a = self.txt.index(f"@{x},{y} linestart")
            b = self.txt.index(f"@{x},{y} lineend")
        except tk.TclError:
            return "break"
        self._drag_anchor = a
        self._dragging = False
        self._set_sel(a, b, b)
        return "break"

    def _select_all(self) -> None:
        if self._closed:
            return
        try:
            self.txt.tag_add("sel", "1.0", "end-1c")
            self.txt.mark_set("insert", "end-1c")
            self.txt.see("insert")
        except tk.TclError:
            pass

    def _copy_selection(self) -> None:
        if self._closed:
            return
        try:
            text = self.txt.get("sel.first", "sel.last")
        except tk.TclError:
            text = self.txt.get("1.0", "end-1c")
        if text:
            try:
                self.top.clipboard_clear()
                self.top.clipboard_append(text)
            except tk.TclError:
                pass
            base = getattr(self, "_header_text", "") or ""
            self.lbl_header.configure(text=(base + "  ·  已复制到剪贴板").strip())

    def _popup_menu(self, event):
        try:
            self.menu.tk_popup(event.x_root, event.y_root)
        finally:
            try:
                self.menu.grab_release()
            except tk.TclError:
                pass

    def _focus_self(self, _event=None) -> None:
        try:
            self.top.focus_force()
        except tk.TclError:
            pass

    def _fit_height_and_scroll(self) -> None:
        """文本框高度不够时向下扩展（不超出屏幕），仍放不下则显示滚动条。"""
        try:
            counts = self.txt.count("1.0", "end-1c", "displaylines")
            n_lines = int(counts[0]) if counts else 1
            line_h = tkfont.Font(root=self.top, font=FONT_TEXT).metrics("linespace")
            header_h = HEADER_H
            needed = header_h + n_lines * line_h + 16 + 12  # 16=文本框上下 pady, 12=余量
            if needed > self.h:
                new_h = max(self.h, min(needed, self.sh - self.y - 4))
                self.h = new_h
                self.top.geometry(f"{self.w}x{new_h}+{self.x}+{self.y}")
                self.top.update_idletasks()
            self.txt.yview_moveto(0.0)
            top_frac, bot_frac = self.txt.yview()
            if bot_frac < 0.999:
                self.scroll.pack(side="right", fill="y")
            else:
                self.scroll.pack_forget()
        except Exception:
            # 尺寸自适应失败不影响基本显示
            try:
                self.scroll.pack(side="right", fill="y")
            except Exception:
                pass
