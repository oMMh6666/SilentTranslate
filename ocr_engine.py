# -*- coding: utf-8 -*-
"""纯 CPU OCR 引擎（中英自动）。

两条路径：
  1) Windows 原生 OCR（英文快路径）：仅约 2–25ms，先打字幕式探测中文截图，英文截图直接走它；
  2) RapidOCR PP-OCRv6 small（OpenVINO CPU，检测限制 max 960）：中文截图与兜底，
     中文识别快且准（约 0.1–0.3s）；medium 模型更慢，不再使用。

版面重建：按行间距切块，把「被折行拆开的正文」重新拼回段落（中英文都处理），
再做少量纠错（0x 错误码、contact IT、英文月份日期、中文日期里的多余空格、图标伪行过滤）。
所有模型都在程序目录 models 下，显式本地路径加载，不联网。
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image

from app_paths import app_root

ROOT = app_root()
RAPID_MODEL_DIR = ROOT / "models" / "rapidocr_small"
DET_MODEL = RAPID_MODEL_DIR / "PP-OCRv6_det_small.onnx"
REC_MODEL = RAPID_MODEL_DIR / "PP-OCRv6_rec_small.onnx"

LANG_NAME = {"zh": "中文", "en": "英文"}
# RapidOCR 把图标/开关误识别成单字符的行（中英文界面里很常见）
ICON_GLYPHS = {"0", "O", "o", "×", "x", "X", "·", "•", "-", "—", "_", "|", "!"}

MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"
TERMINAL = re.compile(r"[.!?:;…。！？：；]['\"”’）)\]]*$")
HEX_FIX = re.compile(r"\b[Oo0]x(?=[0-9A-Fa-f]{4,}\b)")
IT_FIX1 = re.compile(r"(?i)\bcontact\s+['’`]?T\b")
IT_FIX2 = re.compile(r"(?i)\b['’`]T\s+support\b")
DATE_FIX = re.compile(rf"\b({MONTHS})\s+(\d)\s(\d)\s*,\s*(\d{{4}})\b")


@dataclass
class OcrLine:
    text: str
    top: float
    bottom: float
    left: float
    right: float
    height: float


@dataclass
class OcrResult:
    text: str
    lang: str                       # 自动判断的源语言："zh" / "en"
    elapsed: float                  # OCR 总耗时（含语种探测）
    engine: str                     # "WinOCR" / "RapidOCR"
    raw_text: str = ""
    lines: list[str] = field(default_factory=list)


def count_scripts(text: str) -> tuple[int, int]:
    cjk = sum(1 for ch in text if "\u4e00" <= ch <= "\u9fff")
    latin = sum(1 for ch in text if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
    return cjk, latin


def detect_language(text: str) -> str:
    """自动判断源语言：汉字占字母类字符 20% 以上视为中文，否则英文。"""
    cjk, latin = count_scripts(text or "")
    if cjk == 0:
        return "en"
    return "zh" if cjk / max(1, cjk + latin) >= 0.20 else "en"


def _extract_result_lines(result) -> tuple[list[OcrLine], list[str]]:
    lines: list[OcrLine] = []
    raw: list[str] = []
    for line in result.lines:
        text = line.text.strip()
        if not text or not line.words:
            continue
        raw.append(text)
        ys = [w.bounding_rect.y for w in line.words]
        hs = [w.bounding_rect.height for w in line.words]
        xs = [w.bounding_rect.x for w in line.words]
        xs2 = [w.bounding_rect.x + w.bounding_rect.width for w in line.words]
        top, bot = min(ys), max(y + h for y, h in zip(ys, hs))
        lines.append(OcrLine(text, top, bot, min(xs), max(xs2), bot - top))
    lines.sort(key=lambda l: (l.top, l.left))
    return lines, raw


def rebuild_text(lines: list[OcrLine], image_width: int) -> str:
    """按行间距切块，把被折行的正文拼回段落；标题/菜单/按钮行保持独立。"""
    if not lines:
        return ""
    heights = sorted(l.height for l in lines if l.height > 0)
    med_h = heights[len(heights) // 2] if heights else 16.0
    gap_thresh = max(8.0, 0.9 * med_h)

    blocks: list[list[OcrLine]] = [[lines[0]]]
    for prev, cur in zip(lines, lines[1:]):
        gap = cur.top - prev.bottom
        # 同一水平行上的并排按钮（右边缘回退）也切块，避免拼成一句
        if gap <= gap_thresh and not (abs(cur.top - prev.top) < 4 and cur.right < prev.left):
            blocks[-1].append(cur)
        else:
            blocks.append([cur])

    paragraphs: list[str] = []
    for block in blocks:
        cur_text = block[0].text
        block_right = max(l.right for l in block)
        tol = max(40.0, 0.05 * image_width)
        # 只有「前一行顶到右边缘」才认为下一行是折行续写（标题/说明行的右边缘通常远不到）
        right_margin = max(0.80 * image_width, block_right - tol)
        for prev, nxt in zip(block, block[1:]):
            first = nxt.text[0] if nxt.text else ""
            starts_cont = bool(first) and (
                first.islower() or first in ",.;:)]%"
                or "\u4e00" <= first <= "\u9fff"
                or first in "，。；：！？、）】》”’"
            )
            wrapped = (not TERMINAL.search(prev.text)) and (prev.right >= right_margin) and starts_cont
            if wrapped:
                last = prev.text[-1] if prev.text else ""
                first_ch = nxt.text[0] if nxt.text else ""
                cjk_join = ("\u4e00" <= last <= "\u9fff") or (last in "，。；：！？、）】》”’") \
                    or ("\u4e00" <= first_ch <= "\u9fff") or (first_ch in "，。；：！？、）】》”’")
                cur_text += ("" if cjk_join else " ") + nxt.text
            else:
                paragraphs.append(cur_text)
                cur_text = nxt.text
        paragraphs.append(cur_text)
    return "\n".join(paragraphs)


def clean_text(text: str) -> str:
    """轻度纠错：只修高置信度的常见 OCR 混淆，不做内容改写。"""
    text = HEX_FIX.sub("0x", text)
    text = IT_FIX1.sub("contact IT", text)
    text = IT_FIX2.sub("IT support", text)
    text = DATE_FIX.sub(lambda m: f"{m.group(1)} {m.group(2)}{m.group(3)}, {m.group(4)}", text)
    # 中文日期里 OCR 多出的空格：2027年1 月15日 -> 2027年1月15日
    text = re.sub(r"(?<=[0-9])\s+(?=[年月日])", "", text)
    text = re.sub(r"(?<=[年月日])\s+(?=\d)", "", text)
    # Windows OCR 把行首圈号 ①② 认成 O / @ / ©（如 “O No Reuse: ...”）：统一成项目符号，
    # 避免翻译模型把 O/@ 当正文一起译出；只匹配「行首符号 + 60 字内有冒号」的列表项行。
    text = re.sub(r"(?m)^[O@©]\s+(?=[^:\n]{0,60}[:：])", "• ", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    return text.strip()


def _make_software_bitmap(img: Image.Image):
    from winrt.windows.graphics.imaging import BitmapAlphaMode, BitmapPixelFormat, SoftwareBitmap
    from winrt.windows.storage.streams import DataWriter

    rgba = img.convert("RGBA")
    w, h = rgba.size
    writer = DataWriter()
    writer.write_bytes(rgba.tobytes("raw", "BGRA"))
    buf = writer.detach_buffer()
    return SoftwareBitmap.create_copy_from_buffer(buf, BitmapPixelFormat.BGRA8, w, h, BitmapAlphaMode.PREMULTIPLIED)


class WinOcrBackend:
    """Windows 原生 OCR（WinRT）。引擎在每次调用的协程里创建，线程安全（不跨线程共享）。"""

    def __init__(self) -> None:
        self.available = False
        self.has_zh = False
        self.error = ""

    def load(self) -> None:
        try:
            from winrt.windows.globalization import Language  # noqa: F401
            from winrt.windows.media.ocr import OcrEngine

            self.available = OcrEngine.try_create_from_language(Language("en-US")) is not None
            self.has_zh = OcrEngine.try_create_from_language(Language("zh-Hans-CN")) is not None
            if not self.available:
                # 退回用户配置语言
                self.available = OcrEngine.try_create_from_user_profile_languages() is not None
        except Exception as exc:
            self.available = False
            self.error = f"{type(exc).__name__}: {exc}"

    @staticmethod
    def _recognize_async(image: Image.Image, lang: str):
        async def go():
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine

            engine = OcrEngine.try_create_from_language(Language(lang))
            if engine is None:
                engine = OcrEngine.try_create_from_user_profile_languages()
            if engine is None:
                raise RuntimeError("Windows OCR 引擎不可用")
            bitmap = _make_software_bitmap(image)
            return await engine.recognize_async(bitmap)

        return asyncio.run(go())

    def probe_lang(self, image: Image.Image) -> tuple[str, str]:
        """用中文 OCR 引擎做语种探测：输出里汉字占比高 → 中文截图，否则英文截图。"""
        if not self.has_zh:
            return "en", ""
        try:
            result = self._recognize_async(image, "zh-Hans-CN")
            raw = "\n".join(l.text.strip() for l in result.lines if l.text.strip())
        except Exception:
            return "en", ""
        cjk, latin = count_scripts(raw)
        if cjk >= 2 and cjk / max(1, cjk + latin) >= 0.20:
            return "zh", raw
        return "en", raw

    def recognize(self, image: Image.Image, lang: str = "en-US") -> tuple[str, str, list[str]]:
        """返回 (版面重建+纠错后的文本, 原始行文本, 行列表)。"""
        result = self._recognize_async(image, lang)
        lines, raw = _extract_result_lines(result)
        text = clean_text(rebuild_text(lines, image.width))
        return text, "\n".join(raw), raw


class RapidOcrBackend:
    """RapidOCR PP-OCRv6 small + OpenVINO CPU（中文与兜底路径）。"""

    def __init__(self) -> None:
        self._engine = None
        self.error = ""
        self.load_time = 0.0

    def load(self) -> None:
        if self._engine is not None:
            return
        for path in (DET_MODEL, REC_MODEL):
            if not path.exists():
                raise FileNotFoundError(f"缺少 OCR 模型文件：{path}")
        from rapidocr import EngineType, RapidOCR
        from rapidocr.utils.typings import ModelType, OCRVersion

        params = {
            "Global.use_cls": False,
            "Global.log_level": "error",
            "Det.engine_type": EngineType.OPENVINO,
            "Rec.engine_type": EngineType.OPENVINO,
            "Det.ocr_version": OCRVersion.PPOCRV6,
            "Rec.ocr_version": OCRVersion.PPOCRV6,
            "Det.model_type": ModelType.SMALL,
            "Rec.model_type": ModelType.SMALL,
            "Det.model_path": str(DET_MODEL),
            "Rec.model_path": str(REC_MODEL),
            # 关键：默认 min/736 会把小截图放大到 736 再检测，白白慢 5–10 倍；
            # max/960 只限制超大图，小截图按原尺寸检测。
            "Det.limit_type": "max",
            "Det.limit_side_len": 960,
            "Rec.rec_batch_num": 1,
        }
        t0 = time.perf_counter()
        self._engine = RapidOCR(params=params)
        self.load_time = time.perf_counter() - t0

    def recognize(self, image: Image.Image) -> tuple[str, str, list[str]]:
        self.load()
        rgb = image.convert("RGB")
        arr = np.ascontiguousarray(np.asarray(rgb)[:, :, ::-1])
        result = self._engine(arr)
        txts = result.txts if result.txts is not None else []
        boxes = result.boxes if result.boxes is not None else []
        raw: list[str] = []
        lines: list[OcrLine] = []
        for txt, box in zip(txts, boxes):
            text = str(txt).strip()
            if not text:
                continue
            raw.append(text)
            xs = box[:, 0]
            ys = box[:, 1]
            left, right = float(xs.min()), float(xs.max())
            top, bot = float(ys.min()), float(ys.max())
            # 过滤图标/开关/关闭按钮被识别出来的单字符伪行
            if text in ICON_GLYPHS and (right - left) < 64:
                continue
            lines.append(OcrLine(text, top, bot, left, right, bot - top))
        lines.sort(key=lambda l: (l.top, l.left))
        text = clean_text(rebuild_text(lines, image.width))
        return text, "\n".join(raw), [l.text for l in lines]


class OcrEngine:
    """对外统一入口：自动判断中/英文并选最快且准确的 OCR 路径。"""

    def __init__(self) -> None:
        self.win = WinOcrBackend()
        self.rapid = RapidOcrBackend()
        self.loaded = False
        self.load_time = 0.0
        self._ensure_error = ""

    def load(self) -> float:
        if self.loaded:
            return self.load_time
        t0 = time.perf_counter()
        self.win.load()
        self.rapid.load()
        self.loaded = True
        self.load_time = time.perf_counter() - t0
        return self.load_time

    def recognize(self, image, probe_zh: bool = False) -> OcrResult:
        """识别 PIL 图片或图片路径，自动选路径并判断语种。

        策略（先快后准）：
          1. 先跑 WinOCR 英文引擎（毫秒级）；如果认出的是「像样的英文」（≥5 个英文词、≥20 个字母），
             直接采用——真实英文界面绝大多数走这里；
          2. 否则一律走 RapidOCR small：中文截图、短英文、无语言包兜底都能正确处理，
             最终语种由识别文本自动判断（汉字占比 ≥20% → 中文，否则英文）。
        """
        if not isinstance(image, Image.Image):
            image = Image.open(image).convert("RGB")
        self.load()
        t0 = time.perf_counter()
        engine = "RapidOCR"
        text_en, raw_en, lines_en = "", "", []
        if self.win.available:
            try:
                text_en, raw_en, lines_en = self.win.recognize(image, "en-US")
            except Exception:
                text_en = ""
            if self._looks_like_english(text_en):
                return OcrResult(text=text_en, lang="en", elapsed=time.perf_counter() - t0,
                                 engine="WinOCR", raw_text=raw_en, lines=lines_en)
        try:
            text, raw, lines = self.rapid.recognize(image)
        except Exception as exc:
            if text_en:
                return OcrResult(text=text_en, lang=detect_language(text_en), elapsed=time.perf_counter() - t0,
                                 engine="WinOCR", raw_text=raw_en, lines=lines_en)
            raise RuntimeError(f"OCR 失败：{type(exc).__name__}: {exc}") from exc
        if not self._has_meaningful_text(text) and text_en:
            # RapidOCR 没读出内容而 WinOCR 有少量文本（例如只有 "Wi-Fi" 这样的短词）
            text, raw, lines, engine = text_en, raw_en, lines_en, "WinOCR"
        lang = detect_language(text) if text else "en"
        return OcrResult(text=text, lang=lang, elapsed=time.perf_counter() - t0,
                         engine=engine, raw_text=raw, lines=lines)

    @staticmethod
    def _looks_like_english(text: str) -> bool:
        """判断 WinOCR 的结果像不像一段真实英文，避免把中文截图里误识别的几个英文词当正文。"""
        letters = sum(1 for ch in text if ("a" <= ch <= "z") or ("A" <= ch <= "Z"))
        words = re.findall(r"[A-Za-z]{2,}", text or "")
        return letters >= 20 and len(words) >= 5

    @staticmethod
    def _has_meaningful_text(text: str) -> bool:
        return sum(1 for ch in text if ch.isalnum()) >= 2
