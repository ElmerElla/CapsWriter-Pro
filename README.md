# CapsWriter Pro

Windows x64 离线按住听写。双击 [CapsWriterPro.exe](dist/CapsWriterPro/CapsWriterPro.exe)，保留旁边的 _internal 目录。托盘显示“已就绪”后，在输入框按住听写键（默认 CapsLock，可在控制面板点击录入单键或组合键）说话，松开即转写。短按保留原键功能，Esc 取消。不会自动发送。

- 手动启动，点击托盘图标打开[控制面板](docs/settings.md)，也可右键重试或全部退出。遇到原版冲突请退出原版后点重试。检测原版进程和 Windows 已注册热键，无法枚举所有第三方键盘钩子。
- 在控制面板选择包含 SenseVoice-Encoder.fp16.onnx、SenseVoice-CTC.fp16.onnx 和 tokenizer.bpe.model 的模型目录。发行目录不含模型。
- 默认从 `%USERPROFILE%\CapsWriter-Offline` 读取原版配置和模型。若原版安装在其他位置，可在 `%LOCALAPPDATA%\CapsWriterPro\offline-root.txt` 中用 UTF-8 写入原版目录的绝对路径，重启后生效。默认模型子目录为 `models\SenseVoice-Small\Sensevoice-Small-ONNX`。环境变量 `CAPSWRITER_MODEL` 可覆盖默认模型目录，已保存的面板设置优先。
- 模型预热完成后打开选定麦克风的一路输入流。仅在按键期间缓存音频。客户端和识别进程通过随机端口的 127.0.0.1 WebSocket 通信，密钥通过进程管道交付。退出关闭自有 Job Object。
- 听写和等待识别时可切换窗口、点击其他输入框。**识别完成时**选定当前有焦点的输入框，写入前会再次核对。此时若焦点或会话又发生变化、目标无法确认或是密码框，则不写入。ChatGPT / Codex 的新会话通过编辑器和首页容器识别，已有对话通过编辑器和对话区域识别。按 Esc 可取消。
- 默认直接写入 Windows 编辑控件，其他支持的输入框使用 Unicode 键盘输入，成功时不修改剪贴板。未找到输入框或检测到写入失败时，结果会复制到剪贴板，可用 Ctrl+V 手动粘贴。若此时已有其他新复制的内容，保留新内容。按 Esc 取消不会复制。
- 微信、QQ、TIM 和企业微信默认使用 Ctrl+V。其他应用可在「文字与输出」的「强制粘贴应用」里填写进程名。对这些应用，如果系统仅提供窗口或面板焦点，会在复核窗口、焦点及所属进程后尝试粘贴。请先点进聊天输入框，这种模式无法区分同一面板内的聊天、搜索框或未标记的密码框。程序不会按回车发送。
- 飞书和 Lark 默认使用 Ctrl+V。普通聊天和内嵌豆包 Agent 使用不同的编辑器。编辑器显示为“分组”时，会核对编辑器类名、焦点和所属进程，普通分组不接受写入。
- 粘贴模式短暂借用剪贴板，约 240 毫秒后恢复原内容。Windows 接受输入事件后，目标应用仍可能自行拦截或过滤文字。
- %LOCALAPPDATA%\CapsWriterPro\status.log 仅记录状态与时延，不保存语音、转录正文或输入框内容。ASR 表示松键到返回，INPUT 表示松键到发出写入操作，均不等于屏幕显示耗时。

[控制面板使用说明](docs/settings.md)

## 开发与验证

使用 Windows x64、uv 和 Python 3.13。先退出正在运行的 Pro 再重新打包。

~~~powershell
.\scripts\build.ps1
.venv\Scripts\python.exe -m unittest discover -s tests
.venv\Scripts\python.exe -m scripts.bench --exe
.venv\Scripts\python.exe -m scripts.lifecycle --exe
.venv\Scripts\python.exe -m scripts.check_windows
.venv\Scripts\python.exe -m scripts.check_output
~~~

bench 需要系统安装中文 SAPI 语音，在内存合成 20 条样本。lifecycle 替换热键和麦克风，验证服务异常重启和清理。check_windows 实际启动程序五轮，测试时会使用麦克风和 CapsLock，需提前关闭原版和 Pro。check_output 在空闲桌面打开独立的 Windows 和 Chrome 测试控件，模拟识别返回并核对写入结果，不使用麦克风。

## 上游

基于 [CapsWriter-Offline v2.6](https://github.com/HaujetZhao/CapsWriter-Offline/tree/v2.6)，保留 [MIT 许可](LICENSE)。core/protocol.py 复用消息定义，core/server/inference 复用上游的 SenseVoice CPU 推理和文本整合，去掉文件转录、字幕导出与外部命令入口。客户端沿用单路 sounddevice 回调、短按补发及语义单元去标点规则，使用 Win32 钩子、独立任务状态和 PySide6 实现托盘与浮层。

客户端音素热词和中英文间距处理复用原版的 hotword 与 format_tools 模块。原版配置编辑器将原版字段与 Pro 设置分开管理。

