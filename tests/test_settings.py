import tempfile
from pathlib import Path
from unittest import TestCase
from core.settings import Settings
from core.client.legacy import entries, render
from core.client.output.result_processor import clean
from core.client.output.processing import process
from core.client.state import ClientState


class SettingsTests(TestCase):
    def test_hold(self):
        s = ClientState()
        s.threshold = 0.5
        s.begin(0)
        self.assertEqual(s.release(0.45), "toggle")
        s.reset()
        s.begin(1)
        self.assertEqual(s.release(1.5), "submit")

    def test_rules(self):
        s = Settings(
            words="测试词 | 我的手机号", replacements="测试词 = 结果", traditional="s2t"
        )
        self.assertEqual(process("我的手机号", s), "結果")
        self.assertEqual(clean("abc。", Settings(trash_punc="")), "abc。")
        self.assertEqual(
            clean(
                "一二三。",
                Settings(trash_punc_thresh=1, trash_punc_apps="Foo.exe"),
                "foo.EXE",
            ),
            "一二三",
        )

    def test_legacy_literal_only(self):
        with tempfile.TemporaryDirectory() as directory:
            folder = Path(directory)
            (folder / "config_client.py").write_text(
                "raise Exception()\nclass ClientConfig:\n threshold=.4\n language='english'\n",
                encoding="utf8",
            )
            (folder / "config_server.py").write_text(
                "class SenseVoiceArgs:\n top_k=6\n", encoding="utf8"
            )
            (folder / "hot.txt").write_text("麦克风", encoding="utf8")
            s = Settings().import_legacy(folder)
            self.assertEqual(
                (s.language, s.hold, s.top_k, s.words), ("en", 400, 6, "麦克风")
            )

    def test_config_preserves_unicode(self):
        original = "class C:\r\n    first = '中文' # 说明\r\n    second = False\r\n"
        a, b = entries(original)
        result = render(original, [(a, "甲"), (b, "True")])
        self.assertEqual(
            result.decode(), original.replace("中文", "甲").replace("False", "True")
        )
        with self.assertRaises(ValueError):
            render(original, [(b, "eval('3')")])

    def test_invalid(self):
        for s in (
            Settings(overlap=40),
            Settings(replacements="( = a"),
            Settings(port=65536),
            Settings(hold=0),
            Settings(top_k=0),
        ):
            with self.assertRaises(ValueError):
                s.validate(False)

    def test_save_load(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            for file in (
                "SenseVoice-Encoder.fp16.onnx",
                "SenseVoice-CTC.fp16.onnx",
                "tokenizer.bpe.model",
            ):
                (path / file).write_bytes(b"fixture")
            s = Settings(
                model=root,
                language="yue",
                words="广州",
                device="麦克风",
                motion="reduced",
            )
            s.save(path / "test.json")
            self.assertEqual(Settings.load(path / "test.json"), s)
