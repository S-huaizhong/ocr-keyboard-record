# OCR & Keyboard Record

@S.huaizhong & LaoXia(ark-code-latest)  ·  Version 1.3.1 · [CHANGELOG](./CHANGELOG.md)

**中文** · [English](./README.md)

Windows 托盘工具，支持区域取字、独立文本便签和本机输入记录。默认关闭所有输入记录，使用 OCR 和便签无需开启记录。

| 默认快捷键 | 功能 |
|---|---|
| `Ctrl+Shift+F` | 在鼠标所在显示器框选 |
| `Ctrl+Alt+X` | 打开只读输入记录 |
| `Ctrl+Alt+N` | 打开一个新的文本窗口 |

左键点击托盘图标开始框选。右键菜单依次为区域 OCR、输入记录、新建文本文档、设置、退出。自定义快捷键后，菜单会显示当前配置。

## 区域 OCR

按住鼠标左键拖动。松开后可按 Enter 识别文字，或点击“复制图片”直接复制选区。选区至少 45 × 24 像素，太小时可以原地重画。青色描边持续到本次操作结束。工具条优先放在选区外，必要时换行。

| 框选完成 | 单行取字 |
|---|---|
| ![框选操作](./docs/screenshots/v130-capture-zh.png) | ![小选区与复制文字](./docs/screenshots/v130-short-zh.png) |

- **单行**　点击“复制文字”或按 `Ctrl+C`。点击“查找”或按 `Ctrl+F` 打开搜索。
- **多行**　直接输入查询。当前匹配用粗红框标出，其余用细黄框。Enter 和 Shift+Enter 跳到下一项和上一项。“复制全文”保留识别出的行序。
- **选词**　从起点拖到终点。复制按钮显示实际字数，包含换行和空格。Esc 先返回查找，再按一次关闭。点击 × 直接关闭。
- **失败处理**　识别中可取消。无文字、超时或识别失败时可重新框选。复制文字失败保留选中内容，可再次点击复制。图片复制失败可直接重试。

![查找与命中导航](./docs/screenshots/v130-search-zh.png)

| 连续选词 | 剪贴板不可用 |
|---|---|
| ![选词](./docs/screenshots/v130-selection-zh.png) | ![复制失败提示](./docs/screenshots/v130-copy-error-zh.png) |

自动模式优先使用就绪的 RapidOCR，否则使用 Windows OCR。识别结果可能混淆字母、数字和符号，复制编号前请与原文核对。

## 设置

| 通用与快捷键 | 隐私与保留 |
|---|---|
| ![通用](./docs/screenshots/v130-settings-zh.png) | ![隐私](./docs/screenshots/v130-privacy-zh.png) |

语言即时生效，切换语言和设置页都会保留尚未应用的修改。引擎和快捷键需点击“应用更改”。字段旁分别显示格式、重复、已生效或正在重试等状态。配置保存后以系统注册结果为准。窗口高度不足时可滚动中间内容。

**隐私**　默认关闭，设置仅作用于本机。记录可能包含密码、验证码或私人内容。关闭不会删除历史。若关闭偏好无法保存，本次会话仍保持关闭，请在重启前点击重试。缩短保留时间会先询问是否清理过期内容。

## 输入记录与文本便签

| 独立记录窗口 | 便签编辑区 |
|---|---|
| ![只读记录](./docs/screenshots/v130-history-zh.png) | ![文件编码与字数](./docs/screenshots/v130-editor-zh.png) |

输入记录可选中复制，向上滚动按需读取更早内容。工具栏仅保留刷新、全选复制和清空。全选复制覆盖保留期内的全部记录，最多 200 万字符。清空前会询问是否永久删除全部记录。用完请关闭记录窗口。

便签使用系统标题栏和 14 磅自动换行文本区。支持打开（Ctrl+O）、保存（Ctrl+S）、另存为（Ctrl+Shift+S）。顶部显示已有文件的编码和非空白字符数。程序先完成编码与临时文件写入，再替换目标文件。当前编码无法表示新字符时可另存 UTF-8。托盘退出前逐份确认未保存文档，取消或保存失败时窗口保留。

文档图片来自隔离的 Tk 测试窗口，使用虚构文档、模拟快捷键状态和剪贴板故障。OCR 示意使用预设文字坐标，便于复现排版。

## 本地验证

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
.\.venv\Scripts\python.exe -B -m tests.windows_ui_smoke --models
.\.venv\Scripts\python.exe -B -m tests.windows_tray_smoke
```

第二条命令需要 Windows 桌面环境、中文 OCR 语言包和本地模型。测试只使用合成样例。增加 `--screenshots` 会更新本版本的演示截图。

第三条命令会在独立测试窗口短暂弹出 Windows 原生菜单，检查 OCR 查询显示器后能否取消菜单、再次打开和选择全部五项。命令只进入测试队列。

---

## 性能参考

以下为旧版参考值，实际耗时会随选区和引擎变化。

以下数据基于作者主机（Intel i7-8700K、32 GB 内存、RTX 1080、Windows 10，**仅 CPU 推理**）：

| 指标 | 数值 |
|---|---|
| 托盘常驻内存 | 约 60 MB |
| OCR 执行时峰值内存 | 约 100 MB |
| 2K 屏幕（2560 × 1440）从快捷键到覆盖层 | **4– 8 s** |
| 1080p 屏幕（1920 × 1080）从快捷键到覆盖层 | 约 2– 4 s |
| RapidOCR 首次启动额外开销 | 一次性 +0.8 s |
| 密集敲字写入 log | 可忽略；每条只是一行 JSON |

**全程不使用 GPU**，全部依靠 CPU + `onnxruntime`，四核新一点的 x86 CPU 就够。CPU 较弱时 OCR 延时会随像素量线性上升，可以选择屏幕区域或降主屏分辨率缓解。

---

## 技术栈

全部基于 Python 生态的免费开源组件：

- **OCR**：[RapidOCR](https://github.com/RapidAI/RapidOCR) 1.2.3（ONNX）主引擎，[`winocr`](https://pypi.org/project/winocr/) 作回退。
- **推理运行时**：[`onnxruntime`](https://onnxruntime.ai/)（CPU EP）。
- **图像抓取**：[Pillow](https://python-pillow.org/) 按触发时鼠标所在显示器的边界截图，无额外原生依赖。
- **键盘钩子**：[`keyboard`](https://pypi.org/project/keyboard/)（底层使用 Windows 内核级 `LowLevelKeyboardProc`）。
- **IME 捕获**：[`comtypes`](https://pypi.org/project/comtypes/) + [`uiautomation`](https://pypi.org/project/uiautomation/) 订阅 `TextChanged` 事件（可选、尽力而为）。
- **托盘**  由 Win32 原生窗口、菜单和 Pillow 图标组成。
- **覆盖层 UI**：标准库 `tkinter`（冻结鼠标所在显示器的框选层 + 透明结果 canvas）。
- **DPI**：`ctypes.windll.shcore.SetProcessDpiAwareness(2)`，多显示器坐标自活。
- **存储**：JSON Lines 写到 `memory/keylog/log.jsonl`，无数据库、无云、全部本地。

全部逻辑只在一个 `screen_search.py`里，无需构建、无守护服务、无自动更新。

---

## 依赖

- **Python** 3.10 或更高（当前基于 3.14 测试）
- **Windows** 10 / 11（依赖 Win32 API、`winocr` 及 DPI 感知）

### 一键安装（推荐）

双击项目根目录的 `setup.bat`：

- 自动搜索本机 Python（优先项目专用部署 → `py -3` → `PATH 中的 python.exe`）
- 在项目目录下创建隔离的 `.venv/`
- 自动安装全部依赖
- 之后无论 `run_screen_search.bat` 、 `install_autostart.bat` 还是手动启动，都会自动命中 `.venv`

### 手动安装

```powershell
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt
```

核心依赖：`Pillow`、`numpy`、`keyboard`、`winocr`、`pystray`、`rapidocr-onnxruntime`（锁死 1.2.3；虽然安装器声明支持 Python ≤ 3.10，但运行时可在 3.11–3.14 上正常工作；`setup.bat` 在必要时会用 `--ignore-requires-python` 兜底）。
可选依赖：`comtypes`、`uiautomation`（中文 IME 捕捉；不安装时该开关自动置灰，不影响其他功能）。

`winocr` 需要 Windows 10 1809 及以上版本，并已安装对应语言的 OCR 语言包（默认中文）。本地验证使用安装包自带的 ONNX 模型。

## 运行

图形静默启动（推荐日常使用）：

```
run_screen_search.bat
```

带控制台调试（用于查看错误堆栈）：

```
run_screen_search_debug.bat
```

启动后：

- 托盘图标：使用无文字、只有横线的空白练习纸设计，16～64 像素分别按原生尺寸绘制；左键开始区域框选，右键菜单依次打开区域 OCR、输入记录、新建文本文档和设置
- 全局热键：默认 `Ctrl+Shift+F` 打开区域 OCR，`Ctrl+Alt+X` 打开输入记录，`Ctrl+Alt+N` 新建文本文档，三者均可在设置中修改；启动时自检注册结果，缺失项每 30 秒重试，并在休眠恢复、会话重连/解锁、Explorer 重启或设置变更后完整重绑
- 内置文本编辑器：使用完整的 Windows 标准标题栏、边框、原生阴影、拖动、缩放、最小化和关闭行为；首次在鼠标所在显示器的工作区内按有效 DPI 打开并记忆最后一次有效位置和尺寸；字数位于文件工具栏，文本区内置按需显示的 70% 视觉透明滚动滑块；支持自动换行、14 号字、打开文件、保存、另存为、原编码保存和关闭确认

## 登录自启

设置中的“开机启动”页提供关闭、普通启动和管理员启动。变更管理员选项可能需要 Windows 授权。可重新打开此页核对实际状态。

## 目录结构

```
ocr-keyboard-record/
├── screen_search.py            主程序（单文件）
├── setup.bat                   一键安装（建 .venv + 装依赖）
├── run_screen_search.bat       静默启动（优先使用 .venv）
├── run_screen_search_debug.bat 带控制台启动
├── install_autostart.bat       注册开机自启（优先使用 .venv）
├── uninstall_autostart.bat     卸载开机自启
├── requirements.txt            依赖清单
├── README.md                   英文文档
├── README.zh-CN.md             中文文档（本文件）
├── CHANGELOG.md                版本记录
├── LICENSE                     许可证
├── .venv/                      项目专用虚拟环境（setup.bat 自动创建，已入 .gitignore）
└── memory/
    └── keylog/
        ├── config.json         记录器配置（自动生成）
        ├── app.json            三个快捷键和 OCR 引擎偏好
        ├── editor.json         文本编辑器窗口位置、尺寸和 DPI（自动生成）
        ├── lang.json           界面语言持久化
        └── log.jsonl           键盘 / 剪贴板日志（首次运行时生成）
```

`memory/keylog/` 目录相对于 `screen_search.py` 所在目录解析，独立项目不会向外部工作区写入。

---

## 数据存储位置与格式

> 本项目 **不使用**系统级目录（如 `%APPDATA%`、`%LOCALAPPDATA%`）。所有运行时文件均存放在与 `screen_search.py` 同级的 `memory/keylog/` 目录，便于备份与迁移。

### 文件一览表

| 路径（相对于项目目录） | 内容 | 格式 | 写入时机 |
|---|---|---|---|
| `memory/keylog/log.jsonl` | 键盘输入 + 剪贴板日志 | [JSON Lines](https://jsonlines.org/)（每行一个 JSON 对象） | 进程运行时持续追写 |
| `memory/keylog/config.json` | 日志保留天数等配置 | 普通 JSON | 设置中修改隐私或保留策略时 |
| `memory/keylog/app.json` | 三个快捷键和 OCR 引擎偏好 | 普通 JSON | 在设置中点击应用时 |
| `memory/keylog/editor.json` | 文本编辑器最后一次有效位置、尺寸和 DPI | 普通 JSON | 移动或缩放编辑器窗口后 |
| `memory/keylog/lang.json` | 界面语言选择（zh / en） | 普通 JSON | 在设置中切换语言时 |

### `log.jsonl` 条目示例

每行一个独立 JSON 对象，主要字段：

```jsonl
{"ts": 1783933814.13, "kind": "key",  "text": "@"}
{"ts": 1783933814.38, "kind": "ime",  "text": "你好"}
{"ts": 1783933815.02, "kind": "clip", "text": "复制的内容"}
{"ts": 1783933816.44, "kind": "key",  "text": "[*Ctrl+C]"}
```

| 字段 | 含义 |
|---|---|
| `ts` | UNIX 时间戳（秒，含小数） |
| `kind` | 事件类型：`key` 普通按键与快捷键标签 / `ime` 输入法上屏（UI Automation 捕捉） / `clip` 剪贴板复制 |
| `text` | 事件对应的文本内容；快捷键 / 特殊键存为 `[*Ctrl+C]` `[*Enter]` 等方括号标签（`[*` 前缀避免与源代码里的普通 `[xxx]` 语法混淆） |

### 屏幕 OCR 数据

屏幕搜索过程中的 OCR 识别结果仅保留在**内存**，下一次 OCR 开始时自动释放。**不会写入磁盘**。

### 保留与清理

- **自动满期清理**：默认保留 3 天（可在设置中调为 3 / 7 / 15 天）。清理触发时机：进程启动时一次 + 每天首次追写时自动执行（为避免长时间开机的进程错过零点切日）。过期条目就地重写 `log.jsonl` 时删除，不作备份。
- **手动清空**：在输入记录面板中点击"清空"按钮，确认后删除 `log.jsonl`（**不保留备份**）。
- **手动删除文件**：可直接删除 `memory/keylog/log.jsonl`，下次启动时自动重建。
- **搜索 / 迁移**：使用一般文本工具（`type`、`Get-Content`、`jq`等）即可直接读取 `log.jsonl`。

### 隐私说明

**隐私默认 opt-in**：自 1.1.x 起，键盘记录 / 剪贴板监听 / 中文 IME 捕捉 **三项开关首次启动均为关闭**，需在设置中手动开启。开关状态保存在 `memory/keylog/config.json`（`keylog_enabled` / `clipboard_enabled` / `uia_enabled`），并在系统托盘工具提示中实时显示当前录制状态。

自 1.1.4 起，关闭对应开关会阻止读取剪贴板或焦点控件内容，而不仅是阻止写入日志；程序同时使用单实例保护，避免重复钩子和重复记录。

`log.jsonl` 存储的是**完整的本地键盘 + 剪贴板活动**（仅当对应开关开启时），可能包含密码、私人聊天、验证码等敏感信息。请注意：

- **仅依靠本地盘隔离**。本项目不向任何外部服务器发送数据，无云同步、无遥测。
- **共享项目目录**（包括上传云盘、向他人发送压缩包等）**前请手动删除或验证** `log.jsonl` 不含敏感内容。
- **项目自带的 [`.gitignore`](./.gitignore) 已排除 `log.jsonl` 及其备份**，使用 `git push` 同步到 GitHub 等代码仓库时，不会上传日志文件。但重命名 / 手动拷贝时仍需处理。
- 如需长期存档，建议将 `log.jsonl` 移至受保护的个人目录（如 BitLocker 加密卷）。

---

## 已知问题 (Known Issues)

以下问题受限于当前单文件 Python 架构、第三方 OCR 模型及 Windows 输入法内部实现，部分可能在未来的大版本重写中得到改善，另一部分本质属于架构外的局限。

### 1. 屏幕 OCR：包含中文或空格的文本行，高亮框存在向右累积偏移

**现象**：区域 OCR 完成后搜索中文词或含空格的文本行时，高亮框可能自左向右逐字偏移，越靠右偏差越明显。

**技术原因**：

- 主引擎 RapidOCR 以整行为粒度输出 bbox，未提供字符级坐标。
- 其 DBNet 检测头对中文空格敏感度较低，容易将真实的空格丢失。例如原文 `给 牢虾 发消息` 可能被识别为 `给牢虾发消息`（识别字符数少于真实字符数）。
- 行级 bbox 宽度仍对应含空格的真实像素宽度。任何"按识别文本均分行 bbox"或"按字符物理宽度递推"的算法都会因字符数不匹配而在右侧累积偏移。
- 每丢失一个字符位，每字偏移约 3–10 像素；一行 20 字的偏差可累积至 60 像素以上。

**已评估方案（均未能彻底解决）**：

| 方案 | 结果 |
|---|---|
| 行 bbox 均分 + 中英字符权重切分 | 存在右向偏移 |
| 按行高的物理字宽自行首递推 | 偏移减小但仍存在 |
| 含空格行整体拉伸 1.5× + bbox 中心锚点 | 短词变形，长行仍不准确 |
| 启发式二次识别（仅对可疑行执行 2× 放大重扫） | 命中率有限，CPU 开销上升 |
| 整图 2× 预处理后重新 OCR | 空格召回率上升，但 CPU 开销约 4 倍，内存增加约 60 MB |

**可能的后续方向**：

- 引入 GPU / DirectML 加速，将整图 2× 预处理作为默认精度档
- 接入可输出字符级 bbox 的完整 PP-OCRv4 rec 分支（当前 ONNX 精简版不支持）
- 迁移至重量级 OCR 引擎（完整版 PaddleOCR、TrOCR 等），代价为初始化时间与依赖体积上升

### 2. 输入记录：中文输入法上屏文本通过 UI Automation 尽力而为地捕获

**当前状态（1.1.1 起）**：项目已内置基于 UI Automation 监听 `EditControl.TextChanged` 事件的中文上屏捕获，开关位于设置的隐私与保留页。当它能正常工作时，日志行会直接记录为 `{"kind":"ime","text":"你好"}` —— 真实的上屏文本而非拼音。下面列出的局限仍适用于 UIA 无法触及的目标。

**现象（开关关闭或 UIA 不适用时）**：使用微软拼音、搜狗、QQ、Rime 等中文输入法输入"你好"时，输入记录面板可能显示为 `你hao1好`、`nihao1你好` 或 `n h a o 1 你好` 等混合形式。英文输入不受影响；其他语种输入法尚未测试。

**技术原因**：

- 本项目使用 [`keyboard`](https://pypi.org/project/keyboard/) 库进行键盘监听，其底层依赖 Windows `LowLevelKeyboardProc` 内核级 hook，仅能捕获物理按键的按下与释放事件。
- Windows 中文输入法基于 TSF (Text Services Framework) 或 IMM32 内部接口工作。拼音预输入串到最终上屏字的整个转换过程发生在输入法进程内部，不经过常规键盘消息通道。
- 输入法执行上屏时通过 `WM_IME_COMPOSITION` / `WM_CHAR` 消息直接投递到当前焦点窗口，这些消息不会触达内核级键盘 hook。
- 因此 hook 单独只能观测到拼音字母（作为普通英文按键）与候选数字（作为选字快捷键），最终的中文需要另行重建—— 本项目 1.1.1 后通过 UI Automation 订阅焦点控件的 `TextChanged` 事件来完成。
- 另一条方案—— 注入目标进程并 hook `ImmGetCompositionString` 或 TSF 接口—— 涉及 DLL 注入与 UWP 沙盒兼容性问题，超出当前单文件 Python 脚本的架构承载范围。

**当前 UIA 实现无法覆盖的场景**：

- UWP 沙盒应用（商店应用、小组件）—— UIA 事件被沙盒拦截
- 未暴露标准 `Edit` pattern 的自绘输入控件（如 VS Code Webview、部分浏览器扩展、IDE 补全弹窗等）
- 游戏与全屏独占应用
- 未启用无障碍树的 Electron / Chromium WebView 内容
- 用户未开启该开关的默认情形

### 3. 屏幕 OCR：极端宽高比图像可能出现零检测

**现象**：当截图高度小于约 300 像素、宽度大于约 2000 像素时（例如系统顶栏、通知横条），RapidOCR DBNet 可能返回空检测。可以切换到 Windows OCR 后重新框选。

**技术原因**：DBNet 训练样本的宽高比分布相对集中，极端比例超出其适用区间。未来若迁移至更通用的检测模型，该问题将得到缓解。

---

## 许可

MIT License — 详见 [LICENSE](./LICENSE)。

## 作者

- **S.huaizhong** — 项目设计与决策
- **LaoXia (ark-code-latest)** — 实现（OpenClaw agent 协作）
