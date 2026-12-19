"""Pinned CPU model manifests and immutable local selections."""

import json
import os
from pathlib import Path

NAMES = {
    "F": "SenseVoice Small",
    "P": "Paraformer Small INT8",
    "W": "Whisper Tiny INT8",
    "S": "SenseVoice INT8",
    "Z": "Zipformer CTC Small INT8",
}
LANG = {"P": "中英", "W": "多语种", "S": "中英粤日韩", "Z": "中文"}
PACKS = {
    "P": {
        "source": "https://huggingface.co/csukuangfj/sherpa-onnx-paraformer-zh-small-2024-03-09/resolve/63ddc3cd0f2810b68289a7b3876e62ef5d53d6df/",
        "files": {
            "model.int8.onnx": (
                81828675,
                "3ef6c19369b912f7caf3cef8e545c5ccd1a33d9d7ec792a46668dc41c4b229ec",
            ),
            "tokens.txt": (
                75352,
                "4b2d964e18b9cf139b473003b6698fb2ed9a2a5ec55b93daa677b28f578897aa",
            ),
        },
    },
    "W": {
        "source": "https://huggingface.co/csukuangfj/sherpa-onnx-whisper-tiny/resolve/65176e2deb88badc814a94058666cadccc29b61c/",
        "files": {
            "tiny-encoder.int8.onnx": (
                12937772,
                "d24fb083ae3b1041fc24e97971d60e280c9342201fbb67b0ab428a8b4a51a434",
            ),
            "tiny-decoder.int8.onnx": (
                89855401,
                "d2fece8dd42771f1df975c6c0445770d0c292bf7547c2cae04a6c0cc57540925",
            ),
            "tiny-tokens.txt": (
                816730,
                "b34b360dbb493e781e479794586d661700670d65564001f23024971d1f2fa126",
            ),
        },
    },
    "S": {
        "source": "https://huggingface.co/csukuangfj/sherpa-onnx-sense-voice-zh-en-ja-ko-yue-int8-2025-09-09/resolve/355f4d4884d8afd08aef04b9007a8556d7b463b2/",
        "files": {
            "model.int8.onnx": (
                237115547,
                "12ca1a2ae7ecf3e0019ef2822307ee0b5cadc9196569e379b4c4026f8205276d",
            ),
            "tokens.txt": (
                315894,
                "f449eb28dc567533d7fa59be34e2abca8784f771850c78a47fb731a31429a1dc",
            ),
        },
    },
    "Z": {
        "source": "https://huggingface.co/csukuangfj/sherpa-onnx-zipformer-ctc-small-zh-int8-2025-07-16/resolve/220fccc064f49a904d0db9500e4d7e50a9da2490/",
        "files": {
            "model.int8.onnx": (
                62666860,
                "32e5f17cc9a77d480f8d94bda97b7cc7a40965b6651b35385813f561a74129c8",
            ),
            "tokens.txt": (
                13366,
                "6fed8c6c248516f38e7faa19404b57413e8ce259f1cbc1fa4aebc86eac32fdfd",
            ),
            "bbpe.model": (
                255180,
                "503204e0690eff065e30d0e01898c9ab06d0e6dc376a741eb6846198f95b2f82",
            ),
        },
    },
}


def files(engine):
    from core import models

    return models.FILES if engine == "F" else PACKS[engine]["files"]


def selection(path, engine, names=(), label=""):
    folder = Path(path)
    names = list(names or files(engine))
    if (
        not folder.is_absolute()
        or len(names) != len(files(engine))
        or len(set(map(os.path.normcase, names))) != len(names)
        or any(
            not n
            or Path(n).name != n
            or ":" in n
            or os.path.isreserved(n)
            or Path(n).suffix.lower() != Path(expected).suffix.lower()
            for n, expected in zip(names, files(engine))
        )
        or not isinstance(label, str)
        or len(label) > 80
    ):
        raise ValueError("模型目录或文件名无效")
    if engine == "F" and names == list(files("F")) and not label:
        return str(folder)
    return "local:" + json.dumps(
        [str(folder), engine, names, label], ensure_ascii=False, separators=(",", ":")
    )


def parts(value):
    if not str(value).startswith("local:"):
        return str(value), "F", list(files("F")), ""
    try:
        path, engine, names, label = json.loads(value[6:])
        if engine not in NAMES or selection(path, engine, names, label) != value:
            raise ValueError
        return path, engine, names, label
    except Exception:
        raise ValueError("模型文件映射无效") from None


def path(value):
    return parts(value)[0]


def title(value):
    if not value:
        return "未选用模型"
    _, engine, _, label = parts(value)
    return label or NAMES[engine]


def key(value):
    from core import models

    p, e, n, _ = parts(value)
    return models.identity(p), e, tuple(map(os.path.normcase, n))


def registry():
    from core import models

    return models.LIST.with_name("locations.json")


def locations(strict=False):
    try:
        doc = json.loads(registry().read_text("utf8"))
        if not isinstance(doc, dict) or any(
            not isinstance(doc.get(k), list) for k in ("items", "roots")
        ):
            raise ValueError
        if not all(
            isinstance(s, str) and Path(s).is_absolute()
            for s in [doc["root"], *doc["roots"]]
        ):
            raise ValueError
        for s in doc["items"]:
            if not isinstance(s, str) or not Path(path(s)).is_absolute():
                raise ValueError
        records = doc.setdefault("installed", [])
        if not isinstance(records, list) or any(
            not isinstance(x, str)
            or not x.startswith("local:")
            or parts(x)[1] not in PACKS
            for x in records
        ):
            raise ValueError
        return doc
    except FileNotFoundError:
        pass
    except (ValueError, OSError, KeyError, TypeError):
        if strict:
            raise ValueError("位置记录异常，已保留原文件")
    from core import models

    return dict(root=str(models.ROOT), roots=[], items=[], installed=[])


def root():
    return Path(locations()["root"])


def remember(folder, default=False):
    from core import models

    folder = Path(folder)
    models.check_destination(folder)
    doc = locations(True)
    if default:
        doc["root"] = str(folder)
    if str(folder) not in doc["roots"]:
        doc["roots"].append(str(folder))
    models.atomic_json(registry(), doc)


def register(value, remove=False):
    from core import models

    doc = locations(True)
    if remove:
        doc["items"].remove(value)
    else:
        for old in doc["items"]:
            if key(old) == key(value):
                return old
        doc["items"].append(value)
    models.atomic_json(registry(), doc)
    return value


def known_roots():
    from core import models

    return {models.ROOT, *map(Path, locations()["roots"])}


def record_install(folder, kind, remove=False):
    from core import models

    if kind == "F":
        return
    item = selection(folder, kind)
    info = locations(True)
    if remove and item in info["installed"]:
        info["installed"].remove(item)
    elif not remove and item not in info["installed"]:
        info["installed"].append(item)
    else:
        return
    models.atomic_json(registry(), info)


def installed():
    from core import models

    seen = set()
    for folder in known_roots():
        for engine in PACKS:
            p = folder / NAMES[engine]
            if models.owned(p):
                value = selection(p, engine)
                seen.add(value)
                yield value
    for value in locations()["installed"]:
        if value not in seen:
            yield value


def inspect(value):
    p, e, n, _ = parts(value)
    errors = []
    size = 0
    for name in n:
        f = Path(p) / name
        try:
            if f.is_symlink() or f.is_junction() or not f.is_file():
                raise OSError
            with f.open("rb") as stream:
                if not stream.read(1):
                    errors.append("空文件 " + name)
                size += os.fstat(stream.fileno()).st_size
        except OSError:
            errors.append("缺少或无法读取 " + name)
    return errors, size
