"""Shared startup budget and allow-listed worker protocol."""

from core.probe import REPAIR

# Isolation scripts import TIMEOUT before setting their temporary LOCALAPPDATA.
ONLINE_CONFIG_ERROR = "请在模型管理中重新保存 OpenAI API 密钥"
TIMEOUT = 60
WIRE = (
    "model",
    "language",
    "itn",
    "segment",
    "overlap",
    "top_k",
    "server_words",
    "port",
)
MAX_OPTIONS = 8 << 20
ERRORS = {
    "config": "识别进程启动参数无效",
    "online": ONLINE_CONFIG_ERROR,
    "load": "模型加载失败，请检查文件版本和目录",
    "resource": REPAIR,
    "validate": "模型语音验证失败，请检查解码器与分词器是否匹配",
    "port": "识别端口不可用，请检查端口设置",
}
