# 模型下载与放置（模型版本 `models-v1.0.0`）

**无声翻译 SilentTranslate** 的程序包**不包含模型权重**。所有模型都放在程序目录下的 `models\` 里，按下面的表格逐个下载、解压到位即可。

> **使用关系（以程序版本为准：程序 → 模型）**
>
> | 程序版本 | 使用的模型版本 |
> |---|---|
> | **无声翻译 v1.0.0（SilentTranslate）** | **models-v1.0.0** |
>
> 模型不常更新：`models-v1.0.0` 只发布一次；后续程序版本如果模型没有变化，会在该程序版本的说明中注明使用的是 `models-v1.0.0`。

## 一览图

![模型下载与放置](docs/images/models-layout.png)

## 1. 从 GitHub Release 下载（4 个 zip，每个都要下载）

Release 页面：<https://github.com/oMMh6666/SilentTranslate/releases/tag/models-v1.0.0>

| 下载文件 | 大小（约） | 解压到（相对程序目录） | 内容 | 许可 |
|---|---:|---|---|---|
| `llama.zip` | 27 MB | `models\llama\` | llama.cpp 推理运行时（`llama-server.exe` 等，用于精翻模型） | MIT |
| `opus-mt-en-zh-int8.zip` | 68 MB | `models\opus-mt-en-zh-int8\` | 极速翻译：英 → 中（CTranslate2 int8） | Apache-2.0 |
| `opus-mt-zh-en-int8.zip` | 68 MB | `models\opus-mt-zh-en-int8\` | 极速翻译：中 → 英（CTranslate2 int8） | Apache-2.0 / CC-BY-4.0 |
| `rapidocr_small.zip` | 25 MB | `models\rapidocr_small\` | 中文 OCR 模型（PP-OCRv6 det / rec small） | Apache-2.0 |

**解压注意：不要多套一层目录。** 每个 zip 的根目录就是对应目录的内容：

```text
SilentTranslate\
├─ SilentTranslate.exe
├─ _internal\
└─ models\
   ├─ llama\                  ← 把 llama.zip 解压到这里（里面直接是 llama-server.exe 等）
   ├─ opus-mt-en-zh-int8\     ← 把 opus-mt-en-zh-int8.zip 解压到这里
   ├─ opus-mt-zh-en-int8\     ← 把 opus-mt-zh-en-int8.zip 解压到这里
   ├─ rapidocr_small\         ← 把 rapidocr_small.zip 解压到这里
   └─ hy\                     ← 精翻模型（见下一节，从官方仓库下载）
```

正确：`SilentTranslate\models\llama\llama-server.exe`
错误：`SilentTranslate\models\llama\llama\llama-server.exe`（多了一层 `llama`）——这样程序会找不到模型。

## 2. HY-MT1.5-1.8B 精翻模型（从腾讯官方仓库下载，不由本仓库分发）

精翻档（以及「智能」档处理长正文时）使用 **HY-MT1.5-1.8B（Q4_K_M）**。由于它的许可协议有地域和分发限制，本仓库的 Release **不重新分发该权重**，请直接从腾讯官方仓库下载：

- 官方仓库：<https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF>
- 需要下载的文件：`HY-MT1.5-1.8B-Q4_K_M.gguf`（约 1.08 GB）
- 放置位置：`SilentTranslate\models\hy\HY-MT1.5-1.8B-Q4_K_M.gguf`
- 校验 SHA-256：`4383ac0c3c8e476de98ff979c2a3f069f8c4fb385e7860cf2d28da896cc477c7`

下载前请先阅读官方仓库里的 `License.txt`（Tencent HY Community License Agreement）：

- 该协议**不适用于欧盟、英国和韩国**，授权范围限于协议定义的 Territory（全球排除上述地区）；
- 若你的产品/服务月活跃用户超过 1 亿，需另行向腾讯申请授权；
- 使用须遵守其 Acceptable Use Policy，分发时需遵守其署名与声明要求；
- 本仓库只提供下载指引，**不包含、不再分发** HY 模型权重。如果你所在地区不适用该协议，请不要下载或使用 HY 模型，仅使用极速档（Opus）即可，程序功能不受影响。

> 不下载 HY 模型时：程序仍可正常启动，极速档（Opus）可正常使用；「智能」档和精翻档会自动回退到 Opus。

## 3. 目录自检

全部放好后，`models\` 下应该能看到这些关键文件（其它附带文件不影响）：

```text
models\
├─ hy\HY-MT1.5-1.8B-Q4_K_M.gguf
├─ llama\llama-server.exe
├─ opus-mt-en-zh-int8\model.bin
├─ opus-mt-zh-en-int8\model.bin
└─ rapidocr_small\PP-OCRv6_det_small.onnx
```

## 4. 常见问题

- **启动后状态栏提示模型/引擎不可用**：先检查 `models` 是否放在 `SilentTranslate.exe` 同级目录，并确认没有多套一层文件夹。
- **只想用极速档（Opus）**：至少需要 `llama.zip` 之外的那 3 个 zip（`opus-mt-en-zh-int8.zip`、`opus-mt-zh-en-int8.zip`、`rapidocr_small.zip`）。`llama.zip` 仅在加载 HY 精翻模型时使用。
- **模型会更新吗**：很少。模型包独立版本化，当前为 `models-v1.0.0`；程序使用哪一版模型由程序版本的说明指定（当前 `无声翻译 v1.0.0（SilentTranslate）` 使用 `models-v1.0.0`）。如果模型更新会单独发布新的 `models-vX.Y.Z` release。

模型来源与许可见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)。
