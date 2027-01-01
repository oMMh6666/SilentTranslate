# -*- coding: utf-8 -*-
"""Windows 系统全局热键：RegisterHotKey + 消息循环线程。

用法：
    hk = GlobalHotkey(callback)
    hk.start(vk=0x44, modifiers=MOD_CONTROL | MOD_ALT)   # Ctrl+Alt+D
    ...
    hk.stop()

说明：
  - RegisterHotKey(hwnd=None) 把 WM_HOTKEY 投递到注册它的线程消息队列，
    所以必须在独立线程里 GetMessage 循环；回调也在该线程执行（回调里只做入队等轻量操作）。
  - 使用 MOD_NOREPEAT，按住不放不会连续重复触发。
"""
from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from typing import Callable, Optional

WM_HOTKEY = 0x0312
WM_QUIT = 0x0012

MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_WIN = 0x0008
MOD_NOREPEAT = 0x4000

# ---------- 快捷键文本解析（hotkeys.json 用） ----------
# 修饰键别名 -> (显示名, MOD_*)
_MODIFIER_ALIASES = {}
for _name, _mod, _aliases in (
    ("Ctrl", MOD_CONTROL, ("CTRL", "CONTROL")),
    ("Alt", MOD_ALT, ("ALT",)),
    ("Shift", MOD_SHIFT, ("SHIFT",)),
    ("Win", MOD_WIN, ("WIN", "WINDOWS", "META")),
):
    for _a in _aliases:
        _MODIFIER_ALIASES[_a] = (_name, _mod)

# 主键别名（统一大写） -> (显示名, VK)
_KEY_DEFS = []
for _ch in "ABCDEFGHIJKLMNOPQRSTUVWXYZ":
    _KEY_DEFS.append((_ch, _ch, ord(_ch)))
for _ch in "0123456789":
    _KEY_DEFS.append((_ch, _ch, ord(_ch)))
for _i in range(1, 25):
    _KEY_DEFS.append((f"F{_i}", f"F{_i}", 0x6F + _i))
_KEY_DEFS += [
    ("SPACE", "Space", 0x20),
    ("ENTER", "Enter", 0x0D), ("RETURN", "Enter", 0x0D),
    ("ESC", "Esc", 0x1B), ("ESCAPE", "Esc", 0x1B),
    ("TAB", "Tab", 0x09),
    ("BACKSPACE", "Backspace", 0x08),
    ("DELETE", "Delete", 0x2E), ("DEL", "Delete", 0x2E),
    ("INSERT", "Insert", 0x2D), ("INS", "Insert", 0x2D),
    ("HOME", "Home", 0x24), ("END", "End", 0x23),
    ("PAGEUP", "PageUp", 0x21), ("PGUP", "PageUp", 0x21),
    ("PAGEDOWN", "PageDown", 0x22), ("PGDN", "PageDown", 0x22),
    ("LEFT", "Left", 0x25), ("UP", "Up", 0x26),
    ("RIGHT", "Right", 0x27), ("DOWN", "Down", 0x28),
    ("`", "`", 0xC0), ("-", "-", 0xBD), ("=", "=", 0xBB),
    ("[", "[", 0xDB), ("]", "]", 0xDD), ("\\", "\\", 0xDC),
    (";", ";", 0xBA), ("'", "'", 0xDE),
    (",", ",", 0xBC), (".", ".", 0xBE), ("/", "/", 0xBF),
]
_KEY_ALIASES = {alias.upper(): (name, vk) for alias, name, vk in _KEY_DEFS}
_VK_DISPLAY = {}
for _alias, _name, _vk in _KEY_DEFS:
    _VK_DISPLAY.setdefault(_vk, _name)


def parse_hotkey(spec: str) -> tuple[int, int]:
    """把 "Ctrl+Alt+D" 解析成 (vk, modifiers)。格式不合法抛 ValueError。"""
    if not isinstance(spec, str) or not spec.strip():
        raise ValueError("快捷键不能为空")
    parts = [p.strip() for p in spec.split("+") if p.strip()]
    if len(parts) < 2:
        raise ValueError("至少需要一个修饰键（Ctrl/Alt/Shift/Win）加一个主键")
    *mod_parts, key_part = parts
    mods = 0
    for mp in mod_parts:
        item = _MODIFIER_ALIASES.get(mp.upper())
        if item is None:
            raise ValueError(f"不认识的修饰键：{mp}")
        mods |= item[1]
    item = _KEY_ALIASES.get(key_part.upper())
    if item is None:
        raise ValueError(f"不认识的按键：{key_part}")
    if mods == 0:
        raise ValueError("至少需要一个修饰键（Ctrl/Alt/Shift/Win）")
    return item[1], mods


def format_hotkey(vk: int, mods: int) -> str:
    """把 (vk, modifiers) 规范化为显示文本，如 Ctrl+Alt+D。"""
    names = []
    if mods & MOD_CONTROL:
        names.append("Ctrl")
    if mods & MOD_ALT:
        names.append("Alt")
    if mods & MOD_SHIFT:
        names.append("Shift")
    if mods & MOD_WIN:
        names.append("Win")
    names.append(_VK_DISPLAY.get(vk, f"0x{vk:02X}"))
    return "+".join(names)


class GlobalHotkey:
    """在一个守护线程里注册并监听系统级热键，触发时调用 callback()。"""

    _HOTKEY_ID = 1

    def __init__(self, callback: Callable[[], None]):
        self._callback = callback
        self._thread: Optional[threading.Thread] = None
        self._thread_id: int = 0
        self.ready = threading.Event()
        self.ok = False
        self.error_code = 0

    def start(self, vk: int, modifiers: int) -> None:
        if self._thread is not None:
            return
        self._thread = threading.Thread(target=self._run, args=(vk, modifiers),
                                        name="global-hotkey", daemon=True)
        self._thread.start()

    def wait_ready(self, timeout: float = 2.0) -> bool:
        """等待注册结果；返回 True 表示注册成功。"""
        self.ready.wait(timeout)
        return self.ok

    def _run(self, vk: int, modifiers: int) -> None:
        user32 = ctypes.WinDLL("user32", use_last_error=True)
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        self._thread_id = int(kernel32.GetCurrentThreadId())

        if not user32.RegisterHotKey(None, self._HOTKEY_ID, modifiers | MOD_NOREPEAT, vk):
            self.error_code = ctypes.get_last_error()
            self.ready.set()
            return

        self.ok = True
        self.ready.set()

        msg = wintypes.MSG()
        # GetMessage 返回 0 表示收到 WM_QUIT，-1 表示出错
        while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
            if msg.message == WM_HOTKEY and int(msg.wParam) == self._HOTKEY_ID:
                try:
                    self._callback()
                except Exception:
                    pass
        user32.UnregisterHotKey(None, self._HOTKEY_ID)

    def stop(self) -> None:
        """退出消息循环（同时会注销热键）。"""
        if self._thread_id:
            ctypes.windll.user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
            self._thread_id = 0
