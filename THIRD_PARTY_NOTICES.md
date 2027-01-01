# 第三方组件与许可说明（Third-Party Notices）

本项目的**自身代码**以 [MIT License](LICENSE) 发布。
程序运行时会用到下列第三方模型与运行库，它们各自遵循原来的许可协议，本文件用于说明 SilentTranslate（无声翻译）所使用组件的来源、许可与分发方式。

> 说明：本项目与腾讯、Helsinki-NLP、RapidOCR、llama.cpp 等第三方均无关联，未获其赞助或背书；文中出现的名称仅用于说明模型来源。

## 1. 模型

| 模型 / 文件 | 用途 | 来源 | 许可 | 是否随本仓库 Release 分发 |
|---|---|---|---|---|
| **HY-MT1.5-1.8B（Q4_K_M GGUF）** | 「智能」档长正文 & 「HY-MT1.5 精翻」档 | 腾讯混元官方：<https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF> | **Tencent HY Community License Agreement**（非开源协议） | **否**，仅提供官方下载指引 |
| **Opus-MT en→zh（CTranslate2 int8）** | 「极速 Opus」档 英→中 | `Helsinki-NLP/opus-mt-en-zh`（Apache-2.0），CTranslate2 int8 转换版 | Apache-2.0 | 是：`models-v1.0.0` 的 `opus-mt-en-zh-int8.zip`（内含 `LICENSE`） |
| **Opus-MT zh→en（CTranslate2 int8）** | 「极速 Opus」档 中→英 | `Helsinki-NLP/opus-mt-zh-en`（Apache-2.0 / CC-BY-4.0 双许可），CTranslate2 int8 转换版 | Apache-2.0 / CC-BY-4.0（随包附带两份许可文本） | 是：`models-v1.0.0` 的 `opus-mt-zh-en-int8.zip` |
| **RapidOCR small（PP-OCRv6 det / rec，ONNX）** | 中文 OCR 与兜底识别 | RapidOCR：<https://github.com/RapidAI/RapidOCR>；底层模型来自 PaddleOCR：<https://github.com/PaddlePaddle/PaddleOCR> | Apache-2.0 | 是：`models-v1.0.0` 的 `rapidocr_small.zip`（内含 `LICENSE`、`NOTICE.txt`） |

各 zip 内均附带对应的许可文本与来源说明（`LICENSE` / `LICENSE-CC-BY-4.0.txt` / `NOTICE.txt`）；仓库 `licenses/` 目录保存了参考文本。

### 1.1 HY-MT1.5-1.8B（Tencent HY Community License）

- 官方许可全文：<https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF/blob/main/License.txt>（仓库内副本：[licenses/hy-License.txt](licenses/hy-License.txt)）
- 该协议**不适用于欧盟、英国和韩国**，授权范围限于协议定义的 Territory；
- 我们将权重留给官方仓库分发，**不在本仓库或 Release 中提供任何 HY 权重文件**。使用者应自行从腾讯官方仓库获取，并遵守 Tencent HY Community License 的全部条款（包括地域限制、Acceptable Use Policy、在相关产品/服务中披露实际提供方并声明与腾讯无关联等）。
- 官方要求的 Notice 文本（供参考）：
  > Tencent HY is licensed under the Tencent HY Community License Agreement, Copyright © 2025 Tencent. All Rights Reserved. The trademark rights of "Tencent HY" are owned by Tencent or its affiliate.
- 如果你所在地区不适用该协议，请不要下载或使用 HY 模型；程序在缺少 HY 模型时会自动回退到 Opus-MT。

### 1.2 Opus-MT（Helsinki-NLP）

- `Helsinki-NLP/opus-mt-en-zh`：<https://huggingface.co/Helsinki-NLP/opus-mt-en-zh>（Apache-2.0）
- `Helsinki-NLP/opus-mt-zh-en`：<https://huggingface.co/Helsinki-NLP/opus-mt-zh-en>（Apache-2.0 / CC-BY-4.0）
- 作者：Language Technology Research Group at the University of Helsinki（OPUS-MT 项目，Jörg Tiedemann 等）。
- 随包提供的是 CTranslate2 int8 转换版，仅做格式转换与 int8 量化，未改变模型结构；模型文件未做其它修改。

### 1.3 RapidOCR / PP-OCRv6

- RapidOCR：<https://github.com/RapidAI/RapidOCR>（Apache-2.0）
- PaddleOCR：<https://github.com/PaddlePaddle/PaddleOCR>（Apache-2.0）
- 随包提供的 `PP-OCRv6_det_small.onnx`、`PP-OCRv6_rec_small.onnx` 为 RapidOCR 发布的 ONNX 推理模型，原样打包，未做修改。

### 1.4 llama.cpp 运行时

- 项目：<https://github.com/ggml-org/llama.cpp>（MIT，Copyright (c) 2023-2026 The ggml authors）
- 随包提供的 `models/llama/` 为官方 Windows CPU 发行版运行时文件（移除与推理无关的示例程序压缩包），未修改二进制；`llama.zip` 内附 `LICENSE`。

## 2. 应用程序内打包的运行库

Windows 发行包（`SilentTranslate-v1.0.0-win64.zip` 中的 `_internal\`）由 PyInstaller 打包，包含以下组件（均为未修改的原始发行文件）：

| 组件 | 用途 | 许可 |
|---|---|---|
| OpenVINO™ Toolkit | RapidOCR 的 CPU 推理后端 | Apache-2.0 |
| CTranslate2 | Opus-MT 推理引擎 | MIT |
| SentencePiece | 分词 | Apache-2.0 |
| RapidOCR | OCR 管线 | Apache-2.0 |
| Pillow | 图像处理 | MIT-CMU / HPND |
| NumPy | 数值计算 | BSD-3-Clause |
| OpenCV (headless) | RapidOCR 图像预处理 | Apache-2.0 |
| pystray | 系统托盘图标 | LGPL-3.0 |
| Python Runtime | 解释器 | PSF License |
| winrt-* (PyWinRT) | Windows OCR API 绑定 | MIT |
| PyInstaller bootloader | 可执行文件引导 | GPLv2（含打包应用例外条款） |

各运行库的完整许可文本可从其官方仓库获取；本项目未修改上述库的源码或二进制。
如对某个组件的许可有疑问，请以对应上游仓库的许可文本为准。
