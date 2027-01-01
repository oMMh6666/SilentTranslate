# -*- coding: utf-8 -*-
"""无声翻译 SilentTranslate 打包脚本：PyInstaller onedir（exe + 目录），输出到 dist\\SilentTranslate。

用法（在项目根目录下，先激活虚拟环境并安装 requirements.txt）：
    python build_exe.py
    python build_exe.py --skip-pyi   # 只重做模型/VC 运行库拷贝

产物目录 dist\\SilentTranslate\\：
    SilentTranslate.exe    主程序（无控制台窗口）
    _internal\\                PyInstaller 运行库（OpenVINO + RapidOCR + CTranslate2 + WinRT 等）
    models\\                   rapidocr_small / opus-mt-en-zh-int8 / opus-mt-zh-en-int8 /
                              hy\\HY-MT1.5-1.8B-Q4_K_M.gguf / llama\\llama-server.exe（CPU 推理）
    assets\\                   app.ico / app_256.png
    README.md                 使用说明
"""
from __future__ import annotations

import argparse
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
NAME = "SilentTranslate"
DIST_ROOT = ROOT / "dist"
DIST = DIST_ROOT / NAME
BUILD = ROOT / "build"
SP = Path(sys.executable).resolve().parent.parent / "Lib" / "site-packages"
OPENVINO_LIBS = SP / "openvino" / "libs"

# 只带 CPU 推理需要的 OpenVINO 动态库（省掉 GPU / NPU 插件约 150MB）
OPENVINO_KEEP_DLLS = [
    "openvino.dll",
    "openvino_intel_cpu_plugin.dll",
    "openvino_ir_frontend.dll",
    "openvino_onnx_frontend.dll",
    "openvino_gguf_frontend.dll",      # openvino_genai.dll 直接依赖
    "openvino_c.dll",
    "openvino_auto_plugin.dll",
    "openvino_auto_batch_plugin.dll",
    "openvino_hetero_plugin.dll",
    "tbb12.dll",
    "tbbbind_2_5.dll",
    "tbbmalloc.dll",
    "tbbmalloc_proxy.dll",
]

# 随包携带的 VC++ 运行库（MSVC 2015-2022 x64 / VC Redist 14.x）
VC_RUNTIME_DLLS = [
    "msvcp140.dll",
    "msvcp140_1.dll",
    "msvcp140_2.dll",
    "msvcp140_codecvt_ids.dll",
    "vcruntime140.dll",
    "vcruntime140_1.dll",
    "vcruntime140_threads.dll",
    "concrt140.dll",
    "vcomp140.dll",
]

HIDDEN_IMPORTS = [
    # rapidocr 用 importlib 懒加载/动态选引擎，静态分析看不到
    "rapidocr.main",
    "rapidocr.utils.load_image",
    "rapidocr.utils.vis_res",
    "rapidocr.utils.download_models",
    "rapidocr.inference_engine.openvino",
    "rapidocr.inference_engine.openvino.main",
    "rapidocr.inference_engine.openvino.device_config",
    # 托盘（hook-pystray 会收集子模块，这里再显式加 win32 后端兜底）
    "pystray._win32",
    # CTranslate2 翻译 + WinRT OCR
    "ctranslate2",
    "sentencepiece",
    "winrt.windows.media.ocr",
    "winrt.windows.graphics.imaging",
    "winrt.windows.storage.streams",
    "winrt.windows.globalization",
    "winrt.windows.foundation",
    "winrt.windows.foundation.collections",
]

EXCLUDES = [
    "torch", "torchvision", "onnxruntime", "onnx", "tensorrt", "paddle", "paddlepaddle",
    "MNN", "mnn", "matplotlib", "scipy", "sklearn", "pandas", "IPython", "pytest",
    "transformers", "tensorflow", "jax", "sympy", "PyQt5", "PyQt6", "PySide6",
    "rapidocr.inference_engine.onnxruntime", "rapidocr.inference_engine.paddle",
    "rapidocr.inference_engine.pytorch", "rapidocr.inference_engine.tensorrt",
    "rapidocr.inference_engine.mnn",
]


def log(msg: str) -> None:
    print(f"[build {time.strftime('%H:%M:%S')}] {msg}", flush=True)


def run(cmd: list[str], **kw) -> None:
    log("run: " + " ".join(f'"{c}"' if " " in c else c for c in cmd[:6]) + (" ..." if len(cmd) > 6 else ""))
    subprocess.run(cmd, check=True, **kw)


def pyinstaller_args() -> list[str]:
    args = [
        sys.executable, "-m", "PyInstaller",
        "--noconfirm", "--clean", "--onedir", "--windowed", "--noupx",
        "--name", NAME,
        "--distpath", str(DIST_ROOT),
        "--workpath", str(BUILD / "work"),
        "--specpath", str(BUILD),
        "--icon", str(ROOT / "assets" / "app.ico"),
        "--paths", str(ROOT),
    ]
    # 资源：程序图标
    for name in ("app.ico", "app_256.png"):
        args += ["--add-data", f"{ROOT / 'assets' / name};assets"]
    # RapidOCR 运行时读取的配置/模型表（它按 __file__ 同目录找 config.yaml）
    for name in ("config.yaml", "default_models.yaml"):
        args += ["--add-data", f"{SP / 'rapidocr' / name};rapidocr"]
    # OpenVINO CPU 插件与前端（openvino 包按 __file__/libs 加载）
    for dll in OPENVINO_KEEP_DLLS:
        src = OPENVINO_LIBS / dll
        if not src.exists():
            raise FileNotFoundError(src)
        args += ["--add-binary", f"{src};openvino/libs"]
    args += ["--add-data", f"{OPENVINO_LIBS / 'cache.json'};openvino/libs"]
    # CTranslate2 原生库（CPU 推理只需 ctranslate2.dll + OpenMP 运行库；cudnn 是 GPU 用，不带）
    ct2_dir = SP / "ctranslate2"
    for dll in ("ctranslate2.dll", "libiomp5md.dll"):
        src = ct2_dir / dll
        if not src.exists():
            raise FileNotFoundError(src)
        args += ["--add-binary", f"{src};ctranslate2"]
    for mod in HIDDEN_IMPORTS:
        args += ["--hidden-import", mod]
    for mod in EXCLUDES:
        args += ["--exclude-module", mod]
    args.append(str(ROOT / "screen_translate.py"))
    return args


def copy_models() -> None:
    src = ROOT / "models"
    dst = DIST / "models"
    if dst.exists():
        shutil.rmtree(dst)
    log(f"复制模型 {src} -> {dst}（排除 .cache / __pycache__）...")
    # 用 shutil 而不是 robocopy：robocopy /MT 在捕获输出时偶尔会挂住不退出
    shutil.copytree(src, dst, ignore=shutil.ignore_patterns(".cache", "__pycache__"))


def copy_assets() -> None:
    dst = DIST / "assets"
    dst.mkdir(parents=True, exist_ok=True)
    for name in ("app.ico", "app_256.png"):
        shutil.copy2(ROOT / "assets" / name, dst / name)
    shutil.copy2(ROOT / "README.md", DIST / "README.md")
    hotkeys = ROOT / "hotkeys.json"
    if hotkeys.is_file():
        shutil.copy2(hotkeys, DIST / "hotkeys.json")


def copy_vc_runtime() -> None:
    """把 VC++ 运行库 DLL 放到 exe 同目录（app-local 部署，优先于系统目录）。"""
    sys32 = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32"
    base_py = Path(sys.base_prefix)
    copied = []
    for name in VC_RUNTIME_DLLS:
        src = None
        for cand in (sys32 / name, base_py / name):   # 优先系统里较新的 VC Redist 14.x
            if cand.exists():
                src = cand
                break
        if src is None:
            log(f"  [warn] 未找到 {name}")
            continue
        shutil.copy2(src, DIST / name)
        copied.append(f"{name} <- {src}")
    for c in copied:
        log("  VC runtime: " + c)
    # 同时确保 _internal 里也有（PyInstaller 自己也会放 vcruntime140.dll）
    internal = DIST / "_internal"
    if internal.is_dir():
        for name in VC_RUNTIME_DLLS:
            p = DIST / name
            if p.exists() and not (internal / name).exists():
                shutil.copy2(p, internal / name)


def dir_size_gb(path: Path) -> float:
    total = 0
    for p in path.rglob("*"):
        try:
            if p.is_file():
                total += p.stat().st_size
        except OSError:
            pass
    return total / (1024 ** 3)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-pyi", action="store_true", help="跳过 PyInstaller，只重新复制模型/资源/VC 运行库（沿用已有 dist）")
    args = ap.parse_args()

    t0 = time.perf_counter()
    log(f"ROOT={ROOT}")
    log(f"site-packages={SP}")
    saved_bytes = None
    saved_hotkeys = None
    if not args.skip_pyi:
        saved_config = DIST / "config.json"
        saved_bytes = saved_config.read_bytes() if saved_config.is_file() else None
        saved_hotkey_file = DIST / "hotkeys.json"
        saved_hotkeys = saved_hotkey_file.read_bytes() if saved_hotkey_file.is_file() else None
        if DIST.exists():
            log(f"删除旧产物 {DIST}（保留 config.json：{saved_bytes is not None}）")
            shutil.rmtree(DIST)
        cmd = pyinstaller_args()
        log("开始 PyInstaller 打包（onedir / windowed）...")
        subprocess.run(cmd, check=True, cwd=str(ROOT))
    if not (DIST / f"{NAME}.exe").exists():
        log(f"错误：未找到 {DIST / (NAME + '.exe')}")
        return 1
    copy_models()
    copy_assets()
    copy_vc_runtime()
    # 重建时保留用户目录里的配置（config.json / hotkeys.json 与 exe 同位置）
    if saved_bytes is not None and not (DIST / "config.json").exists():
        (DIST / "config.json").write_bytes(saved_bytes)
    if saved_hotkeys is not None:
        (DIST / "hotkeys.json").write_bytes(saved_hotkeys)
    log(f"完成：{DIST}（{dir_size_gb(DIST):.2f} GB），耗时 {time.perf_counter() - t0:.1f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
