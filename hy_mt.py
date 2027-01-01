# -*- coding: utf-8 -*-
"""HY-MT1.5-1.8B 本地客户端（llama.cpp llama-server 子进程 + HTTP）。

纯 CPU、完全离线：程序目录 models/llama/llama-server.exe + models/hy/HY-MT1.5-1.8B-*.gguf。
只做机器翻译，不需要思考；对外暴露 start()/stop()/translate(text, src, tgt)。
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path

from app_paths import app_root

ROOT = app_root()
LLAMA_DIR = ROOT / "models" / "llama"
HY_DIR = ROOT / "models" / "hy"
DEFAULT_MODEL = HY_DIR / "HY-MT1.5-1.8B-Q4_K_M.gguf"


class TranslationCancelled(Exception):
    """当前翻译被用户主动中断（抢占/取消），调用方应静默丢弃，不要回落到其他引擎。"""


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class HyMtServer:
    def __init__(self, model_path: Path | str | None = None, llama_dir: Path | str | None = None,
                 threads: int | None = None, ctx: int = 4096, port: int | None = None,
                 startup_timeout: float = 240.0):
        self.model_path = Path(model_path) if model_path else DEFAULT_MODEL
        self.llama_dir = Path(llama_dir) if llama_dir else LLAMA_DIR
        self.server_exe = self.llama_dir / "llama-server.exe"
        cores = os.cpu_count() or 4
        self.threads = threads or min(10, max(4, cores))
        self.ctx = ctx
        self.port = port or _free_port()
        self.startup_timeout = startup_timeout
        self.proc: subprocess.Popen | None = None
        self.load_time = 0.0
        self._stderr_path = None
        self.error = ""
        self._active_lock = threading.Lock()
        self._active_conn: http.client.HTTPConnection | None = None

    @property
    def base(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def start(self, timeout: float | None = None,
              cancel_event: threading.Event | None = None) -> float:
        if self.proc is not None and self.proc.poll() is None:
            return self.load_time
        if not self.server_exe.exists():
            raise FileNotFoundError(f"找不到 llama-server：{self.server_exe}")
        if not self.model_path.exists():
            raise FileNotFoundError(f"找不到 HY-MT 模型：{self.model_path}")
        t0 = time.perf_counter()
        cmd = [
            str(self.server_exe),
            "-m", str(self.model_path),
            "--host", "127.0.0.1",
            "--port", str(self.port),
            "-c", str(self.ctx),
            "-t", str(self.threads),
            "-np", "1",
            "--no-webui",
        ]
        flags = 0
        if sys.platform == "win32":
            flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        env = os.environ.copy()
        # 避免服务器日志刷屏/写入当前目录
        self._stderr_path = Path(os.environ.get("TEMP", ".")) / f"hy_mt_server_{self.port}.log"
        self._logf = open(self._stderr_path, "wb")
        self.proc = subprocess.Popen(cmd, stdout=self._logf, stderr=subprocess.STDOUT,
                                     creationflags=flags, cwd=str(self.llama_dir), env=env)
        deadline = time.perf_counter() + (timeout or self.startup_timeout)
        while time.perf_counter() < deadline:
            if cancel_event is not None and cancel_event.is_set():
                self.stop()
                raise TranslationCancelled()
            if self.proc.poll() is not None:
                tail = self._read_log_tail()
                raise RuntimeError(f"llama-server 启动失败（exit={self.proc.returncode}）：{tail}")
            try:
                with urllib.request.urlopen(self.base + "/health", timeout=2) as r:
                    if r.status == 200:
                        self.load_time = time.perf_counter() - t0
                        return self.load_time
            except Exception:
                pass
            time.sleep(0.15)
        raise TimeoutError(f"llama-server 启动超时（{self.startup_timeout:.0f}s）")

    def _read_log_tail(self, n: int = 600) -> str:
        try:
            if self._stderr_path and self._stderr_path.exists():
                data = self._stderr_path.read_bytes()[-n:]
                return data.decode("utf-8", "replace")
        except Exception:
            pass
        return ""

    def stop(self) -> None:
        p = self.proc
        self.proc = None
        if p is not None and p.poll() is None:
            try:
                p.terminate()
                p.wait(timeout=5)
            except Exception:
                try:
                    p.kill()
                except Exception:
                    pass
        try:
            if getattr(self, "_logf", None):
                self._logf.close()
        except Exception:
            pass

    # ---------------- 翻译接口 ----------------

    def cancel_active(self) -> None:
        """立即中断当前生成中的请求（关闭客户端连接；llama-server 检测断连后会停止生成）。"""
        with self._active_lock:
            conn = self._active_conn
        if conn is not None:
            try:
                if conn.sock is not None:
                    conn.sock.shutdown(socket.SHUT_RDWR)
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass

    def complete(self, prompt: str, max_tokens: int = 1024, temperature: float = 0.0,
                 top_p: float = 0.6, top_k: int = 20, repeat_penalty: float = 1.05,
                 timeout: float = 300.0,
                 cancel_event: threading.Event | None = None) -> tuple[str, dict]:
        """走 /v1/chat/completions（SSE 流式读取，支持 cancel_event 中断），返回 (文本, 时间统计)。

        流式读取为了在中断时能即时关闭连接、让 llama-server 立刻停止生成（实测 1 秒内让出 CPU）。
        """
        if cancel_event is not None and cancel_event.is_set():
            raise TranslationCancelled()
        payload = {
            "messages": [{"role": "user", "content": prompt}],
            "temperature": temperature,
            "top_p": top_p,
            "top_k": top_k,
            "repeat_penalty": repeat_penalty,
            "max_tokens": max_tokens,
            "stream": True,
            "cache_prompt": False,
        }
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        t0 = time.perf_counter()
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=timeout)
        with self._active_lock:
            self._active_conn = conn
        resp = None
        parts: list[str] = []
        usage = None
        timings = None
        try:
            conn.request("POST", "/v1/chat/completions", body=data,
                         headers={"Content-Type": "application/json"})
            resp = conn.getresponse()
            if resp.status != 200:
                detail = resp.read(600).decode("utf-8", "replace")
                raise RuntimeError(f"llama-server HTTP {resp.status}: {detail}")
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise TranslationCancelled()
                line = resp.readline()
                if not line:
                    break
                s = line.strip()
                if not s.startswith(b"data:"):
                    continue
                raw = s[5:].strip()
                if raw == b"[DONE]":
                    break
                try:
                    obj = json.loads(raw.decode("utf-8"))
                except Exception:
                    continue
                if not isinstance(obj, dict):
                    continue
                if obj.get("usage"):
                    usage = obj["usage"]
                if obj.get("timings"):
                    timings = obj["timings"]
                choice = (obj.get("choices") or [{}])[0]
                delta = choice.get("delta") or {}
                piece = delta.get("content")
                if piece:
                    parts.append(piece)
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelled()
        except Exception as exc:
            if cancel_event is not None and cancel_event.is_set():
                raise TranslationCancelled() from exc
            raise
        finally:
            with self._active_lock:
                if self._active_conn is conn:
                    self._active_conn = None
            try:
                if resp is not None:
                    resp.close()
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass
        elapsed = time.perf_counter() - t0
        text = "".join(parts).strip()
        stats = {
            "elapsed": elapsed,
            "prompt_tokens": (usage or {}).get("prompt_tokens"),
            "completion_tokens": (usage or {}).get("completion_tokens"),
            "timings": timings,
        }
        return text, stats


def build_prompt(text: str, src: str, tgt: str, style: str = "doc") -> str:
    """按 HY-MT1.5 官方模板构造 prompt。

    style="doc"：正文场景，明确要求保留段落/列表结构与编号（实测用）；
    style="plain"：官方最简模板。
    """
    text = text.strip()
    if tgt == "zh":
        if style == "plain":
            return f"将以下文本翻译为中文，注意只需要输出翻译后的结果，不要额外解释：\n\n{text}"
        return ("将以下文本翻译为中文，注意只需要输出翻译后的结果，不要额外解释。"
                "请保留原文的段落换行、编号和列表结构：\n\n" + text)
    if style == "plain":
        return ("Translate the following segment into English, without additional explanation.\n\n" + text)
    return ("Translate the following segment into English, without additional explanation. "
            "Keep the paragraph breaks, numbering and list structure of the source text:\n\n" + text)


if __name__ == "__main__":
    srv = HyMtServer()
    print("starting ...")
    print("load", round(srv.start(), 2), "s")
    try:
        sample = ("Recently, vulnerabilities and misconfigurations in VPN devices have become the primary "
                  "targets for cyberattacks, including ransomware. In the unfortunate event of a network "
                  "intrusion, there is a severe risk of catastrophic damage to the entire internal network.")
        for style in ("plain", "doc"):
            out, st = srv.complete(build_prompt(sample, "en", "zh", style), max_tokens=512)
            print(f"\n[{style}] {st['elapsed']*1000:.0f}ms toks={st['completion_tokens']} tps="
                  f"{(st.get('timings') or {}).get('predicted_per_second')}\n{out}")
        out, st = srv.complete(build_prompt("近期，VPN 设备的漏洞和配置错误已成为网络攻击的主要目标。", "zh", "en", "doc"))
        print(f"\n[zh2en] {st['elapsed']*1000:.0f}ms\n{out}")
    finally:
        srv.stop()
