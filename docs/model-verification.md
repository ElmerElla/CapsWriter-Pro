# 模型管理一期 · 实现与验证记录

Windows x64，基线 `013190c`，开发工作树未提交。以下是[一期方案](model-management.md)的历史验证记录，所列产物、旧版目录和测试结果仅适用于该次构建。新版模型管理见[控制面板使用说明](settings.md#下载或更换模型)。

## 模型来源与许可

- 用户主动从 [HaujetZhao / CapsWriter-Offline 的 models 发布页](https://github.com/HaujetZhao/CapsWriter-Offline/releases/tag/models)获取 `Sensevoice-Small-ONNX.zip`。[GitHub 资产 415404578](https://api.github.com/repos/HaujetZhao/CapsWriter-Offline/releases/assets/415404578) 的大小为 433798984 字节，SHA-256 为 `3948b5761f12db1c01d7a7e596294b43b0316aa5c7a8df77981e78573997dcbb`。本次真实下载复核一致。URL 上的文件即使被同名替换，也必须与程序内固定的大小及摘要一致才能安装。
- 三个文件均来自压缩包的 `Sensevoice-Small-ONNX/` 目录，大小与逐文件摘要固定在 [core/models.py](../core/models.py)。实测与本机原版三文件一致。分词器的 SHA-256 为 `aa87f86064c3730d799ddf7af3c04659151102cba548bce325cf06ba4da4e6a8`，与 [FunAudioLLM 原模型清单](https://huggingface.co/api/models/FunAudioLLM/SenseVoiceSmall/tree/main) 中的 `chn_jpn_yue_eng_ko_spectok.bpe.model` 一致。
- 保留原模型名 **SenseVoice Small** 和原作者阿里巴巴 FunASR / FunAudioLLM。原始模型与派生权重按 [FunASR 模型开源协议 1.1](https://github.com/modelscope/FunASR/blob/main/MODEL_LICENSE) 标明作者和来源，另见[维护者许可说明](https://github.com/QwenAudio/SenseVoice/issues/287)。分词器作为原模型随附文件使用。Pro 不托管或随程序再分发这三个文件，程序内提供上游地址和许可链接。更换来源、文件或分发方式须重新核实。
- 安装根目录是 `%LOCALAPPDATA%\CapsWriterPro\packages`。安装凭据使用当前 Windows 用户的 DPAPI 保护，绑定包摘要、目标路径和目录标识。手动登记信息不构成卸载凭据。

## 验证语音

样本为原创短句，使用 [eSpeak NG](https://github.com/espeak-ng/espeak-ng) 的内置合成声音在本地生成。生成工具为 `@echogarden/espeak-ng-emscripten 0.3.5`，语速 155，22.05 kHz 转 16 kHz 单声道有符号 16 位小端 PCM。使用合成输出的依据见 [eSpeak 作者对 WAV 使用的说明](https://sourceforge.net/p/espeak/discussion/538920/thread/c6944a60/)及 [GPL 第 2 节](https://github.com/espeak-ng/espeak-ng/blob/master/COPYING)。未分发合成器或声音库，未使用 MBROLA、用户录音或系统 SAPI 输出作为随包样本。

[随包说明](../core/probes/NOTICE.txt) 列出短句、出处和许可。[校验清单](../core/probe.py) 固定字节数、摘要、说明文件摘要和语言映射，自动模式使用普通话样本。构建脚本生成 PyInstaller spec，构建前及生成 onedir 后都核验随包数据。换包后须重新验证。样本非空只验证解码链路，不能证明识别准确率。

## 本地复查

使用 PowerShell，在仓库根目录运行。以下构建使用现有依赖环境，已避开正在运行的默认 `dist` 目录。独立测试应把 `LOCALAPPDATA` 指向临时目录，并显式设置 `CAPSWRITER_MODEL` 为兼容目录。`scripts.check_models` 自建临时配置，使用 `--download` 时会真实下载。

```powershell
.\scripts\build.ps1 -OutputRoot build/mm/final -UseExistingEnvironment
$env:CAPSWRITER_TEST_EXE = (Resolve-Path build/mm/final/dist/CapsWriterPro/CapsWriterPro.exe).Path
.venv\Scripts\python -m unittest discover -s tests
.venv\Scripts\python -m scripts.verify_probes build/mm/final/dist/CapsWriterPro/_internal/core/probes
.venv\Scripts\python -m scripts.lifecycle --exe
.venv\Scripts\python -m scripts.bench --exe
.venv\Scripts\python -m scripts.check_models --exe --download
```

本次隔离输出为 `build/mm/final/dist/CapsWriterPro`。主程序 SHA-256 为 `033030D91F52057406197B540E603E642A86D02FFD16E46470692B99AB012339`。本地日志位于 `build/mm`，不随源码提交。

本轮记录如下。

| 证据 | 结果 |
| --- | --- |
| `suite.log` | 84 个单元测试通过 |
| `final-build.log`、`final-lang.log` | 随包资源检查通过。实际子进程自动、普通话、粤语、英语、日语和韩语验证通过，重复各样本形成跨段输入，均返回非空内容 |
| `final-life.log`、`final-switch.log`、`final-download.log` | 五轮启动退出、杀死子进程后重启、空配置公网下载并应用、损坏模型回滚、恢复后 SAPI 听写、暂停应用和恢复通过 |
| `final-auto.log` | 自动模式 20 条 SAPI 输入均返回非空。启动 6282 毫秒，识别返回中位数 326 毫秒、最高 425 毫秒。并发测试环境，仅供功能对照，未测松键到可见文字 |
| `final-corrupt.log`、`remove.log` | 隔离副本三种损坏场景均正确拦截，复原后可用。真实归档安装后处于保护列表时拒绝卸载，解除引用后清理成功 |

## 18 组验收的证据与缺口

`tests/test_models.py` 负责模型文件、资源与下载故障，`tests/test_model_switch.py` 用受控时钟和替身验证控制器与面板。`scripts/check_models.py` 使用源码客户端、离屏 Qt 和真实子进程，替换麦克风、全局热键及原版冲突检测。以下结果不代表已经在全新系统或真实桌面完成验收。

| 编号 | 覆盖情况 |
| --- | --- |
| 04-A | 已测首次无模型、环境变量、中文空格目录、重复路径、缺件、空文件和过期刷新结果。未做真实 ACL 拒读和原版迁移全流程 |
| 03-A | 已测失效目录下普通设置保存、非法规则、替换写入失败、列表独立保存与坏列表备份 |
| 03-B | 已测混合草稿部分保存和放弃、配置成功但列表失败后单独重试。未用实际文件选择器导入 |
| 01-A | 打包 worker 的六种语言模式、非默认 ITN、Top-K 100、长词表、5 秒分段及跨段输入均返回非空文本。未测自然人听写质量 |
| 01-B | 解码器单测覆盖静音空白和非空白索引越界。打包 worker 实测损坏权重、恢复后合成听写。未专门制作可加载的错配 ONNX |
| 01-C | 已测模拟端口、设备、热键、保存失败、暂停、超时晚到、退出，另测打包 worker 被终止后恢复和端口释放。真实设备故障与端口冲突仍待测 |
| 02-A | Qt 测试覆盖应用中重开、隐藏期间失败、修正后再开、草稿和错误保留 |
| 02-B | 已测主动放弃、忙时拒绝、过期回调与隐藏期间成功。已核对 Qt 100% / 模拟 150% 截图。仍需人工核对真实桌面缩放、长路径、取消与重开 |
| 04-B | 已测空间不足、取消、非法归档、错误摘要与续传。公网实测出现过中断和不完整响应，失败未安装。网络速度与可用性仍取决于上游 |
| 04-C | 已测安装凭据、受保护路径、额外文件、硬链接和外部目录拒绝。用真实压缩包在临时根目录安装并成功卸载。重解析点和二次确认还需人工复查 |
| 04-D | 真实公网下载、校验、安装、选用、应用、损坏候选恢复、SAPI 返回、暂停和恢复已用隔离面板验证。尚缺全新 Windows 环境、完整打包客户端、断网重启、真实麦克风和上屏 |
| 05-A | 构建前后均核对五份音频、六种映射及随包说明。最终 worker 完成六种模式验证。尚缺干净环境下完整桌面验收 |
| 05-B | 最终产物独立副本分别删除、截断及等长改写普通话样本，均返回程序资源错误，恢复原件后就绪。未在切换中途破坏真实程序资源 |
| 06-A | 已测受控时钟推移 35 秒仍能就绪，打包 worker 五轮生命周期通过。另在首次启动和自动重启各实等 35 秒再执行握手，两次均成功（`final-35s.log` 第一轮合计 83.82 秒）。真实 GUI 脚本联测待做 |
| 06-B | 受控时钟覆盖截止边界、迟到就绪及恢复再次超时。未等待实际双重 60 秒超时 |
| 06-C | 已测候选 35 秒时旧键未变、就绪后新键写盘。实际快捷键脚本尚未运行 |
| 06-D | 已测快捷键冲突、提交失败及恢复失败，未在真实热键脚本中注入两轮 35 秒延迟或丢失回执 |
| 06-E | 除进程替身单测外，另接入读取管道后不回执的真实测试子进程，60.01 秒超时并确认进程退出（`timeout.log`） |

现有默认发行目录的客户端正在运行，本次保留其进程、配置与音频设备。发行前仍须独占空闲测试桌面，执行 `scripts.check_windows`、`scripts.check_shortcuts` 和实际麦克风听写，核验松键到文字可见、冷启动与内存表现。重新打包须对新产物重复核验。
