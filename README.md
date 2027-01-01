<div align="center">

<img src="assets/app_256.png" width="112" alt="SilentTranslate icon">

# SilentTranslate

**免费 · 离线 · 纯 CPU 的 Windows 屏幕翻译**

截图即译，剪贴板即译 —— 把「看英文」和「写英文」两件小事做到顺手

<sub>Windows 10 / 11 x64 · 无需显卡 · 不联网 · 不上传任何截图或文本</sub>

</div>

---

## 为什么是无声翻译 SilentTranslate

市面上的翻译工具大多在「做加法」：划词、取词、悬浮窗、AI 助手、会员、联网大模型……但对绝大多数国内办公场景来说，真正高频的只有两件事：

1. **看到一段英文资料**（邮件、文档、网页、报错）——框一下，马上出中文；
2. **写一封英文邮件**——先用中文把意思写顺，复制一下，按个快捷键，英文直接出现在输入框里。

所以无声翻译（SilentTranslate）的定位是**做减法**：只做这两个功能，把它们做到又快又顺手，剩下的全部砍掉。

### 技术上：免费、离线、本地纯 CPU

- **完全免费开源**（MIT）：无账号、无会员、无额度、无云端调用；
- **完全离线、本地推理**：截图、OCR、翻译全部在本机完成，不发送任何截图或文本，断网可用；
- **不需要独立显卡**：纯 CPU 即可运行（OpenVINO + CTranslate2 + llama.cpp），普通办公电脑就能跑；
- **高效**：短文本（界面、菜单、短句）通常 **0.1–0.3 秒**出结果；长正文（1–2 段文档/邮件）约 **2–7 秒**，并且**先出速览、再自动替换为精翻结果**；
- **质量与速度的平衡**：默认「智能」档按文本长度自动路由——短文本走轻量极速模型，长正文走 1.8B 专用翻译模型；也可手动切到「极速 Opus」或「HY-MT1.5 精翻」。

### 功能上：只保留两个核心功能

- **截图翻译**：`Ctrl+Alt+D` 或点桌面顶部的悬浮图标 → 框选屏幕区域 → 译文原位覆盖显示；
- **剪贴板翻译**：`Ctrl+C` 复制中文 → 按 `Ctrl+Alt+F` → 鼠标旁显示进度 → 完成后自动把英文粘贴回原输入框（写英文邮件的杀手锏）。

> 一句话：**这个软件只干两件事，但这两件事覆盖了绝大多数国内用户的办公翻译需求。**

## 演示

### 截图翻译

按 `Ctrl+Alt+D`（或左键单击桌面悬浮图标），拖拽框选要翻译的区域，松开后原位置直接出现译文卡片，可拖选复制。

![截图翻译演示](docs/images/screenshot-translate.png)

### 剪贴板翻译（写邮件）

中文写完 → `Ctrl+C` → `Ctrl+Alt+F` → 英文直接替换到光标处。全程不切换窗口、不打开翻译网站。

![剪贴板翻译演示](docs/images/clipboard-flow.png)

### 主界面

界面极其简单：两个功能按钮、引擎与方向选择、复制译文、两个开关（桌面悬浮图标 / 开机自启），以及底部说明。没有设置页、没有登录、没有弹窗广告。

![主界面](docs/images/main-window.png)

## 下载与安装

程序与模型**分开两个 Release 发布**。请先下载程序，再按对应关系下载模型。

| 发布物 | 版本 | 链接 |
|---|---|---|
| 主程序 | `v1.0.0` | <https://github.com/oMMh6666/SilentTranslate/releases/tag/v1.0.0> |
| 模型包 | `models-v1.0.0` | <https://github.com/oMMh6666/SilentTranslate/releases/tag/models-v1.0.0> |

> **本程序版本使用模型：`无声翻译 v1.0.0（SilentTranslate）` → 模型 `models-v1.0.0`。**
> 版本关系以程序为准（程序 → 模型）：模型不常更新，`models-v1.0.0` 只发布一次；后续程序版本继续使用它时，会在该程序版本的 Release 说明中写明所使用的模型版本。

### 第 1 步：下载主程序

在 [v1.0.0 Release](https://github.com/oMMh6666/SilentTranslate/releases/tag/v1.0.0) 下载：

- `SilentTranslate-v1.0.0-win64.zip`（约 133 MB，**不含模型**）

解压到一个**不含空格或特殊符号**的目录，例如 `D:\Apps\SilentTranslate\`，目录结构如下：

```text
SilentTranslate\
├─ SilentTranslate.exe
├─ _internal\
├─ assets\
├─ models\        ← 这里是空的，只有 1 个 0 字节的说明文件；模型放到这里
├─ hotkeys.json
└─ ...
```

### 第 2 步：下载并放置模型（每个都要下载）

完整功能需要 **4 个模型 zip**（来自 [models-v1.0.0 Release](https://github.com/oMMh6666/SilentTranslate/releases/tag/models-v1.0.0)）+ **HY 精翻模型**（从腾讯官方仓库下载）。**把每个 zip 解压到 `models\` 下对应的同名目录里，zip 内没有外层文件夹，不要再套一层同名目录。**

![模型下载与放置说明](docs/images/models-layout.png)

| 下载文件 | 大小（约） | 解压到 | 用途 | 许可 |
|---|---:|---|---|---|
| `llama.zip` | 27 MB | `SilentTranslate\models\llama\` | 精翻模型（HY）推理运行时 | MIT |
| `opus-mt-en-zh-int8.zip` | 68 MB | `SilentTranslate\models\opus-mt-en-zh-int8\` | 极速档 英→中 | Apache-2.0 |
| `opus-mt-zh-en-int8.zip` | 68 MB | `SilentTranslate\models\opus-mt-zh-en-int8\` | 极速档 中→英 | Apache-2.0 / CC-BY-4.0 |
| `rapidocr_small.zip` | 25 MB | `SilentTranslate\models\rapidocr_small\` | 中文 OCR | Apache-2.0 |
| **HY-MT1.5-1.8B-Q4_K_M.gguf**（官方下载） | 1.08 GB | `SilentTranslate\models\hy\` | 精翻档 / 智能档长正文 | Tencent HY Community License |

**HY 精翻模型**（因许可限制，不随本仓库 Release 分发）：

- 官方仓库：<https://huggingface.co/tencent/HY-MT1.5-1.8B-GGUF>
- 下载 `HY-MT1.5-1.8B-Q4_K_M.gguf`，放到 `SilentTranslate\models\hy\HY-MT1.5-1.8B-Q4_K_M.gguf`
- SHA-256：`4383ac0c3c8e476de98ff979c2a3f069f8c4fb385e7860cf2d28da896cc477c7`
- 该模型适用 **Tencent HY Community License**：不适用于欧盟、英国、韩国；月活超过 1 亿需另行授权；请先阅读官方仓库的 `License.txt`，确认你所在地区适用后再下载。不装 HY 也能用：极速档（Opus）正常，智能/精翻档会自动回退到 Opus。

放好后的正确结构（**注意：`models\llama\` 里直接就是 `llama-server.exe`，不是 `models\llama\llama\llama-server.exe`**）：

```text
SilentTranslate\models\
├─ hy\HY-MT1.5-1.8B-Q4_K_M.gguf
├─ llama\llama-server.exe
├─ opus-mt-en-zh-int8\model.bin
├─ opus-mt-zh-en-int8\model.bin
└─ rapidocr_small\PP-OCRv6_det_small.onnx
```

详细说明见 [MODELS.md](MODELS.md)。

### 第 3 步：运行

双击 `SilentTranslate.exe`。首次启动会在后台加载 OCR 与模型（约几秒到十几秒，不影响界面显示）；窗口直接以最终大小出现，随后桌面顶部出现悬浮图标。

## 使用说明

### 截图翻译

1. 按 `Ctrl+Alt+D`，或**左键单击桌面顶部的悬浮图标**；
2. 屏幕冻结变暗，拖拽框选要翻译的区域（按 `Enter` 翻译整屏，按 `Esc` 或右键取消）；
3. 松开鼠标后，选区原位出现译文卡片：先显示「速览」，精翻完成后自动替换；
4. 译文可以像普通文本框一样**拖选、双击选词、三击选行**，`Ctrl+C` 复制，`Ctrl+A` 全选；`Esc` 或点右上角 `×` 关闭卡片。

**注意点**

- 主窗口和悬浮图标在框选与结果展示期间**会自动隐藏**，不会被截进画面里，也不会挡住译文；
- 结果显示在框选位置上方，如果选区太靠屏幕底部，会自动向下扩展并在需要时出现滚动条；
- 截图翻译主要面向**英文 → 中文**；中文 → 英文的截图不是主场景，建议直接用剪贴板翻译；
- 背景有 GPU 加速/透明窗口的个别应用若截到黑屏，可尝试关闭其硬件加速。

### 剪贴板翻译（写邮件推荐）

1. 在任意可编辑位置（邮件、聊天窗口、文档）用中文写完内容；
2. `Ctrl+C`（或 `Ctrl+X`）复制；
3. 按 `Ctrl+Alt+F`；
4. 鼠标旁出现跟随的小进度条，先显示速览再出精翻；完成后进度条消失，程序**自动向原窗口发送 `Ctrl+V`**，英文直接替换光标处内容。

**注意点**

- 翻译期间请**不要切换窗口**，否则 `Ctrl+V` 会粘贴到新的前台窗口；
- 翻译过程中按 `Esc` 可立即中断，**不会粘贴**；
- 只处理纯文本（图片文字请用截图翻译）；
- 对同一段文本再次按快捷键，会使用缓存瞬间返回。

### 桌面悬浮图标

- 外观就是**主程序图标本身**（无边框、无底板、空白处完全透明）；
- 默认贴在主屏顶部居中；**按住左键可拖动到任意位置**，位置会被记住；
- **左键单击**＝框选截图翻译（主窗口缩在托盘时同样可用）；
- **右键菜单**：`框选翻译` / `贴顶居中` / `关闭悬浮图标`；
- 关闭后**不会再自动出现**；想恢复显示：在**主界面右上角勾选「桌面悬浮图标」**，或在**托盘图标右键菜单勾选「显示桌面悬浮图标」**（两处状态联动）；
- 框选和结果展示时图标自动隐藏，结束后自动恢复；透明区域点击会直接穿透到下面的窗口。

### 系统托盘

- 关闭主窗口（点右上角 `×`）只会**缩到系统托盘**，快捷键、剪贴板翻译和悬浮图标继续工作；
- 托盘右键菜单：`显示主窗口`、`框选翻译`、`翻译剪贴板`、`显示桌面悬浮图标`、`退出`；
- 程序为单实例：再次双击 exe 只会唤回已运行的窗口，不会启动第二个进程。

### 怎么改快捷键（没有设置界面，改 JSON 就行）

设计上**没有做设置界面**。快捷键配置就在程序目录的 `hotkeys.json`，用记事本打开修改即可，保存后重启程序生效：

```json
{
  "screenshot_translate": "Ctrl+Alt+D",
  "clipboard_translate": "Ctrl+Alt+F"
}
```

- 修饰键支持 `Ctrl` / `Alt` / `Shift` / `Win`，主键支持 `A–Z`、`0–9`、`F1–F24`、`Space`、`Enter`、`Tab`、`Insert`、`Delete`、`Home`、`End`、`PageUp`、`PageDown`、方向键及常见符号键（如 `;` `,` `.` `/` `[` `]`）；至少需要一个修饰键；
- 示例：`"screenshot_translate": "Ctrl+Shift+A"`；
- 如果写错格式或与系统快捷键冲突，程序会回退到默认值并在状态栏提示（不会破坏你的文件）；
- 修改过快捷键后，界面按钮下方与悬浮图标菜单里的提示文字会自动显示新的组合键。

### 引擎与方向

| 档位 | 行为 | 适合 |
|---|---|---|
| **智能（文档精翻）** 默认 | 非空白字符 ≥120 走 HY-MT1.5 精翻；更短的文本走 Opus 极速 | 大多数场景 |
| **HY-MT1.5 精翻** | 一律用 HY-MT1.5（先出 Opus 速览，再替换精翻） | 文档/邮件正文质量优先 |
| **极速 Opus** | 一律用 Opus-MT | 追求速度、短句、界面文本 |

- **源语言自动判断**：汉字占字母类字符 ≥20% → 中→英，否则 英→中；顶部「方向」下拉也可手动指定目标语言；
- HY 模型在后台预热；如果未安装 HY 模型或启动失败，会自动回退到 Opus，不影响使用；
- 翻译结果有 LRU 缓存（256 条），重复内容秒出。

### 开机自启

主界面勾选「开机自启」（写入当前用户注册表启动项）。开机自启时不弹出主窗口，只常驻托盘和桌面悬浮图标。

## 常见问题

**Q：为什么启动时提示缺少模型 / 一直显示加载中？**
A：先检查 `models` 是否和 `SilentTranslate.exe` 在同一级目录，且每个子目录里是文件本身（不要在 `models\llama\llama\` 这样多套一层）。详见 [MODELS.md](MODELS.md)。

**Q：没有独立显卡能用吗？**
A：可以，全部推理都是纯 CPU 设计，CPU 越好越快。4 核以上办公本即可正常使用极速档；精翻档首次加载需要几秒。

**Q：需要联网吗？会收集数据吗？**
A：完全不需要联网。截图、识别、翻译都在本机完成，程序没有任何网络上传逻辑。

**Q：为什么没有设置界面？**
A：刻意的。所有设置只有 `hotkeys.json` 一项需要手改，其余都是最合理的默认值；把精力留给两个核心功能。

**Q：可以用在欧盟/英国/韩国吗？**
A：程序本身（MIT）可以；但 HY-MT1.5 模型适用 Tencent HY Community License，**不适用于欧盟、英国、韩国**，请勿在那些地区下载/使用 HY 权重，只用 Opus 模型即可。

**Q：杀毒软件误报？**
A：程序用 PyInstaller 打包且未购买代码签名证书，个别杀软可能对未签名 exe 误报；可以添加信任，或按下方「从源码运行」自行运行。

## 从源码运行 / 构建

环境：Windows 10/11 x64，Python 3.12（64 位）。

```bat
pip install -r requirements.txt
python screen_translate.py
```

- 源码运行同样需要 `models\` 目录与模型文件（见 [MODELS.md](MODELS.md)）；
- 打包（PyInstaller onedir）：

```bat
python build_exe.py
```

- 命令行（不打开界面，调试用）：

```bat
python screen_translate.py --cli-image shot.png --engine fast
python screen_translate.py --selftest report.txt
```

## 技术栈

- **OCR**：英文用 Windows 原生 OCR（WinRT，毫秒级）；中文用 RapidOCR（PP-OCRv6 small，OpenVINO CPU 推理）；带版面重建与轻量纠错；
- **翻译**：Opus-MT（CTranslate2 int8，极速档）+ HY-MT1.5-1.8B Q4_K_M（llama.cpp，精翻档），自动方向、LRU 缓存、可中断；
- **界面**：Tkinter 自绘深色界面；截图选区冻结与压暗、原位结果浮层；Win32 全局热键、托盘、剪贴板粘贴；桌面悬浮图标使用逐像素透明分层窗口（`WS_EX_LAYERED` + `UpdateLayeredWindow`）；
- **打包**：PyInstaller onedir（`dist\SilentTranslate\`）。

## 版本

- 程序版本：`1.0.0`
- 使用的模型版本：`models-v1.0.0`
- 更新记录见 [Releases](https://github.com/oMMh6666/SilentTranslate/releases)

## 许可与第三方说明

- 本项目代码：**MIT License**，见 [LICENSE](LICENSE)；
- 模型与运行库许可、来源、地域限制：见 [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md)；
- **HY-MT1.5-1.8B** 适用 Tencent HY Community License，不随本仓库分发；**Opus-MT**（Apache-2.0 / CC-BY-4.0）、**RapidOCR**（Apache-2.0）、**llama.cpp**（MIT）随模型 Release 分发并附许可文本。
