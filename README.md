# CapsWriter Pro

Windows x64 按住听写，默认使用本地离线识别。双击 [CapsWriterPro.exe](dist/CapsWriterPro/CapsWriterPro.exe)，保留旁边的 _internal 目录。托盘显示“已就绪”后，在输入框按住听写键（默认 CapsLock，可在控制面板点击录入单键或组合键）说话，松开即转写。短按保留原键功能，Esc 取消。不会自动发送文字。

- 手动启动，点击托盘图标打开[控制面板](docs/settings.md)，也可右键重试或全部退出。遇到原版冲突请退出原版后点重试。检测原版进程和 Windows 已注册热键，无法枚举所有第三方键盘钩子。
- 打开「控制面板 → 模型管理」，先选下载位置，再下载模型。点击「选用」并确认，最后「保存并应用」。已有文件时可从「添加其他模型 → 本地模型」原位复用。浏览列表不会创建未下载模型的文件夹。权重不随程序发行。
- 本地可选 SenseVoice Small、SenseVoice INT8、Paraformer Small INT8、Whisper Tiny INT8 和实验性 Zipformer CTC Small INT8。线上提供 OpenAI、硅基流动、Groq、百炼以及自定义 HTTPS 表单。线上听写会将语音及配置参数发送到你选择的服务商，可能计费。请先核对目标。详见[操作说明](docs/settings.md#下载或更换模型)和[来源与配置](docs/model-catalog-proposal.md)。
- 推荐包为 [HaujetZhao / CapsWriter-Offline 发布的 ONNX FP16 模型](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/models)，源自阿里巴巴 FunASR / FunAudioLLM 的 [SenseVoice Small](https://huggingface.co/FunAudioLLM/SenseVoiceSmall)。权重与原模型分词器遵循 [FunASR 模型协议](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)，请保留模型名与作者、来源信息。详见[版本、授权和验收记录](docs/model-verification.md)。
- 默认从 `%USERPROFILE%\CapsWriter-Offline` 读取原版配置和模型。若原版安装在其他位置，可在 `%LOCALAPPDATA%\CapsWriterPro\offline-root.txt` 中用 UTF-8 写入原版目录的绝对路径，重启后生效。默认模型子目录为 `models\SenseVoice-Small\Sensevoice-Small-ONNX`。环境变量 `CAPSWRITER_MODEL` 可覆盖默认模型目录，已保存的面板设置优先。
- 本地模型启动时使用随程序提供的短语音验证。线上模型启动时只检查本机配置，网络和账户权限在听写时验证。客户端和识别进程通过 127.0.0.1 WebSocket 通信，回环连接密钥通过进程管道交付。退出关闭自有 Job Object。
- 听写和等待识别时可切换窗口、点击其他输入框。**识别完成时**选定当前有焦点的输入框，写入前会再次核对。此时若焦点或会话又发生变化、目标无法确认或是密码框，则不写入。ChatGPT / Codex 的新会话通过编辑器和首页容器识别，已有对话通过编辑器和对话区域识别。按 Esc 可取消。
- 默认直接写入 Windows 编辑控件，其他支持的输入框使用 Unicode 键盘输入，成功时不修改剪贴板。未找到输入框或检测到写入失败时，结果会复制到剪贴板，可用 Ctrl+V 手动粘贴。若此时已有其他新复制的内容，保留新内容。按 Esc 取消不会复制。
- 微信、QQ、TIM 和企业微信默认使用 Ctrl+V。其他应用可在「文字与输出」的「强制粘贴应用」里填写进程名。对这些应用，如果系统仅提供窗口或面板焦点，会在复核窗口、焦点及所属进程后尝试粘贴。请先点进聊天输入框，这种模式无法区分同一面板内的聊天、搜索框或未标记的密码框。程序不会按回车发送。
- 飞书和 Lark 默认使用 Ctrl+V。普通聊天和内嵌豆包 Agent 使用不同的编辑器。编辑器显示为“分组”时，会核对编辑器类名、焦点和所属进程，普通分组不接受写入。
- 粘贴模式短暂借用剪贴板，约 240 毫秒后恢复原内容。Windows 接受输入事件后，目标应用仍可能自行拦截或过滤文字。
- %LOCALAPPDATA%\CapsWriterPro\status.log 仅记录状态与时延，不保存语音、转录正文或输入框内容。ASR 表示松键到返回，INPUT 表示松键到发出写入操作，均不等于屏幕显示耗时。

[控制面板使用说明](docs/settings.md)

## 开发与验证

使用 Windows x64、uv 和 Python 3.13。默认构建目标正在运行时，请改用独立输出目录，例如 `./scripts/build.ps1 -OutputRoot build/test-package`。可将环境变量 `CAPSWRITER_TEST_EXE` 指向该目录下的 `dist/CapsWriterPro/CapsWriterPro.exe` 以验证指定构建。

~~~powershell
.\scripts\build.ps1
.venv\Scripts\python.exe -m unittest discover -s tests
.venv\Scripts\python.exe -m scripts.verify_probes
.venv\Scripts\python.exe -m scripts.bench --exe
.venv\Scripts\python.exe -m scripts.lifecycle --exe
.venv\Scripts\python.exe -m scripts.check_windows
.venv\Scripts\python.exe -m scripts.check_output
~~~

额外的 `python -m scripts.check_models --exe --download` 会在临时配置下真实下载约 414 MiB，通过离屏面板和打包 worker 验证安装、应用、失败恢复与暂停，退出清除测试包。已有模型时可用 `--model 目录` 替代 `--download` 单测切换。两种方式都使用中文 SAPI，模拟热键和麦克风。

bench 需要系统安装中文 SAPI 语音，在内存合成 20 条样本。lifecycle 替换热键和麦克风，验证服务异常重启和清理。check_windows 实际启动程序五轮，测试时会使用麦克风和 CapsLock，需提前关闭原版和 Pro。check_output 在空闲桌面打开独立的 Windows 和 Chrome 测试控件，模拟识别返回并核对写入结果，不使用麦克风。

## 上游

基于 [CapsWriter-Offline v2.6](https://github.com/HaujetZhao/CapsWriter-Offline/tree/v2.6)，保留 [MIT 许可](LICENSE)。core/protocol.py 复用消息定义，core/server/inference 复用上游的 SenseVoice CPU 推理和文本整合，去掉文件转录、字幕导出与外部命令入口。客户端沿用单路 sounddevice 回调、短按补发及语义单元去标点规则，使用 Win32 钩子、独立任务状态和 PySide6 实现托盘与浮层。

客户端音素热词和中英文间距处理复用原版的 hotword 与 format_tools 模块。原版配置编辑器将原版字段与 Pro 设置分开管理。

