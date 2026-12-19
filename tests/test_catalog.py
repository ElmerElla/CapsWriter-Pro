"""New catalogue and provider contracts. Never use live accounts or the user's model directory."""

import hashlib
import json
import socket
import tempfile
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, patch

from core import catalog, models, profiles, online
from core.settings import Settings


class CatalogTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(models, "ROOT", self.root / "models"))
        self.enterContext(patch.object(models, "LIST", self.root / "list.json"))
        self.enterContext(patch.object(online, "CONFIG", self.root / "openai.json"))
        self.enterContext(
            patch.object(Settings, "load", return_value=Settings(model=""))
        )

    def test_segment_boundaries_preserve_every_sample(self):
        import numpy as np
        from core.server.worker import infer

        engine = Mock()
        stream = engine.create_stream.return_value
        stream.result.text = "ok"
        for kind, seconds in (
            ("P", 5),
            ("W", 7),
            ("S", 15),
            ("Z", 27),
            ("P", 6),
            ("W", 40),
        ):
            with self.subTest(kind=kind, seconds=seconds):
                options = Settings(
                    model=catalog.selection(self.root, kind), segment=seconds, overlap=1
                )
                limit = min(seconds, 28) * 16000
                audio = np.arange(2 * limit + 1, dtype="f")
                stream.accept_waveform.reset_mock()
                text = infer(engine, audio, options).text
                chunks = [c.args[1] for c in stream.accept_waveform.call_args_list]
                self.assertGreaterEqual(len(chunks), 3)
                self.assertTrue(all(0 < len(part) <= limit for part in chunks))
                np.testing.assert_array_equal(np.concatenate(chunks), audio)
                self.assertEqual(text.split(), ["ok"] * len(chunks))

    def test_destination_history_and_uninstall(self):
        first = self.root / "语音 1"
        second = self.root / "语音 2"
        catalog.remember(first, True)
        self.assertFalse(first.exists())
        files = catalog.PACKS["P"]["files"]
        with (
            patch.dict(
                files, {k: (3, hashlib.sha256(b"abc").hexdigest()) for k in files}
            ),
            patch.object(models, "download", return_value=[b"abc"]),
        ):
            folder = models.install(lambda *_: None, lambda: False, "P")
            self.assertEqual(folder.parent, first)
            catalog.remember(second, True)
            self.assertFalse(second.exists())
            self.assertEqual(models.target().parent, second)
            ref = catalog.selection(folder, "P")
            self.assertIn(ref, list(catalog.installed()))
            with self.assertRaises(ValueError):
                models.uninstall(folder, [ref])
            extra = folder / "foreign"
            extra.write_bytes(b"keep")
            with self.assertRaises(ValueError):
                models.uninstall(folder, [])
            self.assertEqual(extra.read_bytes(), b"keep")
            extra.unlink()
            models.uninstall(folder, [])
            self.assertFalse(folder.exists())

    def test_recipe_identity_and_alias(self):
        folder = self.root / "test"
        folder.mkdir()
        a = catalog.selection(folder, "P")
        self.assertEqual(a, catalog.register(a))
        self.assertEqual(
            a,
            catalog.register(
                catalog.selection(str(folder).upper(), "P", label="alias")
            ),
        )
        self.assertEqual(len(catalog.locations()["items"]), 1)
        for i, new in enumerate(
            (
                catalog.selection(folder, "S"),
                catalog.selection(folder, "P", ["other.onnx", "tokens.txt"]),
                catalog.selection(self.root / "b", "P"),
            ),
            2,
        ):
            self.assertEqual(catalog.register(new), new)
            self.assertEqual(len(catalog.locations()["items"]), i)
        for illegal in ("../a.onnx", "x:y", r"c:\file"):
            with self.assertRaises(ValueError):
                catalog.selection(folder, "P", [illegal, "tokens.txt"])

    def test_profile_version_and_privacy(self):
        p = profiles.initial("groq")
        p["key"] = "example-secret"
        ref = profiles.save(p)
        self.assertEqual(profiles.load(ref), p)
        p["key"] = "rotated"
        self.assertEqual(ref, profiles.save(p, ref))
        p["url"] = "https://example.com/asr"
        other = profiles.save(p, ref)
        self.assertNotEqual(ref, other)
        self.assertNotEqual(profiles.load(ref)["url"], p["url"])
        dst = self.root / "export.json"
        s = Settings(model=other)
        s.export(dst)
        self.assertNotIn("rotated", dst.read_text())
        self.assertNotIn(p["url"], dst.read_text())
        with self.assertRaises(ValueError):
            s.export(profiles.file_for(other))

    def test_presets_and_custom(self):
        for name in ("groq", "silicon", "qwen", "custom"):
            d = profiles.initial(name)
            d.update(
                key="example",
                model=d["model"] or "example",
                url=d["url"].replace("{workspace}", "abc")
                or "https://asr.example.com/test",
            )
            profiles.check(d)
            path, headers, b = profiles.request(d, b"wav", "zh")
            self.assertEqual(headers["Authorization"], "Bearer example")
            if name == "qwen":
                obj = json.loads(b)
                self.assertEqual(
                    obj["messages"][0]["content"][0]["input_audio"]["data"],
                    "data:audio/wav;base64,d2F2",
                )
                self.assertEqual(
                    profiles.result(d, b'{"choices":[{"message":{"content":"abc"}}]}'),
                    "abc",
                )
            else:
                self.assertIn(b'name="file"', b)
                self.assertEqual(b'name="language"' in b, name == "groq")
                self.assertEqual(profiles.result(d, b'{"text":"abc"}'), "abc")
        d.update(
            mode="JSON",
            body={
                "audio": "$base64",
                "flag": "$flag",
                "n": "$size",
                "language": "$language",
            },
            fields=[dict(name="flag", value=False), dict(name="size", value=2)],
        )
        self.assertEqual(
            json.loads(profiles.request(d, b"wav", "auto")[2]),
            {"audio": "d2F2", "flag": False, "n": 2},
        )
        d.update(mode="WAV", success={"code": 0}, result="result.text")
        self.assertEqual(profiles.request(d, b"wav", "auto")[2], b"wav")
        with self.assertRaises(ValueError):
            profiles.result(d, b'{"code":1,"result":{"text":"error"}}')

    def test_private_network_and_header_blocked(self):
        d = profiles.initial("custom")
        d.update(key="example", url="https://example.com/", headers={"Host": "other"})
        with self.assertRaises(ValueError):
            profiles.check(d)
        with (
            patch.object(
                socket, "getaddrinfo", return_value=[(0, 0, 0, "", ("127.0.0.1", 443))]
            ),
            patch.object(socket, "socket") as conn,
        ):
            with self.assertRaises(OSError):
                profiles.PublicHTTPS("example.com").connect()
            conn.assert_not_called()
