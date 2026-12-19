import ast
import json
import os
from dataclasses import asdict, dataclass, fields, replace
from pathlib import Path

import regex

from core import models, online, catalog, profiles
from core.shortcut import Shortcut

RESTART = (
    "device",
    "key",
    "model",
    "enabled",
    "itn",
    "language",
    "port",
    "segment",
    "overlap",
    "top_k",
    "server_words",
)
ORDINARY = (
    "hold",
    "placement",
    "motion",
    "log_level",
    "hot",
    "hot_thresh",
    "hot_rule",
    "words",
    "replacements",
    "trash_punc",
    "trash_punc_thresh",
    "trash_punc_apps",
    "paste",
    "paste_apps",
    "format_spell",
    "traditional",
)

STORE = Path(os.environ["LOCALAPPDATA"]) / "CapsWriterPro" / "settings.json"


def offline_root():
    try:
        path = Path(STORE.with_name("offline-root.txt").read_text("utf-8-sig").strip())
        if path.is_absolute() and path.is_dir():
            return path
    except (OSError, ValueError):
        pass
    return Path.home() / "CapsWriter-Offline"


BASE = offline_root()
DEFAULT_MODEL = os.environ.get("CAPSWRITER_MODEL", "")
if not Path(DEFAULT_MODEL).is_absolute():
    DEFAULT_MODEL = str(BASE / "models" / "SenseVoice-Small" / "Sensevoice-Small-ONNX")
LANGUAGES = {
    "auto": "自动识别",
    "zh": "普通话",
    "yue": "粤语",
    "en": "英语",
    "ja": "日语",
    "ko": "韩语",
}
LOCALES = {"": "保持原文", "s2t": "标准繁体", "s2tw": "台湾繁体", "s2hk": "香港繁体"}


def rules(text):
    for i, line in enumerate(text.splitlines(), 1):
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        try:
            left, right = line.split(" = ", 1)
            if not left.strip():
                raise ValueError
            pattern = regex.compile(left.strip())
            target = right.strip().replace(r"\s", " ")
            pattern.sub(target, "", timeout=0.05)
        except Exception as exc:
            raise ValueError(f"替换规则第 {i} 行无效") from exc
        yield pattern, target


@dataclass(frozen=True)
class Settings:
    device: str = ""
    key: str = "caps_lock"
    hold: int = 300
    placement: str = "cursor"
    motion: str = "system"
    language: str = "auto"
    itn: bool = True
    model: str = DEFAULT_MODEL
    enabled: bool = True
    top_k: int = 8
    segment: int = 40
    overlap: int = 5
    port: int = 0
    log_level: str = "INFO"
    hot: bool = True
    hot_thresh: float = 0.85
    hot_rule: bool = True
    words: str = ""
    server_words: str = ""
    replacements: str = ""
    trash_punc: str = "，。,."
    trash_punc_thresh: int = 8
    trash_punc_apps: str = ""
    paste: bool = False
    paste_apps: str = ""
    format_spell: bool = False
    traditional: str = ""

    def validate(self, model=True):
        defaults = Settings()
        if any(
            type(getattr(self, f.name)) is not type(getattr(defaults, f.name))
            for f in fields(self)
        ):
            raise ValueError("配置值类型错误")
        Shortcut.parse(self.key)
        if (
            self.placement not in ("cursor", "input", "center")
            or self.motion not in ("system", "normal", "reduced")
            or self.language not in LANGUAGES
            or self.traditional not in LOCALES
            or self.log_level not in ("INFO", "WARNING", "ERROR")
        ):
            raise ValueError("不支持的选项")
        # Only the original SenseVoice engine consumes the stored overlap.
        kind = (
            catalog.parts(self.model)[1]
            if self.model and not online.is_online(self.model)
            else None
        )
        if not (
            100 <= self.hold <= 2000
            and 1 <= self.top_k <= 100
            and 5 <= self.segment <= 120
            and 0 <= self.overlap < (self.segment if kind == "F" else 120)
            and 0 <= self.port <= 65535
            and 0.5 <= self.hot_thresh <= 1
            and 0 <= self.trash_punc_thresh <= 999
        ):
            raise ValueError("数值越界，重叠时间须短于分段")
        list(rules(self.replacements))
        if self.model.startswith("cloud:"):
            profiles.file_for(self.model)
        if model and self.enabled:
            if online.is_online(self.model):
                online.validate(self.model)
            else:
                models.validate(self.model)
        return self

    @classmethod
    def load(cls, path=STORE):
        try:
            return cls(**json.loads(path.read_text("utf8"))).validate(False)
        except (OSError, TypeError, ValueError):
            return cls()

    def changed_service(self, other):
        return any(getattr(self, k) != getattr(other, k) for k in RESTART)

    def save(self, path=STORE):
        self.validate()
        self._save_validated(path)

    def _save_validated(self, path=STORE):
        """Persist this immutable snapshot after validate() has succeeded."""
        models.atomic_json(path, asdict(self))

    def save_ordinary(self, draft, path=STORE):
        updated = replace(self, **{k: getattr(draft, k) for k in ORDINARY}).validate(
            False
        )
        models.atomic_json(path, asdict(updated))
        return updated

    def export(self, path):
        self.validate(False)
        target = path.resolve()
        if (
            target.is_relative_to(profiles.directory().resolve())
            or target == catalog.registry().resolve()
            or any(
                target.is_relative_to(Path(catalog.path(p)).resolve())
                for p in (*catalog.locations()["items"], *models.read_list()[0])
            )
            or target
            in (STORE.resolve(), models.LIST.resolve(), online.CONFIG.resolve())
            or ":" in target.name
            or target.is_relative_to(offline_root().resolve())
            or models.managed(path.absolute(), resolve=True)
            or (
                self.model
                and not online.is_online(self.model)
                and target.is_relative_to(Path(catalog.path(self.model)).resolve())
            )
            or target.name.casefold() in {name.casefold() for name in models.FILES}
        ):
            raise ValueError("请另选配置和模型目录外的文件")
        models.atomic_json(path, asdict(self))

    def import_legacy(self, root):
        # Never execute imported Python or commands from a legacy installation.
        raw = {}
        for filename in ("config_client.py", "config_server.py"):
            for group in ast.parse((root / filename).read_text("utf-8-sig")).body:
                if not isinstance(group, ast.ClassDef) or group.name not in (
                    "ClientConfig",
                    "ServerConfig",
                    "SenseVoiceArgs",
                ):
                    continue
                for node in group.body:
                    if isinstance(node, ast.Assign) and isinstance(
                        node.targets[0], ast.Name
                    ):
                        try:
                            raw[node.targets[0].id] = ast.literal_eval(node.value)
                        except (ValueError, TypeError):
                            continue
        values = {
            k: raw[k]
            for k in (
                "hot",
                "hot_thresh",
                "hot_rule",
                "trash_punc",
                "trash_punc_thresh",
                "paste",
                "format_spell",
                "top_k",
                "itn",
            )
            if k in raw
        }
        for k in ("paste_apps", "trash_punc_apps"):
            if k in raw:
                values[k] = ", ".join(raw[k])
        for k, old in (("segment", "mic_seg_duration"), ("overlap", "mic_seg_overlap")):
            if old in raw:
                values[k] = int(raw[old])
        if "threshold" in raw:
            values["hold"] = round(raw["threshold"] * 1000)
        for key in raw.get("shortcuts", []):
            if key.get("enabled") and isinstance(key.get("key"), str):
                try:
                    values["key"] = Shortcut.parse(key["key"]).name
                except ValueError:
                    continue
                break
        lid = raw.get("language", "auto")
        values["language"] = dict(
            zip(
                ["chinese", "english", "japanese", "korean", "cantonese"],
                ["zh", "en", "ja", "ko", "yue"],
            )
        ).get(lid, lid or "auto")
        values["traditional"] = (
            {"zh-hk": "s2hk", "zh-tw": "s2tw"}.get(raw.get("traditional_locale"), "s2t")
            if raw.get("traditional_convert")
            else ""
        )
        for k, name in (
            ("words", "hot.txt"),
            ("server_words", "hot-server.txt"),
            ("replacements", "hot-rule.txt"),
        ):
            if (root / name).is_file():
                values[k] = (root / name).read_text("utf-8-sig")
        return replace(self, **values).validate(False)
