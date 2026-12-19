"""Local encrypted transcription profiles. No executable templates."""

import base64
import http.client
import ipaddress
import json
import re
import secrets
import socket
import urllib.parse as url
import uuid

import win32crypt

PRESETS = {
    "silicon": (
        "硅基流动 · SenseVoice",
        "https://api.siliconflow.cn/v1/audio/transcriptions",
        "FunAudioLLM/SenseVoiceSmall",
    ),
    "groq": (
        "Groq · Whisper Turbo",
        "https://api.groq.com/openai/v1/audio/transcriptions",
        "whisper-large-v3-turbo",
    ),
    "qwen": (
        "百炼 · Qwen3 ASR",
        "https://{workspace}.cn-beijing.maas.aliyuncs.com/compatible-mode/v1/chat/completions",
        "qwen3-asr-flash",
    ),
    "custom": ("自定义转写", "", ""),
}


def initial(provider):
    name, address, model = PRESETS[provider]
    body = {"model": "$model", "file": "$file"}
    if provider == "groq":
        body.update(language="$language", response_format="json")
    if provider == "qwen":
        body = {
            "model": "$model",
            "stream": False,
            "messages": [
                {
                    "role": "user",
                    "content": [
                        {"type": "input_audio", "input_audio": {"data": "$uri"}}
                    ],
                }
            ],
            "asr_options": {"language": "$language", "enable_itn": False},
        }
    return dict(
        name=name,
        url=address,
        model=model,
        auth="Bearer",
        key="",
        mode="JSON" if provider == "qwen" else "multipart",
        body=body,
        headers={},
        query={},
        fields=[],
        result="choices[0].message.content" if provider == "qwen" else "text",
        provider=provider,
        language_map={},
        success={},
        tested=False,
    )


def directory():
    from core import online

    return online.CONFIG.parent / "providers"


def file_for(ref):
    if not re.fullmatch("cloud:[0-9a-f]{32}", ref):
        raise ValueError("线上模型标识无效")
    return directory() / (ref[6:] + ".json")


def load(ref):
    try:
        _, blob = win32crypt.CryptUnprotectData(
            base64.b64decode(json.loads(file_for(ref).read_bytes())),
            None,
            None,
            None,
            1,
        )
        data = json.loads(blob)
        if data.pop("ref") != ref:
            raise ValueError
        return data
    except Exception:
        raise ValueError("线上配置缺失或无法解密，请重新配置") from None


def save(data, ref=None):
    from core.models import atomic_json

    check(data)
    if ref:
        old = load(ref)
        if any(old.get(k) != v for k, v in data.items() if k not in ("key", "tested")):
            ref = None
    ref = ref or "cloud:" + uuid.uuid4().hex
    blob = win32crypt.CryptProtectData(
        json.dumps(dict(data, ref=ref)).encode(), "CapsWriterPro", None, None, None, 1
    )
    atomic_json(file_for(ref), base64.b64encode(blob).decode())
    return ref


def all_items():
    for p in directory().glob("*.json"):
        ref = "cloud:" + p.stem
        try:
            yield ref, load(ref)
        except ValueError:
            yield ref, None


class PublicHTTPS(http.client.HTTPSConnection):
    def connect(self):
        infos = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        for _, _, _, _, addr in infos:
            ip = ipaddress.ip_address(addr[0])
            if (
                not ip.is_global
                or ip.is_multicast
                or ip.is_reserved
                or getattr(ip, "ipv4_mapped", None)
            ):
                raise OSError("仅支持公网地址")
        for family, kind, proto, _, addr in infos:
            try:
                with socket.socket(family, kind, proto) as raw:
                    raw.settimeout(self.timeout)
                    raw.connect(addr)
                    self.sock = self._context.wrap_socket(
                        raw, server_hostname=self.host
                    )
                    return
            except OSError:
                continue
        raise OSError("连接失败")


def path_value(obj, path):
    if not re.fullmatch(r"[\w-]+(?:\[\d+\]|\.[\w-]+)*", path):
        raise ValueError("返回字段路径无效")
    for name, index in re.findall(r"([\w-]+)|\[(\d+)\]", path):
        obj = obj[int(index)] if index else obj[name]
    return obj


def result(data, body):
    if not data["result"]:
        if data["success"]:
            raise ValueError("纯文本不可设置业务状态字段")
        return body.decode("utf8").strip()
    obj = json.loads(body)
    for k, v in data["success"].items():
        actual = path_value(obj, k)
        if type(actual) is not type(v) or actual != v:
            raise ValueError("接口返回失败")
    text = path_value(obj, data["result"])
    if not isinstance(text, str):
        raise ValueError("目标字段不是字符串")
    return text.strip()


def header_name(key):
    if (
        not re.fullmatch(r"[a-zA-Z][a-zA-Z0-9_-]{0,63}", key)
        or key.lower()
        in (
            "host",
            "content-length",
            "content-type",
            "transfer-encoding",
            "connection",
            "cookie",
            "authorization",
            "upgrade",
            "te",
            "trailer",
            "expect",
            "accept-encoding",
        )
        or key.lower().startswith("proxy-")
    ):
        raise ValueError("请求头名称非法或由程序管理")


def check(d):
    if not d["name"].strip() or len(d["name"]) > 80:
        raise ValueError("请填写模型名称（最多 80 字）")
    u = url.urlsplit(d["url"])
    if (
        u.scheme != "https"
        or not u.hostname
        or u.username is not None
        or u.fragment
        or u.query
        or u.port == 0
        or "\\" in d["url"]
        or not d["url"].isascii()
        or any(ord(c) <= 32 for c in d["url"])
        or "{" in u.netloc
        or "%" in u.netloc
    ):
        raise ValueError("请填完整公网 HTTPS 地址，查询参数请单独填写")
    if d["key"] and d["key"] in u.path.split("/"):
        raise ValueError("请勿将密钥写入接口地址")
    if d["auth"] != "无":
        if not re.fullmatch(r"[!-~]+", d["key"]):
            raise ValueError("请填写有效密钥")
        if d["auth"] != "Bearer":
            header_name(d["auth"])
    if d["result"] and not re.fullmatch(r"[\w-]+(?:\[\d+\]|\.[\w-]+)*", d["result"]):
        raise ValueError("文本路径无效")
    if not all(isinstance(d[k], dict) for k in ("headers", "query", "success", "body")):
        raise ValueError("请求体与参数需要 JSON 对象")
    if any(
        k.lower().replace("-", "_")
        in {"key", "api_key", "token", "access_token", "authorization", "secret"}
        for k in d["query"]
    ):
        raise ValueError("密钥请通过鉴权头发送")
    for k in d["headers"]:
        header_name(k)
        if k.lower() == d["auth"].lower():
            raise ValueError("鉴权头重复")
    if len({k.lower() for k in d["headers"]}) != len(d["headers"]):
        raise ValueError("请求头重复")
    if d["mode"] not in ("multipart", "WAV", "JSON"):
        raise ValueError("未知请求类型")
    if (
        d["mode"] != "WAV"
        and '"$model"' in json.dumps(d["body"])
        and not d["model"].strip()
    ):
        raise ValueError("请填写模型 ID 或删除请求体中的 $model")
    mapping = d.get("language_map", {})
    if not isinstance(mapping, dict) or any(
        not isinstance(v, str) for v in mapping.values()
    ):
        raise ValueError("语言映射需要字符串键值")
    if d["success"] and not d["result"]:
        raise ValueError("纯文本不可设置业务状态字段")
    if any(not re.fullmatch(r"[\w-]+(?:\[\d+\]|\.[\w-]+)*", k) for k in d["success"]):
        raise ValueError("业务状态路径无效")
    request(d, b"sample", "zh")
    return u


def request(d, wav, language):
    from core.online import Error

    u = url.urlsplit(d["url"])
    provider = d["provider"]
    lang = (
        None
        if language == "auto"
        or language == "yue"
        and (provider == "groq" or u.hostname == "api.openai.com")
        else language
    )
    lang = d.get("language_map", {}).get(language, lang) or None
    values = {"$model": d["model"], "$language": lang}
    secrets_in_headers = {}
    for field in d["fields"]:
        name = field["name"]
        v = field["value"]
        if (
            not re.fullmatch(r"[a-zA-Z]\w*", name)
            or "$" + name in values
            or "$" + name in secrets_in_headers
            or name in ("file", "uri", "base64", "key")
        ):
            raise ValueError("字段名无效或重复")
        if field.get("required") and v in ("", None):
            raise ValueError("必填项为空")
        if field.get("type") == "密文":
            if field.get("default") or "$" + name not in d["headers"].values():
                raise ValueError("密文字段不能设默认值，且只能映射到指定请求头")
            secrets_in_headers["$" + name] = v or None
        elif (
            field.get("type") == "下拉"
            and v
            and v not in field["options"].replace("，", ",").split(",")
        ):
            raise ValueError("请选择有效选项")
        elif field.get("type") == "数字" and v != "" and field.get("options"):
            try:
                lo, hi = map(float, field["options"].replace("，", ",").split(","))
            except ValueError:
                raise ValueError("请用逗号分隔数字上下限") from None
            if not lo <= v <= hi:
                raise ValueError("数值超出范围")
        if "$" + name not in secrets_in_headers:
            values["$" + name] = None if v == "" else v

    def expand(obj):
        if isinstance(obj, dict):
            return {k: x for k, v in obj.items() if (x := expand(v)) is not None}
        if isinstance(obj, list):
            return [x for v in obj if (x := expand(v)) is not None]
        if isinstance(obj, str) and obj.startswith("$"):
            if obj not in values:
                raise ValueError("未定义的变量")
            return values[obj]
        return obj

    values.update(secrets_in_headers)
    headers = {k: str(v) for k, v in expand(d["headers"]).items()}
    for var in secrets_in_headers:
        del values[var]
    if any(not v.isascii() or not v.isprintable() for v in headers.values()):
        raise ValueError("请求头值不合法")
    if d["auth"] == "Bearer":
        headers["Authorization"] = "Bearer " + d["key"]
    elif d["auth"] != "无":
        headers[d["auth"]] = d["key"]
    query = url.urlencode(expand(d["query"]), doseq=True)
    path = (u.path or "/") + ("?" + query if query else "")
    if len(path) > 8192:
        raise ValueError("请求地址过长")
    mode = d["mode"]
    if mode == "WAV":
        body = wav
        mime = "audio/wav"
    elif mode == "JSON":
        text = json.dumps(d["body"])
        if text.count('"$uri"') + text.count('"$base64"') != 1:
            raise ValueError("JSON 需要一个 $uri 或 $base64 音频字段")
        encoded = base64.b64encode(wav).decode()
        values.update({"$base64": encoded, "$uri": "data:audio/wav;base64," + encoded})
        body = json.dumps(
            expand(d["body"]), ensure_ascii=False, allow_nan=False
        ).encode()
        mime = "application/json"
        if len(body) > (10000000 if provider == "qwen" else 35000000):
            raise Error("size")
    else:
        if list(d["body"].values()).count("$file") != 1:
            raise ValueError("表单需要一个 $file 音频文件")
        boundary = secrets.token_hex(24)
        parts = []
        for k, v in d["body"].items():
            if not re.fullmatch(r"[\w.\[\]-]+", k):
                raise ValueError("表单参数名无效")
            prefix = f'--{boundary}\r\nContent-Disposition: form-data; name="{k}"'
            if v == "$file":
                parts.extend(
                    [
                        (
                            prefix
                            + '; filename="speech.wav"\r\nContent-Type: audio/wav\r\n\r\n'
                        ).encode(),
                        wav,
                        b"\r\n",
                    ]
                )
            else:
                val = expand(v)
                for x in val if isinstance(val, list) else [val]:
                    if x is not None:
                        parts.append(
                            (
                                prefix
                                + "\r\n\r\n"
                                + (x if isinstance(x, str) else json.dumps(x))
                                + "\r\n"
                            ).encode()
                        )
        body = b"".join(parts + [f"--{boundary}--\r\n".encode()])
        mime = "multipart/form-data; boundary=" + boundary
    headers["Content-Type"] = mime
    return path, headers, body
