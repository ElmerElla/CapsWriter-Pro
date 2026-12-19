import ctypes as c
import logging
import re
from ctypes import wintypes as w

import comtypes.client
import numpy as np
import psutil
import win32api
import win32clipboard as cb
import win32gui
import win32process

uia = comtypes.client.GetModule("UIAutomationCore.dll")

user = c.windll.user32
logger = logging.getLogger("CapsWriterPro")


class GuiInfo(c.Structure):
    _fields_ = (
        [("size", w.DWORD), ("flags", w.DWORD)]
        + [
            (name, w.HWND)
            for name in ("active", "focus", "capture", "menu", "move", "caret")
        ]
        + [("rect", w.RECT)]
    )


def foreground():
    info = GuiInfo()
    info.size = c.sizeof(info)
    if (
        user.GetGUIThreadInfo(0, c.byref(info))
        and info.focus
        and info.active == win32gui.GetForegroundWindow()
    ):
        return info.active, info.focus


def automation():
    return comtypes.client.CreateObject(uia.CUIAutomation, interface=uia.IUIAutomation)


FEISHU_APPS = {"feishu.exe", "lark.exe"}
CHAT_APPS = {"weixin.exe", "wechat.exe", "qq.exe", "tim.exe", "wxwork.exe"} | FEISHU_APPS


def snapshot(client, paste_apps=""):
    native = foreground()
    if not native:
        return
    edit = client.GetFocusedElement()
    if not edit or edit.CurrentIsPassword or not edit.CurrentIsEnabled:
        return
    pid = edit.CurrentProcessId
    proc = psutil.Process(pid).name().lower()
    identity = (native, pid, edit.GetRuntimeId())
    if not identity[-1] or not edit.CurrentHasKeyboardFocus:
        return
    role = edit.CurrentAriaRole or ""
    props = edit.CurrentAriaProperties or ""
    # UIA defaults Value.IsReadOnly to True even when ValuePattern is absent.
    # Ignore defaults so an unsupported property stays distinct from read-only.
    readonly = edit.GetCurrentPropertyValueEx(30046, True)
    if readonly is True or "readonly=true" in props:
        return
    kind = edit.CurrentControlType
    feishu_group = proc in FEISHU_APPS and kind == 50026 and role == "group"
    if feishu_group:
        # Feishu exposes its focused contenteditable as a UIA Group.
        # Require the editor itself, never a generic chat or sidebar group.
        classes = set((edit.CurrentClassName or "").split())
        chat = {"editor-kit-container", "innerdocbody"} <= classes
        # The embedded Doubao Agent uses a separate Tiptap editor.
        agent = {"tiptap", "ProseMirror", "ProseMirror-focused"} <= classes
        if not (chat or agent):
            return
    if feishu_group or (
        kind in (50025, 50032, 50033) and role in ("", "group", "application")
    ):
        # Some Qt/Chromium hosts expose only a focused custom control, window
        # or pane. Never treat an arbitrary foreground window as an editor.
        if proc in ("codex.exe", "chatgpt.exe") or (proc in FEISHU_APPS and not feishu_group):
            return
        if proc not in CHAT_APPS and not listed(proc, paste_apps):
            if not (kind == 50025 and readonly is False and edit.GetCurrentPropertyValue(30043) is True):
                return
        if any(win32process.GetWindowThreadProcessId(h)[1] != pid for h in native):
            return
        if (edit.CurrentNativeWindowHandle or 0) not in (0, *native):
            return
        return identity + ("host-paste",)
    # Chromium and Electron can expose a contenteditable as a Document
    # or a custom textbox. Never type into an ordinary document viewer.
    if kind != 50004 and role not in ("textbox", "searchbox"):
        if kind != 50030 or not (
            proc == "notepad.exe"
            or "readonly=false" in props
            or edit.GetCurrentPropertyValue(30043) is True
        ):
            return
    if proc not in ("chatgpt.exe", "codex.exe"):
        return identity
    # Electron reuses the outer HWND and app:// URL. Bind the editor to the
    # current transcript subtree as well. Never read message or draft contents.
    if "ProseMirror" not in edit.CurrentClassName.split():
        return identity
    walker = client.RawViewWalker
    parent = edit
    home_surface = None
    for _ in range(18):
        parent = walker.GetParentElement(parent)
        if not parent:
            return
        classes = parent.CurrentClassName.split()
        # The new-chat home composer has no transcript. Bind both its
        # surface and page, since Electron can reuse the editor itself.
        if any(
            name.startswith(("HomeDefaultSurface-", "ComposerLayoutBody-"))
            for name in classes
        ):
            home_surface = parent.GetRuntimeId()
        if "group/home-composer-layout" in classes:
            layout = parent.GetRuntimeId()
            if home_surface and layout:
                return identity + ("home", home_surface, layout)
            return
        if "thread-scroll-container" in classes:
            transcript = walker.GetFirstChildElement(parent)
            if not transcript or "transcriptContent" not in transcript.CurrentClassName:
                return
            first = walker.GetFirstChildElement(transcript)
            if first and "transcript" in first.CurrentClassName:
                context = (
                    parent.GetRuntimeId(),
                    transcript.GetRuntimeId(),
                    first.GetRuntimeId(),
                )
                if all(context):
                    return identity + context
            return


def listed(name, apps):
    return name.casefold() in [
        item.strip().casefold() for item in re.split("[,，;；]", apps)
    ]


def clean(text, options=None, app=""):
    text = " ".join(text.split()).strip()
    units = re.findall(r"[一-鿿㐀-䶿豈-﫿]|[a-zA-Z]+|\d+", text)
    if not any(ch.isalnum() for ch in text):
        return ""
    punctuation = options.trash_punc if options else "，。,."
    limit = options.trash_punc_thresh if options else 8
    if (
        len(text) > 1
        and text[-1] in punctuation
        and (
            not limit
            or len(units) <= limit
            or (options and listed(app, options.trash_punc_apps))
        )
    ):
        return text[:-1]
    return text


def restore_format(fmt, data):
    # PyWin32 SetClipboardData(bytes) appends a NUL even to binary formats.
    kernel = c.windll.kernel32
    kernel.GlobalAlloc.restype = w.HGLOBAL
    kernel.GlobalLock.restype = c.c_void_p
    user.SetClipboardData.restype = w.HANDLE
    block = w.HGLOBAL(kernel.GlobalAlloc(2, len(data)))
    if not block:
        raise MemoryError
    try:
        ptr = kernel.GlobalLock(block)
        if not ptr:
            raise c.WinError()
        c.memmove(ptr, data, len(data))
        kernel.GlobalUnlock(block)
        if not user.SetClipboardData(fmt, block):
            raise c.WinError()
    except Exception:
        kernel.GlobalFree(block)
        raise


class Clipboard:
    retryable = False
    initial_seq = None

    def __init__(self, owner):
        self.owner = owner
        self.saved = None

    def mark(self):
        self.initial_seq = cb.GetClipboardSequenceNumber()

    def copy_result(self, text):
        """Keep a failed dictation, never overwrite a newer user copy."""
        cb.OpenClipboard(self.owner)
        try:
            if (
                self.saved is None
                and self.initial_seq is not None
                and cb.GetClipboardSequenceNumber() != self.initial_seq
            ):
                return False
            if self.saved is not None:
                if (
                    user.GetClipboardOwner() != self.owner
                    or cb.GetClipboardSequenceNumber() != self.seq
                ):
                    return False
                if (
                    cb.IsClipboardFormatAvailable(13)
                    and cb.GetClipboardData(13) == text
                ):
                    self.saved = None
                    return True
            cb.EmptyClipboard()
            cb.SetClipboardText(text, cb.CF_UNICODETEXT)
            self.saved = None
            return True
        finally:
            cb.CloseClipboard()

    def put(self, text):
        cb.OpenClipboard(self.owner)
        try:
            saved = []
            fmt = cb.EnumClipboardFormats(0)
            while fmt:
                # Only restorable HGLOBAL data. DIB synthesizes CF_BITMAP.
                if fmt == 2 and cb.IsClipboardFormatAvailable(8):
                    pass
                elif fmt in (1, 7) and cb.IsClipboardFormatAvailable(13):
                    pass
                elif fmt in (1, 7, 8, 13, 15, 16, 17) or fmt >= 0xC000:
                    data = cb.GetGlobalMemory(cb.GetClipboardDataHandle(fmt))
                    if not data:
                        raise ValueError
                    saved.append((fmt, data))
                else:
                    raise ValueError
                fmt = cb.EnumClipboardFormats(fmt)
            cb.EmptyClipboard()
            self.saved = saved
            cb.SetClipboardData(
                cb.RegisterClipboardFormat(
                    "ExcludeClipboardContentFromMonitorProcessing"
                ),
                b"\0" * 4,
            )
            cb.SetClipboardText(text, cb.CF_UNICODETEXT)
        finally:
            try:
                # Closing lets another writer replace our data immediately.
                if self.saved is not None:
                    self.seq = cb.GetClipboardSequenceNumber()
            finally:
                cb.CloseClipboard()
        # Windows synthesizes text formats on CloseClipboard, advancing the
        # sequence. Rebind only to our own unchanged text under the lock.
        if cb.GetClipboardSequenceNumber() != self.seq:
            cb.OpenClipboard(self.owner)
            try:
                if (
                    user.GetClipboardOwner() == self.owner
                    and cb.IsClipboardFormatAvailable(13)
                    and cb.GetClipboardData(13) == text
                ):
                    self.seq = cb.GetClipboardSequenceNumber()
            finally:
                cb.CloseClipboard()

    def restore(self):
        if self.saved is None:
            return
        cb.OpenClipboard(self.owner)
        try:
            if (
                self.seq == cb.GetClipboardSequenceNumber()
                and user.GetClipboardOwner() == self.owner
            ):
                cb.EmptyClipboard()
                for fmt, data in self.saved:
                    restore_format(fmt, data)
            self.saved = None
        finally:
            cb.CloseClipboard()


class Key(c.Structure):
    _fields_ = [
        ("vk", w.WORD),
        ("scan", w.WORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("extra", c.c_size_t),
        ("padding", c.c_byte * 8),
    ]


class Input(c.Structure):
    _fields_ = [("kind", w.DWORD), ("key", Key)]


INPUT_DTYPE = np.dtype(Input)


def keys_busy():
    return any(win32api.GetAsyncKeyState(k) & 0x8000 for k in (16, 17, 18, 91, 92, 86))


def type_unicode(text):
    # Each UTF-16 unit (including each surrogate) has one down/up pair.
    # Fill the actual zeroed INPUT array, keeping ctypes' native alignment.
    units = np.frombuffer(text.encode("utf-16-le"), dtype="<u2")
    events = (Input * (2 * len(units)))()
    pairs = np.frombuffer(events, dtype=INPUT_DTYPE).reshape(-1, 2)
    pairs["kind"] = 1
    keys = pairs["key"]
    keys["scan"] = units[:, None]
    keys["flags"] = (4, 6)
    keys["extra"] = 0x43575052
    return events


def paste(target, text, clipboard, valid, force=False):
    clipboard.retryable = False
    hwnd, focus = target[0]
    if foreground() != target[0] or not valid():
        return False
    if not force and win32gui.GetClassName(focus).lower().startswith(
        ("richedit", "edit")
    ):
        # Directed replacement avoids changing the clipboard in Notepad.
        win32gui.SendMessageTimeout(focus, 0xC2, 1, text, 2, 300)
        return True
    if not force:
        events = type_unicode(text)
        if keys_busy():
            clipboard.retryable = True
            return False
        if not valid() or foreground() != target[0]:
            return False
        sent = user.SendInput(len(events), events, c.sizeof(Input))
        if sent != len(events):
            logger.warning("INPUT unicode-incomplete")
            return False
        return True
    # Revalidate after any slow delayed clipboard rendering, before Ctrl+V.
    clipboard.put(text)
    return None


def commit_paste(target, clipboard, valid):
    clipboard.retryable = False
    if clipboard.saved is None or not clipboard.owner:
        logger.warning("PASTE missing-stage")
        return False
    events = (Input * 4)(
        *(
            Input(1, Key(vk, 0, flags, 0, 0x43575052))
            for vk, flags in [(17, 0), (86, 0), (86, 2), (17, 2)]
        )
    )
    if keys_busy():
        clipboard.retryable = True
        logger.info("PASTE keys-held")
        return False
    if not valid() or foreground() != target[0]:
        logger.warning("PASTE focus-changed")
        return False
    try:
        cb.OpenClipboard(clipboard.owner)
    except cb.error:
        clipboard.retryable = True
        logger.info("PASTE clipboard-busy")
        return False
    try:
        # Exclude writers from the final check through input submission.
        if user.GetClipboardOwner() != clipboard.owner:
            logger.warning("PASTE owner-changed")
            return False
        if cb.GetClipboardSequenceNumber() != clipboard.seq:
            logger.warning("PASTE sequence-changed")
            return False
        sent = user.SendInput(4, events, c.sizeof(Input))
        if sent != 4:
            logger.warning("PASTE sent=%s", sent)
        return sent == 4
    finally:
        cb.CloseClipboard()
