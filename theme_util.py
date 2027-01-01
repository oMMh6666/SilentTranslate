# -*- coding: utf-8 -*-
"""界面深浅主题：读取 Windows 应用深浅色设置，并给 ttk / tk 控件提供两套配色。"""
from __future__ import annotations

import tkinter as tk
from tkinter import ttk
import winreg

PERSONALIZE_KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"


def detect_dark_theme() -> bool:
    """True = 系统当前为深色（App 模式）；读取失败按浅色处理。"""
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PERSONALIZE_KEY, 0, winreg.KEY_READ) as key:
            value, _kind = winreg.QueryValueEx(key, "AppsUseLightTheme")
            return int(value) == 0
    except Exception:
        return False


PALETTES = {
    "light": {
        "bg": "#f0f0f0",
        "fg": "#1a1a1a",
        "muted": "#666666",
        "status": "#1f4e79",
        "field_bg": "#ffffff",
        "src_bg": "#f7f8fa",
        "dst_bg": "#fbfcfd",
        "btn_bg": "#e6e6e6",
        "btn_hover": "#d9d9d9",
        "btn_pressed": "#c9c9c9",
        "btn_disabled_bg": "#ebebeb",
        "disabled_fg": "#9a9a9a",
        "border": "#b5b5b5",
        "accent": "#2f6fd0",
        "select_bg": "#3399ff",
        "select_fg": "#ffffff",
    },
    "dark": {
        "bg": "#1f2228",
        "fg": "#e8eaee",
        "muted": "#9aa2ae",
        "status": "#7cc4ff",
        "field_bg": "#2b3039",
        "src_bg": "#282c33",
        "dst_bg": "#23272e",
        "btn_bg": "#363c47",
        "btn_hover": "#434b59",
        "btn_pressed": "#2b3039",
        "btn_disabled_bg": "#292d35",
        "disabled_fg": "#6c7480",
        "border": "#4c5461",
        "accent": "#4c8bf5",
        "select_bg": "#3b82f6",
        "select_fg": "#ffffff",
    },
}

FONT_UI = ("Microsoft YaHei UI", 10)
FONT_TEXT = ("Microsoft YaHei UI", 11)


def palette(dark: bool) -> dict:
    return PALETTES["dark" if dark else "light"]


def apply_ttk_style(root: tk.Misc, style: ttk.Style, dark: bool) -> dict:
    """把 ttk 样式切成对应主题（统一用 clam 主题，颜色完全可控），返回配色字典。"""
    p = palette(dark)
    try:
        style.theme_use("clam")
    except tk.TclError:
        pass

    style.configure(".", background=p["bg"], foreground=p["fg"], fieldbackground=p["field_bg"],
                    bordercolor=p["border"], lightcolor=p["bg"], darkcolor=p["bg"],
                    troughcolor=p["field_bg"], focuscolor=p["accent"],
                    selectbackground=p["select_bg"], selectforeground=p["select_fg"])
    style.configure("TFrame", background=p["bg"])
    style.configure("TLabel", background=p["bg"], foreground=p["fg"], font=FONT_UI)

    style.configure("TLabelframe", background=p["bg"], foreground=p["fg"],
                    bordercolor=p["border"], lightcolor=p["bg"], darkcolor=p["bg"],
                    relief="solid", borderwidth=1)
    style.configure("TLabelframe.Label", background=p["bg"], foreground=p["fg"], font=FONT_UI)

    style.configure("TButton", background=p["btn_bg"], foreground=p["fg"],
                    bordercolor=p["border"], lightcolor=p["btn_bg"], darkcolor=p["btn_bg"],
                    focuscolor=p["btn_bg"], relief="flat", padding=(10, 4), font=FONT_UI)
    style.map("TButton",
              background=[("disabled", p["btn_disabled_bg"]), ("pressed", p["btn_pressed"]),
                          ("active", p["btn_hover"])],
              foreground=[("disabled", p["disabled_fg"])],
              lightcolor=[("pressed", p["btn_pressed"]), ("active", p["btn_hover"])],
              darkcolor=[("pressed", p["btn_pressed"]), ("active", p["btn_hover"])],
              bordercolor=[("focus", p["accent"]), ("active", p["accent"])])

    style.configure("TCheckbutton", background=p["bg"], foreground=p["fg"], focuscolor=p["bg"],
                    indicatorbackground=p["field_bg"], indicatorforeground=p["select_fg"],
                    indicatormargin=(1, 1, 5, 1), padding=2, font=FONT_UI)
    style.map("TCheckbutton",
              background=[("active", p["bg"])],
              foreground=[("disabled", p["disabled_fg"])],
              indicatorbackground=[("disabled", p["btn_disabled_bg"]),
                                   ("selected", p["accent"]), ("alternate", p["accent"]),
                                   ("pressed", p["btn_pressed"]),
                                   ("!selected", p["field_bg"])])

    style.configure("TCombobox", fieldbackground=p["field_bg"], background=p["btn_bg"],
                    foreground=p["fg"], arrowcolor=p["fg"], bordercolor=p["border"],
                    lightcolor=p["btn_bg"], darkcolor=p["btn_bg"], padding=(4, 2),
                    selectbackground=p["field_bg"], selectforeground=p["fg"], font=FONT_UI)
    style.map("TCombobox",
              fieldbackground=[("readonly", p["field_bg"]), ("disabled", p["bg"])],
              foreground=[("readonly", p["fg"]), ("disabled", p["disabled_fg"])],
              selectbackground=[("readonly", p["field_bg"])],
              selectforeground=[("readonly", p["fg"])],
              background=[("active", p["btn_hover"]), ("pressed", p["btn_pressed"])],
              arrowcolor=[("disabled", p["disabled_fg"])],
              bordercolor=[("focus", p["accent"]), ("active", p["accent"])])

    # 下拉列表（Tk Listbox，不受 ttk style 控制，走 option 数据库）
    root.option_add("*TCombobox*Listbox.background", p["field_bg"])
    root.option_add("*TCombobox*Listbox.foreground", p["fg"])
    root.option_add("*TCombobox*Listbox.selectBackground", p["select_bg"])
    root.option_add("*TCombobox*Listbox.selectForeground", p["select_fg"])
    root.option_add("*TCombobox*Listbox.font", FONT_UI)
    return p
