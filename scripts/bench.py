"""Local SAPI Chinese speech to warm worker. Never captures or pastes user text."""

import statistics
import sys
import time
from pathlib import Path
from unittest.mock import patch

import numpy as np
from win32com.client import Dispatch

from core.client.service import Service


def samples():
    voice = Dispatch("SAPI.SpVoice")
    voice.Voice = voice.GetVoices("Language=804").Item(0)
    for phrase in """请把今天的测试结果整理一下
明天下午我们一起开个短会
帮我把这个窗口移动到中间
请检查一下刚才的错误信息
今天的天气适合出去走一走
这个功能还有什么地方需要改进
下周一上午十点提醒我开会
请确认所有文件都已经保存
我们先讨论一下下一步的计划
把最新的开发方案发给我看看
请在输入框里面填入这句话
麻烦你把这段文字再读一遍
请帮我检查一下麦克风的声音
我们现在开始进行第二轮测试
这个程序可以在后台独立运行
今晚回家之前记得买一些水果
我想知道这次更新有哪些变化
当前的网络连接看起来很稳定
请不要关闭正在运行的应用
最后再确认一次所有测试结果""".splitlines():
        stream = Dispatch("SAPI.SpMemoryStream")
        stream.Format.Type = 18
        voice.AudioOutputStream = stream
        voice.Speak(phrase)
        audio = np.frombuffer(stream.GetData(), dtype="<i2").astype("f") / 32768
        yield np.pad(audio, (0, max(0, 48000 - len(audio))))


def service():
    if "--exe" in sys.argv:
        exe = str(Path("dist/CapsWriterPro/CapsWriterPro.exe").resolve())
        with (
            patch.object(sys, "frozen", True, create=True),
            patch.object(sys, "executable", exe),
        ):
            return Service()
    return Service()


if __name__ == "__main__":
    t = time.monotonic()
    worker = service()
    try:
        worker.start()
        print("ready_ms", round((time.monotonic() - t) * 1000))
        assert not worker.transcribe("silence", [np.zeros(48000, dtype="f")], 16000)
        ms = []
        for i, audio in enumerate(samples()):
            t = time.monotonic()
            result = worker.transcribe(str(i), [audio], 16000)
            ms.append(round(1000 * (time.monotonic() - t)))
            print(i + 1, round(len(audio) / 16000, 2), ms[-1], len(result))
            assert result
        print("median_ms", statistics.median(ms), "max_ms", max(ms))
    finally:
        worker.close()
