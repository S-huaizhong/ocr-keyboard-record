# OCR & Keyboard Record

**中文** · [English](./README.md)　|　Version 1.3.1　|　[更新日志](./CHANGELOG.md) · [MIT](./LICENSE)

在 Windows 上框选图片、视频字幕或无法选中的文字，直接复制、查找或摘录到独立便签。识别在本机完成。**键盘、剪贴板和中文输入法记录首次启动时全部关闭**，取字和便签都可以独立使用。

**[下载 1.3.1 源码包](https://github.com/S-huaizhong/ocr-keyboard-record/releases/download/v1.3.1/ocr-keyboard-record-v1.3.1.zip)** · [SHA-256 校验文件](https://github.com/S-huaizhong/ocr-keyboard-record/releases/download/v1.3.1/ocr-keyboard-record-v1.3.1.zip.sha256) · [发布说明](https://github.com/S-huaizhong/ocr-keyboard-record/releases/tag/v1.3.1)

本版修复了使用区域 OCR 后托盘右键菜单打不开的问题。小选区也能直接复制，退出前会逐份检查未保存的便签。

## 安装与升级

1. 准备 Windows 10 或 11 和 [Python 3.10 或更新版本](https://www.python.org/downloads/windows/)。Windows OCR 需要 Windows 10 1809 或更新版本，并安装对应语言的 OCR 组件。
2. 解压 ZIP，在解压后的目录中双击 `setup.bat`。首次安装会联网下载依赖，在当前目录创建或复用 `.venv`。
3. 双击 `run_screen_search.bat`，在任务栏通知区域找到横线便签图标。按 `Ctrl+Shift+F`，框住一行文字，按 Enter 识别，再按 `Ctrl+C` 复制。

**从旧版升级**　先保存所有便签并退出旧实例，再将新版文件解压到原程序目录。保留原有的 `memory/`，然后重新运行安装和启动脚本。旧版右键菜单失效时，请在保存文档后注销并重新登录 Windows，或仅关闭确认属于旧版的进程。换目录安装时请检查旧版自启设置，避免两个实例争用快捷键。

## 常用操作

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

“开机启动”页可以检查当前安装的登录启动方式。变更管理员启动选项时，Windows 可能要求授权。

**隐私**　默认关闭，设置仅作用于本机。记录可能包含密码、验证码或私人内容。关闭不会删除历史。若关闭偏好无法保存，本次会话仍保持关闭，请在重启前点击重试。缩短保留时间会先询问是否清理过期内容。

## 输入记录与文本便签

| 独立记录窗口 | 便签编辑区 |
|---|---|
| ![只读记录](./docs/screenshots/v130-history-zh.png) | ![文件编码与字数](./docs/screenshots/v130-editor-zh.png) |

输入记录可选中复制，向上滚动按需读取更早内容。工具栏仅保留刷新、全选复制和清空。全选复制覆盖保留期内的全部记录，最多 200 万字符。清空前会询问是否永久删除全部记录。用完请关闭记录窗口。

便签使用系统标题栏和 14 磅自动换行文本区。支持打开（Ctrl+O）、保存（Ctrl+S）、另存为（Ctrl+Shift+S）。顶部显示已有文件的编码和非空白字符数。程序先完成编码与临时文件写入，再替换目标文件。当前编码无法表示新字符时可另存 UTF-8。托盘退出前逐份确认未保存文档，取消或保存失败时窗口保留。

文档图片来自隔离的 Tk 测试窗口，使用虚构文档、模拟快捷键状态和剪贴板故障。OCR 示意使用预设文字坐标，便于复现排版。

## 本地数据与隐私

请只在自己有权使用的设备上记录自己的输入。**记录以明文保存**，可能包含密码、验证码或私人消息。请勿分享整个使用中的程序目录。转发软件时请使用上方的发行包。

设置和历史文件都位于 `screen_search.py` 旁边的 `memory/keylog/`。便签由你选择保存位置。程序在内存中处理截图和识别结果，复制后内容还会进入 Windows 剪贴板。

| 文件 | 用途 |
|---|---|
| `app.json` | 三个快捷键和 OCR 引擎偏好 |
| `config.json` | 隐私开关和保留天数 |
| `lang.json`、`editor.json` | 界面语言以及便签的位置、大小和 DPI |
| `log.jsonl` | 启用对应记录后写入的本机历史，每行包含时间、类型和内容 |

默认保留 3 天，可选 7 天或 15 天。程序在启动和每天首次写入时按本地日期检查过期记录。关闭记录会保留已有历史。要永久移除历史，请在输入记录窗口选择“清空”并确认，程序不会创建备份。

## 常见问题

| 现象 | 建议 |
|---|---|
| 使用 OCR 后右键菜单没反应 | 确认已退出旧实例并启动 1.3.1。仅替换文件不会更新运行中的进程。 |
| 快捷键没有反应 | 打开“设置 → 通用与快捷键”查看每一项的注册状态。冲突时换一个组合，程序每 30 秒重试未注册项。 |
| 中文或空格附近高亮偏移 | RapidOCR 按行返回位置。遇到遗漏的空格或混排文字时，字符框只能估算。可缩小范围重新识别，复制前核对原文。 |
| 很长的一行没有识别结果 | 分段框选，或切换到 Windows OCR 后重试。识别超时为 15 秒。 |
| 输入法结果不完整 | 某些应用无法通过 Windows 辅助功能接口提供完整文本。请以原文和已保存文档为准。 |
| 启动后找不到图标 | 先检查任务栏隐藏图标。退出已运行的实例后，可用 `run_screen_search_debug.bat` 查看启动错误。 |

## 技术与验证

[主程序](./screen_search.py) 使用 Python、Tk 和原生 Win32 托盘菜单。Pillow 获取触发时指针所在显示器的图像，OCR 只处理选区。默认使用 [RapidOCR](https://github.com/RapidAI/RapidOCR) 的 CPU 推理，未就绪时回退到 [Windows OCR](https://pypi.org/project/winocr/)。[依赖清单](./requirements.txt) 固定了 `rapidocr-onnxruntime` 1.2.3，本次验证使用 Python 3.14.5。

<details>
<summary>校验下载包和运行回归测试</summary>

在下载目录中使用 PowerShell，将结果与同名的 `.sha256` 文件比较。校验值仅适用于标有版本号的发行 ZIP。

```powershell
Get-FileHash .\ocr-keyboard-record-v1.3.1.zip -Algorithm SHA256
```

安装完成后，在程序目录运行以下命令。

```powershell
.\.venv\Scripts\python.exe -B -m unittest discover -s tests
.\.venv\Scripts\python.exe -B -m tests.windows_ui_smoke --models
.\.venv\Scripts\python.exe -B -m tests.windows_tray_smoke
```

第二条命令需要 Windows 桌面环境、中文 OCR 语言包和本地模型。测试只使用合成样例。增加 `--screenshots` 会更新本版本的演示截图。

第三条命令会在独立测试窗口短暂弹出 Windows 原生菜单，检查 OCR 查询显示器后能否取消菜单、再次打开和选择全部五项。命令只进入测试队列。

</details>

## 许可

MIT License — 详见 [LICENSE](./LICENSE)。

## 作者

- **S.huaizhong** — 项目设计与决策
- **LaoXia (ark-code-latest)** — 实现（OpenClaw agent 协作）
