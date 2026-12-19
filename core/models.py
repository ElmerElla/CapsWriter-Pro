"""Pinned opt-in downloads and verified installation receipts."""

from core import catalog

import hashlib
import http.client
import json
import os
import shutil
import stat
import tempfile
import urllib.request
import uuid
import zipfile
from pathlib import Path

FILES = {
    "SenseVoice-Encoder.fp16.onnx": (
        447453789,
        "59095f00f833ed4a6027a1128504c3694f51b886cc55efc3b6d3b8e6baf27e1b",
    ),
    "SenseVoice-CTC.fp16.onnx": (
        25711621,
        "8d04f148582a360b64ab34983673b8fda4d8bcd60a7f7c1ba48557945edf7bb9",
    ),
    "tokenizer.bpe.model": (
        377341,
        "aa87f86064c3730d799ddf7af3c04659151102cba548bce325cf06ba4da4e6a8",
    ),
}
VERSION = "415404578"
URL = "https://github.com/HaujetZhao/CapsWriter-Offline/releases/download/models/Sensevoice-Small-ONNX.zip"
ARCHIVE = (
    433798984,
    "3948b5761f12db1c01d7a7e596294b43b0316aa5c7a8df77981e78573997dcbb",
)
PREFIX = "Sensevoice-Small-ONNX/"
INSTALLED = sum(size for size, _ in FILES.values())
NEEDED = INSTALLED + ARCHIVE[0] + 16 * 1024**2
NAME = "SenseVoice Small"
OFFLINE_MODEL = Path("models") / "SenseVoice-Small" / "Sensevoice-Small-ONNX"
HOME = Path(os.environ["LOCALAPPDATA"]) / "CapsWriterPro"
ROOT = HOME / "models"
LIST = HOME / "models.json"
RECEIPT = ".installation"
UNSAFE = "无法确认安装归属或目录已变更，已拒绝操作"


def target():
    return catalog.root() / NAME


def _legacy_root():
    return ROOT.with_name("packages")


def managed(path, *, resolve=False):
    """Keep GUI checks lexical. Background callers can also check physical aliases."""
    if not path or not Path(path).is_absolute():
        return False
    candidate = Path(os.path.normpath(path))
    roots = (
        ROOT,
        _legacy_root(),
        *(
            r / n
            for r in catalog.known_roots()
            if r != ROOT
            for n in catalog.NAMES.values()
        ),
    )
    if any(candidate.is_relative_to(root) for root in roots):
        return True
    if resolve:
        actual = Path(path).resolve()
        return any(actual.is_relative_to(root.resolve()) for root in roots)
    return False


def atomic_json(path, obj):
    path.parent.mkdir(exist_ok=True, parents=True)
    name = None
    try:
        with tempfile.NamedTemporaryFile(
            "w", encoding="utf8", dir=path.parent, delete=False
        ) as temp:
            name = Path(temp.name)
            json.dump(obj, temp, ensure_ascii=False, indent=2)
        name.replace(path)
    finally:
        if name is not None:
            name.unlink(missing_ok=True)


def identity(path):
    try:
        return os.path.normcase(os.path.realpath(path))
    except (OSError, ValueError):
        return os.path.normcase(os.path.abspath(path))


def inspect(path):
    errors, size = [], 0
    if not path or "\0" in str(path) or not Path(path).is_absolute():
        return ["请选择模型目录的绝对路径"], 0
    for name in FILES:
        try:
            with (Path(path) / name).open("rb") as f:
                if not f.read(1):
                    errors.append("空文件 " + name)
                size += os.fstat(f.fileno()).st_size
        except (FileNotFoundError, NotADirectoryError):
            errors.append("缺少 " + name)
        except (OSError, ValueError):
            errors.append("不可读 " + name)
    return errors, size


def validate(path):
    errors, _ = (
        catalog.inspect(path) if str(path).startswith("local:") else inspect(path)
    )
    if errors:
        raise ValueError("；".join(errors))


def unique(paths):
    seen = set()
    result = []
    for p in paths:
        if not isinstance(p, str) or "\0" in p or not Path(p).is_absolute():
            raise ValueError("模型目录需要绝对路径")
        # Reading the local catalog must not access the listed volumes.
        # Physical aliases are merged during background discovery.
        key = Path(os.path.normpath(p))
        if key not in seen:
            seen.add(key)
            result.append(os.path.normpath(p))
    return result


def read_list():
    try:
        doc = json.loads(LIST.read_text("utf8"))
        if (
            not isinstance(doc, dict)
            or doc.get("version") != 1
            or not isinstance(doc.get("paths"), list)
        ):
            raise ValueError
        return unique(doc["paths"]), False
    except FileNotFoundError:
        return [], False
    except (ValueError, OSError):
        return [], True


def save_list(paths, protected=()):
    paths = unique(paths)
    old, bad = read_list()
    if {Path(p) for p in protected if p} & (
        set(map(Path, old)) - set(map(Path, paths))
    ):
        raise ValueError("请先切换或取消选择受保护的模型")
    if bad:
        shutil.copyfile(LIST, LIST.with_name("models-" + uuid.uuid4().hex + ".bak"))
    atomic_json(LIST, {"version": 1, "paths": paths})


def display(size):
    return "未知" if size is None else f"{size / 1024**2:,.1f} MiB"


def allocated(folder):
    import ctypes
    from ctypes import wintypes

    get_size = ctypes.WinDLL("kernel32", use_last_error=True).GetCompressedFileSizeW
    get_size.argtypes = (wintypes.LPCWSTR, ctypes.POINTER(wintypes.DWORD))
    get_size.restype = wintypes.DWORD
    total = 0
    seen = set()
    try:
        for path in folder.iterdir():
            info = path.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
            ):
                return None
            if info.st_ino in seen:
                continue
            seen.add(info.st_ino)
            high = wintypes.DWORD()
            low = get_size(str(path), ctypes.byref(high))
            if low == 0xFFFFFFFF:
                return None
            total += (high.value << 32) + low
        return total
    except OSError:
        return None


def check_destination(folder):
    folder = Path(folder)
    if (
        not folder.is_absolute()
        or folder == folder.parent
        or str(folder).startswith("\\\\")
        or ".." in folder.parts
    ):
        raise ValueError("请选择本机磁盘中的文件夹")
    for directory in [folder, *folder.parents]:
        if (
            directory.is_junction()
            or directory.is_symlink()
            or (directory / RECEIPT).is_file()
        ):
            raise ValueError(UNSAFE)
    import sys

    if getattr(sys, "frozen", False) and folder.is_relative_to(
        Path(sys.executable).parent
    ):
        raise ValueError("不能将模型保存在程序安装目录中")
    if folder != ROOT:
        refs = [*catalog.locations()["items"], *read_list()[0]]
        if any(folder.is_relative_to(Path(catalog.path(v))) for v in refs):
            raise ValueError("不能下载到已登记模型内部")
    if folder != ROOT and (folder.is_relative_to(HOME) or HOME.is_relative_to(folder)):
        raise ValueError("不能选择程序配置位置")
    _check_root(folder)


def check_root():
    check_destination(catalog.root())


def _check_root(root):
    from core.settings import offline_root

    for directory in (root.parent, root):
        try:
            info = directory.lstat()
        except FileNotFoundError:
            continue
        if (
            not stat.S_ISDIR(info.st_mode)
            or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(UNSAFE)
    original = offline_root().resolve()
    actual = root.resolve()
    if original.is_relative_to(actual):
        raise ValueError("不能选择原版安装目录或其上级目录，请选择独立的子文件夹")
    # Protect the bundled model, not unrelated download folders beside it.
    if actual.is_relative_to(original / OFFLINE_MODEL.parent):
        raise ValueError("不能下载到原版模型内部，请选择其他文件夹")


def available(folder=None):
    folder = folder or catalog.root()
    check_destination(folder)
    while not folder.exists():
        if folder.parent == folder:
            raise ValueError("目标盘不可用")
        folder = folder.parent
    return shutil.disk_usage(folder).free


def download(cancelled, url=None, size=None):
    """Resume a short response only within this installation, always rehash the entire stream."""
    import re
    import time

    size = size or ARCHIVE[0]
    deadline = time.monotonic() + 30 * 60
    offset = stalls = 0

    def check():
        if cancelled():
            raise ValueError("已取消安装")
        if time.monotonic() >= deadline:
            raise ValueError("下载超时，请重新下载")

    # Bound the total number of connections as well as consecutive stalls.
    for _ in range(64):
        check()
        start = offset
        headers = {"Range": f"bytes={offset}-"} if offset else {}
        if url and size > 8000000:
            headers = {"Range": f"bytes={offset}-{min(offset + 7999999, size - 1)}"}
        request = urllib.request.Request(url or URL, headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=10) as stream:
                if not stream.geturl().startswith("https://"):
                    raise ValueError("下载地址不安全")
                end = size
                partial = getattr(stream, "status", None) == 206
                if offset and not partial:
                    raise ValueError("连接中断，服务器不支持续传，请重新下载")
                if partial:
                    match = re.fullmatch(
                        rf"bytes {offset}-([0-9]+)/{size}",
                        stream.headers.get("Content-Range", ""),
                    )
                    if not match:
                        raise ValueError("服务器返回的续传范围错误")
                    end = int(match[1]) + 1
                    if not offset < end <= size:
                        raise ValueError("服务器返回的续传范围错误")
                while offset < end:
                    check()
                    # A single buffered read gives cancellation a chance on slow links.
                    block = stream.read1(min(256 * 1024, end - offset))
                    if not block:
                        break
                    offset += len(block)
                    yield block
                check()
                if offset == end and stream.read(1):
                    raise ValueError("下载文件超出清单大小或续传范围")
                if offset == size:
                    return
        except (OSError, http.client.HTTPException):
            if offset == size:
                raise
        check()
        stalls = stalls + 1 if offset - start < 64 * 1024 else 0
        if stalls >= 3:
            break
    raise ValueError("下载不完整，请重新下载")


def transfer(chunks, target, spec, cancelled, progress):
    size, sha = spec
    digest = hashlib.sha256()
    count = 0
    with target.open("xb") as dest:
        for chunk in chunks:
            if cancelled():
                raise ValueError("已取消安装")
            count += len(chunk)
            if count > size:
                raise ValueError("下载文件超出清单大小")
            dest.write(chunk)
            digest.update(chunk)
            progress(count)
    if count != size or digest.hexdigest() != sha:
        raise ValueError("大小或 SHA-256 校验失败，请重新下载")


def extract(archive, directory, cancelled, progress):
    with zipfile.ZipFile(archive) as z:
        expected = {PREFIX, *(PREFIX + f for f in FILES)}
        if len(z.infolist()) != len(expected) or set(z.namelist()) != expected:
            raise ValueError("模型压缩包目录不符")
        done = 0
        for entry in z.infolist():
            mode = stat.S_IFMT(entry.external_attr >> 16)
            name = entry.filename.removeprefix(PREFIX)
            if (
                entry.orig_filename != entry.filename
                or mode not in (0, stat.S_IFREG if name else stat.S_IFDIR)
                or entry.external_attr & 0x400
            ):
                raise ValueError("压缩包含非法文件")
            if not name:
                if entry.file_size:
                    raise ValueError("压缩包目录异常")
                continue
            if entry.file_size != FILES[name][0]:
                raise ValueError("模型大小不符")
            with z.open(entry) as source:
                transfer(
                    iter(lambda: source.read(512 * 1024), b""),
                    directory / name,
                    FILES[name],
                    cancelled,
                    lambda n: progress("校验模型", done + n, INSTALLED),
                )
            done += entry.file_size


def package_kind(directory):
    return next((k for k in catalog.PACKS if directory.name == catalog.NAMES[k]), "F")


def receipt(directory, final):
    # Bind the protected receipt to the installation, not to user-controlled paths.
    info = directory.stat()
    kind = package_kind(final)
    digest = (
        ARCHIVE[1]
        if kind == "F"
        else hashlib.sha256(
            json.dumps(catalog.PACKS[kind], sort_keys=True).encode()
        ).hexdigest()
    )
    return f"{digest}:{final}:{info.st_dev}:{info.st_ino}".encode()


def install(progress, cancelled, kind="F", folder=None):
    import win32crypt

    folder = Path(folder or catalog.root())
    destination = folder / catalog.NAMES[kind]
    free = available(folder)
    needed = (
        NEEDED
        if kind == "F"
        else sum(n for n, _ in catalog.files(kind).values()) + 16 * 1024**2
    )
    if os.path.lexists(destination):
        if owned(destination):
            raise ValueError(f"{catalog.NAMES[kind]} 已安装，请勿重复下载")
        raise ValueError(f"目标位置已有同名文件或目录，无法覆盖：{destination}")
    if free < needed:
        raise ValueError("目标盘可用空间不足")
    if folder != ROOT:
        catalog.remember(folder)
    folder.mkdir(parents=True, exist_ok=True)
    check_destination(folder)
    with tempfile.TemporaryDirectory(
        dir=ROOT.parent if folder == ROOT else folder, prefix=".stage-"
    ) as tmp:
        archive = Path(tmp) / "model.zip"
        directory = Path(tmp) / "files"
        directory.mkdir()
        if kind != "F":
            pack = catalog.PACKS[kind]
            total = sum(size for size, _ in pack["files"].values())
            done = 0
            for name, spec in pack["files"].items():
                transfer(
                    download(cancelled, pack["source"] + name, spec[0]),
                    directory / name,
                    spec,
                    cancelled,
                    lambda n: progress("下载", done + n, total),
                )
                done += spec[0]
        else:
            transfer(
                download(cancelled),
                archive,
                ARCHIVE,
                cancelled,
                lambda n: progress("下载", n, ARCHIVE[0]),
            )
            extract(archive, directory, cancelled, progress)
        token = win32crypt.CryptProtectData(
            receipt(directory, destination), "CapsWriterPro", None, None, None, 1
        )
        (directory / RECEIPT).write_bytes(token)
        check_destination(folder)
        if cancelled():
            raise ValueError("已取消安装")
        # Windows rename fails if another installer claimed the name meanwhile.
        directory.rename(destination)
    catalog.record_install(destination, kind)
    return destination


def _installation(directory):
    """Return deletion evidence, {} for a complete install, or None if untrusted."""
    import win32crypt
    import pywintypes

    try:
        if not (
            directory.parent in catalog.known_roots()
            and directory.name in catalog.NAMES.values()
        ) and not (
            directory.parent == _legacy_root()
            and directory.name.startswith(f"sensevoice-{VERSION}-")
        ):
            return None
        _check_root(directory.parent)
        if directory.is_symlink() or directory.is_junction() or not directory.is_dir():
            return None
        record = directory / RECEIPT
        if record.is_symlink() or record.stat().st_size > 4096:
            return None
        _, data = win32crypt.CryptUnprotectData(
            record.read_bytes(), None, None, None, 1
        )
        expected = receipt(directory, directory)
        if data == expected:
            return {}
        prefix = expected + b"\0uninstall\0"
        if data.startswith(prefix):
            ids = json.loads(data[len(prefix) :])
            if (
                isinstance(ids, dict)
                and ids.keys() == catalog.files(package_kind(directory)).keys()
            ):
                return ids
    except (OSError, ValueError, pywintypes.error):
        pass
    return None


def owned(directory):
    return _installation(directory) is not None


def _mark_removing(directory, ids):
    import win32crypt

    payload = (
        receipt(directory, directory) + b"\0uninstall\0" + json.dumps(ids).encode()
    )
    token = win32crypt.CryptProtectData(payload, "CapsWriterPro", None, None, None, 1)
    name = None
    try:
        with tempfile.NamedTemporaryFile(
            dir=ROOT.parent
            if directory.parent in (ROOT, _legacy_root())
            else directory.parent,
            delete=False,
        ) as temp:
            name = Path(temp.name)
            temp.write(token)
        name.replace(directory / RECEIPT)
    finally:
        if name is not None:
            name.unlink(missing_ok=True)


def packages():
    installed = [r / NAME for r in sorted(catalog.known_roots()) if owned(r / NAME)]
    legacy = _legacy_root()
    try:
        _check_root(legacy)
        installed.extend(d for d in legacy.glob(f"sensevoice-{VERSION}-*") if owned(d))
    except (ValueError, OSError):
        pass
    return installed


def verify_files(directory, names=None):
    spec = catalog.files(package_kind(directory))
    for name in spec if names is None else names:
        size, digest = spec[name]
        with (directory / name).open("rb") as f:
            if (
                os.fstat(f.fileno()).st_size != size
                or hashlib.file_digest(f, "sha256").hexdigest() != digest
            ):
                raise ValueError("已安装模型校验失败，请重新安装")


def uninstall(directory, protected):
    from core.settings import Settings

    directory = Path(directory)
    pending = _installation(directory)
    if pending is None:
        raise ValueError(UNSAFE)
    if identity(directory) in {
        identity(catalog.path(p))
        for p in (*protected, Settings.load().model, *catalog.locations()["items"])
        if p and Path(catalog.path(p)).is_absolute()
    }:
        raise ValueError("已配置或待应用的模型不可卸载")
    spec = catalog.files(package_kind(directory))
    entries = {p.name: p for p in directory.iterdir()}
    remaining = entries.keys() - {RECEIPT}
    if (
        RECEIPT not in entries
        or remaining - spec.keys()
        or (not pending and remaining != spec.keys())
    ):
        raise ValueError(UNSAFE)
    ids = {}
    for p in entries.values():
        info = p.lstat()
        if (
            not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise ValueError(UNSAFE)
        if p.name != RECEIPT:
            ids[p.name] = [info.st_ino, info.st_birthtime_ns]
            if pending and ids[p.name] != pending[p.name]:
                raise ValueError(UNSAFE)
    verify_files(directory, remaining)
    if _installation(directory) != pending:
        raise ValueError(UNSAFE)
    # Only a verified complete set can enter this state. Keep the protected
    # receipt until all file deletions succeed, including across restarts.
    if not pending:
        _mark_removing(directory, ids)
    for name in spec:
        if name in remaining:
            entries[name].unlink()
    record = entries[RECEIPT]
    token = record.read_bytes()
    binding = receipt(directory, directory)
    record.unlink()
    try:
        directory.rmdir()
    except OSError:
        if (
            not directory.is_junction()
            and not directory.is_symlink()
            and receipt(directory, directory) == binding
        ):
            with record.open("xb") as f:
                f.write(token)
        raise
    catalog.record_install(directory, package_kind(directory), remove=True)
