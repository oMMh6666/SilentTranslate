# -*- coding: utf-8 -*-
"""系统托盘（pystray）：关闭主窗口后程序缩到托盘继续在后台工作。

托盘线程里只把动作放进回调（screen_translate 的 events 队列），由 UI 线程实际执行，
避免在托盘线程里直接操作 Tk 控件。
"""
from __future__ import annotations

import threading
from typing import Callable, Optional

from PIL import Image

try:
    import pystray
except Exception as _exc:  # pragma: no cover - 缺依赖时降级为无托盘
    pystray = None
    _IMPORT_ERROR = _exc
else:
    _IMPORT_ERROR = None


class TrayController:
    """把 pystray.Icon 放到独立线程里运行；菜单动作通过 on_action(kind) 回传。"""

    def __init__(self, title: str, image: Image.Image, on_action: Callable[[str], None],
                 show_text: str = "显示主窗口", select_text: str = "框选翻译  (Ctrl+Alt+D)",
                 clip_text: str = "翻译剪贴板", float_text: str = "显示桌面悬浮图标",
                 float_checked: Optional[Callable[[], bool]] = None, exit_text: str = "退出"):
        self.title = title
        self.image = image
        self.on_action = on_action
        self._texts = (show_text, select_text, clip_text, float_text, exit_text)
        self._float_checked = float_checked or (lambda: False)
        self.icon: Optional["pystray.Icon"] = None
        self._thread: Optional[threading.Thread] = None
        self._started = threading.Event()
        self._stopped = threading.Event()
        self.error: Optional[str] = None

    @property
    def available(self) -> bool:
        return self.icon is not None and not self._stopped.is_set()

    def start(self, timeout: float = 6.0) -> bool:
        """创建托盘图标并等待它就绪；失败返回 False，原因见 self.error。"""
        if pystray is None:
            self.error = f"pystray 不可用：{_IMPORT_ERROR}"
            return False
        if self.available:
            return True
        show_text, select_text, clip_text, float_text, exit_text = self._texts
        menu = pystray.Menu(
            pystray.MenuItem(show_text, lambda _icon, _item: self._emit("show"), default=True),
            pystray.MenuItem(select_text, lambda _icon, _item: self._emit("select")),
            pystray.MenuItem(clip_text, lambda _icon, _item: self._emit("clip")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(float_text, lambda _icon, _item: self._emit("toggle_float"),
                             checked=lambda _item: self._is_float_checked()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(exit_text, lambda _icon, _item: self._emit("exit")),
        )
        self._started.clear()
        self._stopped.clear()
        self.error = None
        icon = pystray.Icon("ScreenTranslate", self.image, self.title, menu)
        self.icon = icon

        def _setup(ic):
            try:
                ic.visible = True
            except Exception:
                pass
            self._started.set()

        def _run():
            try:
                icon.run(setup=_setup)
            except Exception as exc:  # 托盘线程异常不拖垮主程序
                self.error = f"{type(exc).__name__}: {exc}"
                self._started.set()
            finally:
                self._stopped.set()

        self._thread = threading.Thread(target=_run, name="ScreenTranslate-Tray", daemon=True)
        self._thread.start()
        ok = self._started.wait(timeout)
        if not ok:
            self.error = self.error or "托盘启动超时"
            return False
        if self.error:
            return False
        return True

    def _emit(self, kind: str) -> None:
        try:
            self.on_action(kind)
        except Exception:
            pass

    def _is_float_checked(self) -> bool:
        try:
            return bool(self._float_checked())
        except Exception:
            return False

    def refresh_menu(self) -> None:
        """菜单项勾选状态变化后重建原生菜单（UI 线程调用；失败静默忽略）。"""
        icon = self.icon
        if icon is None:
            return
        try:
            icon.update_menu()
        except Exception:
            pass

    def notify(self, message: str, title: Optional[str] = None) -> None:
        """在托盘图标上冒一个气泡提示（失败静默忽略）。"""
        if not self.available or self.icon is None:
            return
        try:
            self.icon.notify(message, title or self.title)
        except Exception:
            pass

    def stop(self, timeout: float = 3.0) -> None:
        icon = self.icon
        if icon is not None:
            try:
                icon.visible = False
            except Exception:
                pass
            try:
                icon.stop()
            except Exception:
                pass
        self.icon = None
        t = self._thread
        if t is not None and t.is_alive():
            t.join(timeout)
        self._thread = None
        self._stopped.set()
