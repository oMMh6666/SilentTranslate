# -*- coding: utf-8 -*-
"""无声翻译 SilentTranslate 翻译引擎（文档正文优先；纯 CPU 离线）。

默认「智能（文档精翻）」：
  - 长正文（非空白字符 ≥ 120，如邮件/文档 1–2 段）→ HY-MT1.5-1.8B（llama.cpp Q4_K_M）
    质量最高的专用翻译模型，约 4–7 秒/1–2 段；
  - 短文本（UI 提示、菜单、按钮等）→ Opus-MT int8（CTranslate2），约 0.1–0.3 秒。
另外两档：
  - 「HY-MT1.5 精翻」：一律走 HY-MT1.5；
  - 「极速 Opus」：一律走 Opus-MT。
自动方向：汉字占字母类字符 20% 以上 → 中→英，否则 英→中；界面下拉可手动覆盖目标语言。
LRU 缓存：OCR 文本 + 实际引擎 + 方向作为 key。
"""
from __future__ import annotations

import os
import re
import threading
import time
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

import hy_mt
from app_paths import app_root
from ocr_engine import detect_language

TranslationCancelled = hy_mt.TranslationCancelled

ROOT = app_root()
MODELS_ROOT = ROOT / "models"
OPUS_EN_ZH_DIR = MODELS_ROOT / "opus-mt-en-zh-int8"
OPUS_ZH_EN_DIR = MODELS_ROOT / "opus-mt-zh-en-int8"

LANG_NAME = {"zh": "中文", "en": "英文"}

DEFAULT_ENGINE = "smart"
ENGINES = {
    "smart": {"label": "智能（文档精翻）", "short": "智能", "kind": "auto"},
    "hy": {"label": "HY-MT1.5 精翻", "short": "HY-MT1.5", "kind": "hy"},
    "fast": {"label": "极速 Opus", "short": "Opus", "kind": "opus"},
}
ENGINE_LABELS = [item["label"] for item in ENGINES.values()]
LABEL_TO_ENGINE = {item["label"]: key for key, item in ENGINES.items()}

CACHE_MAX = 256
# 正文路由阈值：非空白字符数 ≥ 120 → 走 HY-MT1.5 精翻（约 1–2 段文档/邮件正文）
HY_DOC_MIN_CHARS = 120


def default_threads() -> int:
    env = os.environ.get("SCREENTRANSLATE_THREADS", "").strip()
    if env.isdigit():
        return max(1, min(16, int(env)))
    cores = os.cpu_count() or 4
    # Opus（CTranslate2）实测 6 线程较优（再多反而慢，还抢 UI 线程）
    return 6 if cores >= 8 else max(2, cores - 1)


def hy_threads() -> int:
    env = os.environ.get("SCREENTRANSLATE_HY_THREADS", "").strip()
    if env.isdigit():
        return max(1, min(16, int(env)))
    cores = os.cpu_count() or 4
    # HY-MT1.5（llama.cpp）实测 10 线程略快于 6 线程
    return min(10, max(4, cores))


def split_segments(text: str, src: str) -> list[str]:
    """按行切分，再按句末标点细分（中文不依赖空格）。"""
    segs: list[str] = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        if src == "zh":
            parts = [p.strip() for p in re.split(r"(?<=[。！？!?])|(?<=[.!?])\s+", line) if p.strip()]
        else:
            parts = [p.strip() for p in re.split(r"(?<=[.!?])\s+", line) if p.strip()]
        segs.extend(parts or [line])
    return segs


def polish_zh(text: str) -> str:
    """整理中文标点：去掉中文标点两侧多余空格，把中文后的半角标点换成全角。"""
    text = re.sub(r"[ \t]+([，。；：！？、])", r"\1", text)
    text = re.sub(r"([，。；：！？、])[ \t]+", r"\1", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*,\s*", "，", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*;\s*", "；", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*:\s*", "：", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*!\s*", "！", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\s*\?\s*", "？", text)
    text = re.sub(r"(?<=[\u4e00-\u9fff])\.(?=\s|$)", "。", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    return "\n".join(line.strip() for line in text.splitlines()).strip()


def polish_en(text: str) -> str:
    """整理英文标点：去掉标点前空格、折叠多余空格、行首字母大写、单独 i 大写。"""
    text = re.sub(r"[ \t]+([,.;:!?])", r"\1", text)
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"(?<=[\s(])i(?=[\s,.;:!?)])", "I", text)
    lines = []
    for line in text.splitlines():
        line = line.strip()
        if line and line[0].islower():
            line = line[0].upper() + line[1:]
        lines.append(line)
    return "\n".join(lines).strip()


class OpusTranslator:
    """Opus-MT en↔zh 双向 int8（CTranslate2）。load() 后常驻内存。"""

    def __init__(self, en_zh_dir: Path = OPUS_EN_ZH_DIR, zh_en_dir: Path = OPUS_ZH_EN_DIR,
                 threads: int | None = None):
        self.dirs = {"en2zh": Path(en_zh_dir), "zh2en": Path(zh_en_dir)}
        self.threads = threads or default_threads()
        self.models: dict = {}
        self.load_time = 0.0
        self._loaded = False
        self._lock = threading.Lock()

    def _load_one(self, model_dir: Path):
        import ctranslate2
        import sentencepiece as spm

        for name in ("model.bin", "source.spm", "target.spm", "shared_vocabulary.json"):
            if not (model_dir / name).exists():
                raise FileNotFoundError(f"缺少 Opus 模型文件：{model_dir / name}")
        tr = ctranslate2.Translator(str(model_dir), device="cpu", compute_type="int8",
                                    intra_threads=self.threads, inter_threads=1)
        src_sp = spm.SentencePieceProcessor(model_file=str(model_dir / "source.spm"))
        tgt_sp = spm.SentencePieceProcessor(model_file=str(model_dir / "target.spm"))
        vocab = set(__import__("json").loads((model_dir / "shared_vocabulary.json").read_text(encoding="utf-8")))
        return {"tr": tr, "src_sp": src_sp, "tgt_sp": tgt_sp, "vocab": vocab}

    def load(self) -> float:
        if self._loaded:
            return self.load_time
        t0 = time.perf_counter()
        self.models = {"en2zh": self._load_one(self.dirs["en2zh"]),
                       "zh2en": self._load_one(self.dirs["zh2en"])}
        self.load_time = time.perf_counter() - t0
        self._loaded = True
        # 预热两个方向，避免第一张截图吃首次调用延迟
        self.translate("Hello.", "en", "zh")
        self.translate("你好。", "zh", "en")
        return self.load_time

    def translate(self, text: str, src: str, tgt: str) -> tuple[str, float]:
        if not self._loaded:
            self.load()
        pack = self.models[f"{src}2{tgt}"]
        segs = split_segments(text, src)
        if not segs:
            return "", 0.0
        batch = []
        for seg in segs:
            pieces = pack["src_sp"].encode(seg, out_type=str)
            tokens = [p if p in pack["vocab"] else "<unk>" for p in pieces] + ["</s>"]
            if src == "en" and tgt == "zh":
                tokens = [">>cmn_Hans<<"] + tokens
            batch.append(tokens)
        t0 = time.perf_counter()
        with self._lock:
            results = pack["tr"].translate_batch(batch, beam_size=4, max_decoding_length=256)
        elapsed = time.perf_counter() - t0
        outs = []
        for r in results:
            pieces = [p for p in r.hypotheses[0]
                      if p not in ("</s>", "<pad>", "<unk>", ">>cmn_Hans<<", ">>eng<<")]
            outs.append(pack["tgt_sp"].decode_pieces(pieces).strip())
        out = "\n".join(outs)
        out = polish_zh(out) if tgt == "zh" else polish_en(out)
        return out, elapsed


class HyMtTranslator:
    """HY-MT1.5-1.8B（llama.cpp 子进程）：质量优先的文档正文引擎，首次使用懒加载。"""

    def __init__(self, model_path: Path | str | None = None, threads: int | None = None):
        self.model_path = Path(model_path) if model_path else hy_mt.DEFAULT_MODEL
        self.threads = threads or hy_threads()
        self.server: hy_mt.HyMtServer | None = None
        self.load_time = 0.0
        self.warmup_time = 0.0
        self._lock = threading.RLock()
        self.error = ""

    @property
    def ready(self) -> bool:
        return self.server is not None and self.server.proc is not None and self.server.proc.poll() is None

    def start(self, cancel_event: threading.Event | None = None) -> float:
        with self._lock:
            if self.ready:
                return self.load_time
            t0 = time.perf_counter()
            srv = hy_mt.HyMtServer(model_path=self.model_path, threads=self.threads)
            self.server = srv
            try:
                srv.start(cancel_event=cancel_event)
                if cancel_event is not None and cancel_event.is_set():
                    raise TranslationCancelled()
                self.load_time = time.perf_counter() - t0
                self._warmup_locked()
                return self.load_time
            except Exception:
                if self.server is srv:
                    self.server = None
                try:
                    srv.stop()
                except Exception:
                    pass
                raise

    def cancel(self) -> None:
        """中断正在进行的 HY 生成（线程安全，可由 UI 线程直接调用）。"""
        srv = self.server
        if srv is not None:
            try:
                srv.cancel_active()
            except Exception:
                pass

    def _warmup_locked(self) -> None:
        t0 = time.perf_counter()
        for text, src, tgt in (("Update available.", "en", "zh"), ("你好。", "zh", "en")):
            try:
                self.server.complete(hy_mt.build_prompt(text, src, tgt, "plain"), max_tokens=24)
            except Exception:
                pass
        self.warmup_time = time.perf_counter() - t0

    def warmup(self) -> float:
        with self._lock:
            if self.server is None:
                return self.start()
            self._warmup_locked()
            return self.warmup_time

    def translate(self, text: str, src: str, tgt: str,
                  cancel_event: threading.Event | None = None) -> tuple[str, float]:
        with self._lock:
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelled()
            if not self.ready:
                self.start(cancel_event=cancel_event)
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelled()
            prompt = hy_mt.build_prompt(text, src, tgt, "doc")
            try:
                raw, stats = self.server.complete(
                    prompt, max_tokens=max(256, min(1536, len(text) * 3)), temperature=0.0,
                    cancel_event=cancel_event)
            except Exception as exc:
                if cancel_event is not None and cancel_event.is_set():
                    raise TranslationCancelled() from exc
                raise
            out = self._clean(raw)
            out = polish_zh(out) if tgt == "zh" else polish_en(out)
            return out, stats["elapsed"]

    @staticmethod
    def _clean(text: str) -> str:
        text = (text or "").strip()
        # 去掉偶发的 Markdown 代码围栏/前缀
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text)
        return text.strip()

    def stop(self) -> None:
        with self._lock:
            if self.server is not None:
                self.server.stop()
                self.server = None


@dataclass
class TranslationResult:
    text: str
    src: str
    tgt: str
    elapsed: float
    cached: bool
    engine: str
    engine_used: str = ""        # 实际执行的引擎短标签：HY-MT1.5 / Opus
    passthrough: bool = False
    load_elapsed: float = 0.0


def should_use_hy(text: str) -> bool:
    """正文路由：非空白字符 ≥ 120（约 1–2 段文档/邮件正文）走 HY-MT1.5 精翻。"""
    compact = re.sub(r"\s+", "", text or "")
    return len(compact) >= HY_DOC_MIN_CHARS


class TranslatorManager:
    """引擎调度 + 自动方向 + 正文路由 + LRU 缓存。"""

    def __init__(self, en_zh_dir: Path = OPUS_EN_ZH_DIR, zh_en_dir: Path = OPUS_ZH_EN_DIR,
                 hy_model_path: Path | str | None = None, threads: int | None = None,
                 hy_threads_: int | None = None):
        self.opus = OpusTranslator(en_zh_dir, zh_en_dir, threads)
        self.hy: HyMtTranslator | None = None
        self._hy_model_path = Path(hy_model_path) if hy_model_path else None
        self._hy_threads = hy_threads_
        self.cache: "OrderedDict[tuple, str]" = OrderedDict()
        self.fast_load_time = 0.0
        self.hy_load_time = 0.0
        self.hy_error = ""
        self.cache_hits = 0
        self._cache_lock = threading.Lock()
        self._hy_start_lock = threading.Lock()

    def load_fast(self) -> float:
        self.fast_load_time = self.opus.load()
        return self.fast_load_time

    def start_hy(self, cancel_event: threading.Event | None = None) -> float:
        """加载并预热 HY-MT1.5（幂等、线程安全）；失败抛异常并把原因记到 hy_error。"""
        with self._hy_start_lock:
            if self.hy is None:
                self.hy = HyMtTranslator(self._hy_model_path, self._hy_threads)
            try:
                self.hy_load_time = self.hy.start(cancel_event=cancel_event)
                self.hy_error = ""
            except TranslationCancelled:
                raise
            except Exception as exc:
                self.hy_error = f"{type(exc).__name__}: {exc}"
                raise
            return self.hy_load_time

    def cancel_current(self) -> None:
        """中断当前 HY 生成（UI 线程调用；不等待工作线程锁）。"""
        hy = self.hy
        if hy is not None:
            hy.cancel()

    def hy_ready(self) -> bool:
        return self.hy is not None and self.hy.ready

    def route(self, text: str, engine: str) -> str:
        """把请求引擎解析为实际后端：'hy' 或 'fast'。"""
        if engine == "hy":
            return "hy"
        if engine == "fast":
            return "fast"
        # smart：正文走 HY，短 UI 文本走 Opus；HY 不可用/启动失败则回落 Opus
        if should_use_hy(text) and not self.hy_error:
            return "hy"
        return "fast"

    def translate(self, text: str, target: str | None = None, engine: str = DEFAULT_ENGINE,
                  cancel_event: threading.Event | None = None) -> TranslationResult:
        """target=None 自动判断方向；target='zh'/'en' 手动指定目标语言。
        cancel_event 置位表示调用方已中断本次请求：抛 TranslationCancelled（不回落、不写缓存）。
        """
        if cancel_event is not None and cancel_event.is_set():
            raise TranslationCancelled()
        text = (text or "").strip()
        engine = engine if engine in ENGINES else DEFAULT_ENGINE
        if not text:
            return TranslationResult("", "en", target or "zh", 0.0, False, ENGINES[engine]["short"],
                                     engine_used=ENGINES[engine]["short"])
        detected = detect_language(text)
        if target is None:
            src = detected
            tgt = "en" if src == "zh" else "zh"
        else:
            tgt = target
            src = detected
            if src == tgt:
                return TranslationResult(text, src, tgt, 0.0, False, ENGINES[engine]["short"],
                                         engine_used="—", passthrough=True)

        actual = self.route(text, engine)
        used_short = "HY-MT1.5" if actual == "hy" else "Opus"
        key = (actual, src, tgt, text)
        with self._cache_lock:
            if key in self.cache:
                self.cache.move_to_end(key)
                self.cache_hits += 1
                return TranslationResult(self.cache[key], src, tgt, 0.0, True, ENGINES[engine]["short"],
                                         engine_used=used_short)

        load_elapsed = 0.0
        if actual == "hy":
            if not self.hy_ready() and self.hy_error:
                # 之前启动失败：回落到 Opus，不让正文翻译彻底失败
                used_short = "Opus"
                out, elapsed = self.opus.translate(text, src, tgt)
            else:
                if not self.hy_ready():
                    t0 = time.perf_counter()
                    try:
                        self.start_hy(cancel_event=cancel_event)
                    except TranslationCancelled:
                        raise
                    except Exception:
                        if cancel_event is not None and cancel_event.is_set():
                            raise TranslationCancelled()
                        used_short = "Opus"
                        out, elapsed = self.opus.translate(text, src, tgt)
                        load_elapsed = time.perf_counter() - t0
                        return self._store(key, out, src, tgt, elapsed, engine, used_short, load_elapsed)
                    load_elapsed = time.perf_counter() - t0
                if cancel_event is not None and cancel_event.is_set():
                    raise TranslationCancelled()
                try:
                    out, elapsed = self.hy.translate(text, src, tgt, cancel_event=cancel_event)
                except TranslationCancelled:
                    raise
                except Exception as exc:
                    if cancel_event is not None and cancel_event.is_set():
                        raise TranslationCancelled() from exc
                    # HY 推理异常（进程被杀等）：回落到 Opus，保证有结果
                    out, elapsed = self.opus.translate(text, src, tgt)
                    used_short = "Opus"
        else:
            out, elapsed = self.opus.translate(text, src, tgt)
        if cancel_event is not None and cancel_event.is_set():
            raise TranslationCancelled()
        return self._store(key, out, src, tgt, elapsed, engine, used_short, load_elapsed)

    def _store(self, key, out, src, tgt, elapsed, engine, used_short, load_elapsed) -> TranslationResult:
        with self._cache_lock:
            self.cache[key] = out
            self.cache.move_to_end(key)
            while len(self.cache) > CACHE_MAX:
                self.cache.popitem(last=False)
        return TranslationResult(out, src, tgt, elapsed, False, ENGINES[engine]["short"],
                                 engine_used=used_short, load_elapsed=load_elapsed)

    def cached_preview(self, text: str, target: str | None) -> bool:
        """该文本是否已命中 HY 精翻缓存（命中则无需再出 Opus 预览）。"""
        text = (text or "").strip()
        if not text:
            return True
        detected = detect_language(text)
        tgt = target if target else ("en" if detected == "zh" else "zh")
        src = detected
        with self._cache_lock:
            return ("hy", src, tgt, text) in self.cache

    def close(self) -> None:
        if self.hy is not None:
            self.hy.stop()
