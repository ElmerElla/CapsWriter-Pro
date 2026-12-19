"""Pinned build inputs, independent of the user's model directory."""

import hashlib
from pathlib import Path

ROOT = Path(__file__).with_name("probes")
NOTICE = "f797c27d40ea91511ddea7463b0eac4c73cdd1a5b579e726d79cf0888ef40fce"
FILES = {
    "zh": (93316, "effe69242487084e5702118ac325263f6eff72736d0e059a6a0716616225aeba"),
    "en": (60288, "b52dbb9be315fb5ddb8f615a0d7b3ba815613fe5a657d8a6b257ca4236b354e2"),
    "ja": (61786, "1cefe899901fc2291e708f12c1d521b1f96e4020effa0c91a39313397f8a3ee3"),
    "ko": (89660, "2967569bc2f2486b5d7b7db7c608937d902b2438efefeefdb632d1e23450b434"),
    "yue": (75616, "272edfd50f07376ea58a346b5311f10aa6a5405d780503a8aa6887e32e844f30"),
}
REPAIR = "程序验证语音缺失或损坏，请从可信渠道重新获取同版本完整程序包，完整解压或重装后重试。无需重新下载模型。"


def read(language, root=None):
    root = root or ROOT
    try:
        name = "zh" if language == "auto" else language
        size, digest = FILES[name]
        notice = (root / "NOTICE.txt").read_bytes().replace(b"\r\n", b"\n")
        with (root / (name + ".pcm")).open("rb") as f:
            data = f.read(size + 1)
        if (
            hashlib.sha256(notice).hexdigest() == NOTICE
            and len(data) == size
            and hashlib.sha256(data).hexdigest() == digest
        ):
            return data
    except (KeyError, OSError):
        pass
    raise ValueError(REPAIR)
