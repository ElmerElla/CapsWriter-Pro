# CapsWriter Pro

## 项目来源

[HaujetZhao/CapsWriter-Offline](https://github.com/HaujetZhao/CapsWriter-Offline) 是 Haujet Zhao 开发的 Windows 离线语音输入工具。按住 `CapsLock` 说话，松开后程序会在本机把语音转成文字，填入当前输入框。

CapsWriter Pro 基于原版 [v2.6](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/v2.6) 开发，沿用 [MIT 许可](LICENSE)。Pro 默认离线听写，保留了原版的热词纠错、正则替换和中英文间距处理。它也沿用了原版的本地识别代码，可运行阿里巴巴 FunASR / FunAudioLLM 的 [SenseVoice Small](docs/model-verification.md#模型来源与许可) 模型。

## Pro 新增与改进的功能

### 听写与设置

- **客户端和识别服务共用一个托盘图标**，可以一起启动和退出。识别服务意外退出时，Pro 会自动尝试重启一次。
- **图形化控制面板**支持选择麦克风、录入单键或组合键、调整长按时长，并能提示快捷键冲突。识别语言、标点、热词和替换规则也可以直接在面板里修改。
- **听写浮窗**在说话时显示实时音量，松键后显示识别状态。浮窗不抢输入焦点，多屏使用时可跟随鼠标或输入窗口所在的屏幕。
- **配置迁移**支持从原版导入兼容设置、热词和替换规则，原文件保持不变。Pro 的设置和词表也可以一起导出和导入。

### 本地模型与在线听写

- **模型管理面板**支持下载、校验和切换本地模型，也能直接使用已有文件。可选 SenseVoice Small、SenseVoice INT8、Paraformer Small INT8、Whisper Tiny INT8 和实验性的 Zipformer CTC Small INT8。
- **切换本地模型时**，Pro 会先用一段内置语音检查新模型能否返回文字。切换失败时，会尝试恢复之前可用的模型。
- **在线听写**可选 OpenAI、硅基流动、Groq、百炼或自定义 HTTPS 接口。启用后，听写语音会发送给所选服务商。API 密钥在本机加密保存，导出设置时不包含密钥。

### 文字输入与识别体验

- **跨窗口听写**允许在说话或等待识别时切换窗口。Pro 在识别完成时选定当前输入框，写入前再次核对。在 ChatGPT 和 Codex 中还会检查会话是否发生变化，减少文字误入其他对话的风险。
- **微信、QQ、TIM、企业微信、飞书和 Lark** 默认使用粘贴输入，输入后不会自动按回车发送消息。若期间没有复制其他内容，Pro 会尝试恢复原剪贴板。
- **找不到输入框或写入失败时**，Pro 会尝试把识别结果复制到剪贴板，方便手动粘贴。如果剪贴板已有新内容，Pro 会保留它。
- **启动时预加载词典**，减少首次使用热词纠错和繁体转换时的等待。Pro 还改进了 SenseVoice 的长语音拼接，修复了分段交界处可能漏字的问题。
