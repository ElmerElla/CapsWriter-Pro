# 模型下载清单与线上请求示例

[返回改版方案](model-list-plan.md) · 2026-12-20 核对 · 用于确认候选和后续接入。链接指向上游服务，不在项目托管权重。本次没有安装依赖、运行新模型或调用收费识别接口。

## 本地模型

按需要下载的文件总量比较，1 MiB = 1,048,576 字节。实际内存、冷启动速度和听写准确率须在同机测试。下载只取下表指定文件，避免把示例录音、转换脚本和多套精度一并拉取。

| 代号和列表名称 | 预计下载 | 适用场景与限制 | 加载方式与依据 |
|---|---:|---|---|
| 原有 · SenseVoice Small FP16 | 413.7 MiB | 保留原有中、英、粤、日、韩和模型热词，已安装用户无需换包 | [现有三件套](../core/models.py) 与原引擎，安装约 451.6 MiB |
| P · Paraformer Small INT8 | 78.1 MiB | 优先试中英短句，须验证混读、数字和标点，先不承诺自带标点 | [中英模型说明](https://k2-fsa.github.io/sherpa/onnx/pretrained_models/offline-paraformer/paraformer-models.html)，`from_paraformer(paraformer, tokens)` |
| W · Whisper Tiny INT8 | 98.8 MiB | 多语种，固定用 multilingual tiny，避免误选仅英语的 tiny.en。重点测中英混读、短句和长句截断 | [文件仓库](https://huggingface.co/csukuangfj/sherpa-onnx-whisper-tiny/tree/main)，`from_whisper(encoder, decoder, tokens, language="", task="transcribe")`，自动检测需传空串 |
| S · SenseVoice INT8 | 226.4 MiB | 中、英、粤、日、韩。现有用户希望减少占用时可并存比较，两种 SenseVoice 文件不能混用 | [2025-09-09 版说明](https://k2-fsa.github.io/sherpa/onnx/sense-voice/pretrained.html)，`from_sense_voice(model, tokens)`，按能力传语言与 ITN |
| Z · Zipformer CTC Small INT8 | 60.0 MiB | 体积最小的中文候选。保留词表和 bbpe.model，先测汉字还原、未知词及乱码，确定最小文件集后再开放 | [上游文件](https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-ctc-small-zh-int8-2025-07-16/tree/main)，`from_zipformer_ctc(model, tokens)`，该接口没有单独的 bbpe.model 参数 |

**运行时核查**　本机 Python 3.13.5 x64，当前依赖未安装 sherpa-onnx。拟先验证 [sherpa-onnx 2.0.4](https://pypi.org/project/sherpa-onnx/2.0.4/) 和 [同版 core](https://pypi.org/project/sherpa-onnx-core/2.0.4/)，已核对 Windows x64 的 CPython 3.13 包与核心包，两个 wheel 下载约 20.2 MiB。上表为 [OfflineRecognizer 方法](https://github.com/k2-fsa/sherpa-onnx/blob/v2.0.4/sherpa-onnx/python/sherpa_onnx/offline_recognizer.py) 的调用要点。首选 CPU、16 kHz 单声道，在子进程按需载入。先验证和项目现有 ONNX Runtime 同包后的 DLL 加载、安装体积和兼容性，再锁定版本。

**来源与许可**　区分原始权重、转换文件和运行时。逐项核对作者、许可文本、商用和分发条件，链接下载前向用户展示。核验起点包括 [SenseVoice / FunASR](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE)、[Paraformer 转换来源](https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-small-2024-03-09)、[Whisper 原模型](https://github.com/openai/whisper) 和上表 Z 仓库。未核清时不随包分发或开放下载。截图中的标点与强制对齐工具不单列为可独立听写的引擎。

### 固定版本的直接下载地址

现有包 [Sensevoice-Small-ONNX.zip](https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/models/Sensevoice-Small-ONNX.zip) 来自 [原版发布页](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/models)，433,798,984 字节，沿用 [已有归档和解压文件摘要](../core/models.py)。本次检查该地址和下表五个 ONNX 均得到 HTTP 206，请求首字节成功，响应总长度与清单相符。**大文件只检查了可达性与长度**，摘要来自上游 LFS 元数据。四个小词表和 Z 的 bbpe.model 在内存完整读取并计算 SHA-256。正式接入时还要逐文件全量下载复核，第三方转换仓库与原模型作者分别署名。

| 包 | 文件直链（固定提交） | 字节 | SHA-256 |
|---|---|---:|---|
| P | [model.int8.onnx](https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-small-2024-03-09/resolve/63ddc3cd0f2810b68289a7b3876e62ef5d53d6df/model.int8.onnx) | 81828675 | `3ef6c19369b912f7caf3cef8e545c5ccd1a33d9d7ec792a46668dc41c4b229ec` |
| P | [tokens.txt](https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-small-2024-03-09/resolve/63ddc3cd0f2810b68289a7b3876e62ef5d53d6df/tokens.txt) | 75352 | `4b2d964e18b9cf139b473003b6698fb2ed9a2a5ec55b93daa677b28f578897aa` |
| W | [tiny-encoder.int8.onnx](https://huggingface.co/csukuangfj/sherpa-onnx-whisper-tiny/resolve/65176e2deb88badc814a94058666cadccc29b61c/tiny-encoder.int8.onnx) | 12937772 | `d24fb083ae3b1041fc24e97971d60e280c9342201fbb67b0ab428a8b4a51a434` |
| W | [tiny-decoder.int8.onnx](https://huggingface.co/csukuangfj/sherpa-onnx-whisper-tiny/resolve/65176e2deb88badc814a94058666cadccc29b61c/tiny-decoder.int8.onnx) | 89855401 | `d2fece8dd42771f1df975c6c0445770d0c292bf7547c2cae04a6c0cc57540925` |
| W | [tiny-tokens.txt](https://huggingface.co/csukuangfj/sherpa-onnx-whisper-tiny/resolve/65176e2deb88badc814a94058666cadccc29b61c/tiny-tokens.txt) | 816730 | `b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126` |
| S | [model.int8.onnx](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09/resolve/355f4d4884d8afd08aef04b9007a8556d7b463b2/model.int8.onnx) | 237115547 | `12ca1a2ae7ecf3e0019ef2822307ee0b5cadc9196569e379b4c4026f8205276d` |
| S | [tokens.txt](https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09/resolve/355f4d4884d8afd08aef04b9007a8556d7b463b2/tokens.txt) | 315894 | `f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc` |
| Z | [model.int8.onnx](https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-ctc-small-zh-int8-2025-07-16/resolve/220fccc064f49a904d0db9500e4d7e50a9da2490/model.int8.onnx) | 62666860 | `32e5f17cc9a77d480f8d94bda97b7cc7a40965b6651b35385813f561a74129c8` |
| Z | [tokens.txt](https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-ctc-small-zh-int8-2025-07-16/resolve/220fccc064f49a904d0db9500e4d7e50a9da2490/tokens.txt) | 13366 | `6fed8c6c248516f38e7faa19404b57413e8ce259f1cbc1fa4aebc86eac32fdfd` |
| Z | [bbpe.model](https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-ctc-small-zh-int8-2025-07-16/resolve/220fccc064f49a904d0db9500e4d7e50a9da2490/bbpe.model) | 255180 | `503204e0690eff065e30d0e01898c9ab06d0e6dc376a741eb6846198f95b2f82` |

下载器按发布时内置的版本和摘要验证。只允许清单里指定的 HTTPS 来源与审核过的 CDN 跳转，不带用户云端 Key，不保存过期签名链接。断点续传核对范围和总量，最后校验全文件。直下文件只保留一份暂存再同卷改名，空间按文件合计大小加安全余量计算。ZIP 还要预留解压空间。

## 线上模型

均使用 HTTPS POST 及 `Authorization: Bearer <该平台的 Key>`，不共享 Key。文件表单为 `multipart/form-data`，由程序生成 boundary。输入音频统一用单声道 16 kHz、PCM16 WAV，硅基流动文档以 MP3 举例，WAV 接受性须实测。均只取最终文本，自动语言不发送指定语种。不同服务对同一字段的支持不同。

| 服务和资料 | 完整接口 | 模型与字段 | 结果、限制和选择理由 |
|---|---|---|---|
| 现有 [OpenAI](https://developers.openai.com/api/docs/guides/speech-to-text/) | `https://api.openai.com/v1/audio/transcriptions` | `model=gpt-transcribe`，文件字段 `file`。可选 `prompt` 和可重复的 `languages[]`，沿用 zh/en/ja/ko，粤语走自动 | `text`，文件最大 25 MB。保留已有用户配置和兼容行为 |
| 新增 [硅基流动](https://docs.siliconflow.cn/docs/api/audio-transcriptions-post) | `https://api.siliconflow.cn/v1/audio/transcriptions` | `model=FunAudioLLM/SenseVoiceSmall`，只传 `file` 和 `model` | `text`，平台 ≤1 小时且 ≤50 MB。面向国内的简单表单，可免本地安装。`TeleAI/TeleSpeechASR` 可作为自定义模型 ID 备选 |
| 新增 [Groq](https://console.groq.com/docs/speech-to-text) | `https://api.groq.com/openai/v1/audio/transcriptions` | `model=whisper-large-v3-turbo`，`file`、`response_format=json`，可选单值 `language` 与 `prompt` | `text`，按直接附件 25 MB 限制。多语言，适合比较响应时间。短录音按至少 10 秒计费，测试也要提醒 |
| 新增 [阿里云百炼](https://help.aliyun.com/zh/model-studio/qwen-asr-api-reference) | 北京 `https://{WorkspaceId}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions` | `model=qwen3-asr-flash`，JSON，`stream=false`，用户消息内为 WAV Data URI。填业务空间 ID 和匹配地域的 Key | `choices[0].message.content`。[最长 5 分钟](https://help.aliyun.com/zh/model-studio/non-realtime-speech-recognition-user-guide)，编码后音频也要满足 10 MB。适合中文、粤语和中英混合场景，验证嵌套 JSON 表单 |

百炼新加坡地址为 `https://{WorkspaceId}.ap-southeast-1.maas.aliyuncs.com/compatible-mode/v1/chat/completions`。业务空间只能填合法单段标识，展示拼好的主机名再授权。不同地域不自动切换。使用同步 Flash，不用文件异步任务或实时流。

**客户端建议限制**　沿用线上 WAV 最多 25,000,000 字节及响应最多 1 MiB。百炼按 WAV 的 Base64 长度 `4 × ceil(字节数 / 3)` 加 Data URI 前缀和其余 JSON 实际字节保守限制在 10,000,000 字节内，约 234 秒以内，常早于 5 分钟。录制结束先按原始时长预检，编码后精检。不按 Key 等级放宽，不静默裁剪、分单计费或改走第三方 URL。

### 用户如何填写

**文件表单示例**　选择「兼容转写接口」，填 Groq 完整地址、Key 和模型 ID。表单中绑定 `file → 音频文件`、`model → 模型 ID`、`language → 识别语言（自动时省略）`、`response_format → 常量 json`，文本路径为 `text`。选 OpenAI 模板时改用 `languages[]`，选硅基流动时移除非必需字段。所有预设的请求参数独立保存。

**嵌套 JSON 示例**　选择百炼北京模板。下例对应程序生成的结构预览。音频占位文字会由程序替换，不要求用户写代码或粘贴音频。混合语言省略 `asr_options.language`，指定粤语可传 `yue`。数字规范化选项只在适用时发送。

```json
{
  "model": "qwen3-asr-flash",
  "messages": [
    {
      "role": "user",
      "content": [
        {
          "type": "input_audio",
          "input_audio": { "data": "data:audio/wav;base64,<音频已隐藏>" }
        }
      ]
    }
  ],
  "stream": false,
  "asr_options": { "enable_itn": false }
}
```

**自定义示例**　以下为说明表单能力的虚拟服务，实际使用时填服务商提供的完整地址和字段。文件表单与 JSON 可按相同方式增删普通参数。

| 显示名称 | 控件与默认值 | 传到哪里 |
|---|---|---|
| 接口密钥 | 密文，必填，无默认值 | 请求头 `X-API-Key`，在鉴权区指定 |
| 识别模型 | 文本，示例值 `speech-small` | JSON `model` |
| 启用标点 | 开关，默认开 | JSON `options.punctuation`，发送布尔值 |
| 方言 | 下拉，自动、普通话、粤语 | JSON `options.locale`，自动省略，其他映射为 `zh`、`yue` |
| 音频 | 系统提供，用户无需填写 | JSON `input.audio`，绑定纯 Base64 |
| 返回文字 | 文本路径 | `result.text`，可另要求 `code` 为数字 0 |

若服务要求原始音频，改选「音频直传」，以 `Content-Type: audio/wav` 直接发送 WAV 字节，其他普通参数放到服务允许的查询项或请求头。三种请求体互斥。预设、自定义都须先校验再测试，真实权限和收费以用户所在地域、账号与平台当前规则为准。
