# -*- coding: utf-8 -*-
r"""运行路径解析：源码运行取脚本目录，PyInstaller 打包运行取 exe 所在目录。

打包后目录结构：
  ScreenTranslate\
    ScreenTranslate.exe
    _internal\            PyInstaller 运行库（Python DLL、OpenVINO、RapidOCR 等）
    models\               识别 + 两档翻译模型
    assets\               app.ico / app_256.png
"""
from __future__ import annotations

import sys
from pathlib import Path


def is_frozen() -> bool:
    return bool(getattr(sys, "frozen", False))


def app_root() -> Path:
    """程序主目录：models、assets 等外部资源都在这里。"""
    if is_frozen():
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def resource_path(rel: str) -> Path:
    """查找资源文件：优先 exe/脚本目录，其次 PyInstaller 解包目录。"""
    p = app_root() / rel
    if p.exists():
        return p
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        q = Path(meipass) / rel
        if q.exists():
            return q
    return p
