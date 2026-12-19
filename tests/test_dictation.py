import ctypes
import time
from unittest import TestCase
from unittest.mock import Mock, patch

import numpy as np
import soxr
import webrtcvad

from core.client.output import result_processor as output
from core.client.output.processing import process, warm_up
from core.client.service import Service
from core.protocol import PCM_PROTOCOL, AudioMessage, RecognitionMessage
from core.server import worker
from core.server.inference import (
    RecognitionResult,
    SenseVoiceInference,
    TranscriptionResult,
)
from core.server.inference.radar import HotwordRadar
from core.settings import Settings


class DictationTests(TestCase):
    def test_transport_round_trip_and_legacy_worker(self):
        rng = np.random.default_rng(18)
        for rate in (16000, 44100, 48000):
            blocks = [rng.standard_normal(rate // 50, dtype="f") for _ in range(20)]
            reference = soxr.resample(np.concatenate(blocks), rate, 16000)
            for protocol in (PCM_PROTOCOL, None):
                service = Service.__new__(Service)
                service.ws = Mock(subprotocol=protocol)
                task = "id\n测试"
                deadline = time.monotonic() + 15
                service.ws.recv.return_value = RecognitionMessage(
                    task, True, 1, 0, 0, 0, "完成"
                ).to_json()
                self.assertEqual(
                    service.transcribe(task, blocks, rate, deadline=deadline), "完成"
                )
                payload = service.ws.send.call_args.args[0]
                self.assertIsInstance(payload, bytes if protocol else str)
                request = AudioMessage.from_wire(payload)
                self.assertEqual((request.task_id, request.deadline), (task, deadline))
                self.assertEqual(request.source, "mic")
                self.assertTrue(request.is_final)
                with patch.object(worker, "speech", return_value=False) as vad:
                    result = worker.recognize(None, request, Settings())
                    self.assertEqual(result.text, "")
                    self.assertEqual(
                        vad.call_args.args[0].tobytes(), reference.tobytes()
                    )

    def test_malformed_binary(self):
        for data in (b"no header", b'{"data":""}\nabc', b'{"data":"a"}\n1234'):
            with self.assertRaises(ValueError):
                AudioMessage.from_wire(data)

    def test_silent_recording_does_not_leave_client(self):
        service = Service.__new__(Service)
        service.online = True
        service.ws = Mock(subprotocol=PCM_PROTOCOL)
        blocks = [np.full(320, 0.0018, dtype="f")] * 50
        self.assertEqual(
            service.transcribe("task", blocks, 16000, deadline=time.monotonic() + 15),
            "",
        )
        with self.assertRaises(TimeoutError):
            service.transcribe("expired", blocks, 16000, deadline=time.monotonic() - 1)
        service.ws.send.assert_not_called()

    def test_vad_matches_per_frame_reference(self):
        def reference(samples):
            vad = webrtcvad.Vad(2)
            voiced = 0
            for i in range(0, len(samples) - 319, 320):
                frame = samples[i : i + 320]
                pcm = (np.clip(frame, -1, 1) * 32767).astype("<i2")
                if (
                    vad.is_speech(pcm.tobytes(), 16000)
                    and np.dot(frame, frame) > 320 * 0.002**2
                ):
                    voiced += 1
            return voiced >= 6

        rng = np.random.default_rng(42)
        for count in (0, 5, 6, 7, 31, 32, 33, 160):
            samples = rng.uniform(-1, 1, 320 * count + 319).astype("f")
            for scale in (0, 0.0019, 0.002, 0.0035, 0.03, 2):
                audio = samples * scale
                self.assertEqual(worker.speech(audio), reference(audio))
        for language in ("zh", "ja", "ko", "yue", "en"):
            audio = np.pad(worker.sample(language), (320 * 71, 17))
            self.assertTrue(reference(audio))
            self.assertTrue(worker.speech(audio))

    def test_radar_can_be_enabled_after_empty_start(self):
        tokenizer = Mock()
        tokenizer.get_piece_size.return_value = 3
        tokenizer.id_to_piece.side_effect = ["", "开", "会"].__getitem__
        radar = HotwordRadar([], tokenizer)
        ids = np.array([[1], [2]])
        probs = np.ones_like(ids, dtype="f")
        self.assertEqual(radar.scan(ids, probs), [])
        tokenizer.id_to_piece.assert_not_called()
        radar.update_hotwords(["开会"])
        self.assertEqual(radar.scan(ids, probs)[0]["text"], "开会")
        radar.update_hotwords([])
        self.assertEqual(radar.scan(ids, probs), [])

    def test_merge_preserves_midpoint_even_with_different_token_boundaries(self):
        engine = SenseVoiceInference.__new__(SenseVoiceInference)

        def part(tokens, t):
            return TranscriptionResult(
                results=[
                    RecognitionResult(s, t + i * 0.12) for i, s in enumerate(tokens)
                ]
            )

        cases = [
            ("今天开会", "开会讨论", 1, "今天开会讨论"),
            ("甲乙丙", "丙丁戊", 1, "甲乙丙丁戊"),
            (["写", "CapsWriter"], ["Caps", "Writer", "吧"], 1, "写CapsWriter吧"),
            (["a", "bc"], ["bcd", "e"], 1, "abcde"),
            ("开会", "会后讨论", 0, "开会会后讨论"),
            ("今天", "开会", 1, "今天开会"),
        ]
        for left, right, overlap, expected in cases:
            merged = engine._merge_results([part(left, 1), part(right, 1.3)], overlap)
            self.assertEqual(merged.text, expected)
            self.assertEqual("".join(r.text for r in merged.results), expected)

    def test_unicode_input_matches_native_layout(self):
        for text in ("", "中英ABC🙂a\u0301" * 80):
            units = np.frombuffer(text.encode("utf-16-le"), dtype="<u2")
            original = (output.Input * (2 * len(units)))(
                *(
                    output.Input(1, output.Key(0, int(ch), flags, 0, 0x43575052))
                    for ch in units
                    for flags in (4, 6)
                )
            )
            events = output.type_unicode(text)
            self.assertEqual(ctypes.sizeof(events), ctypes.sizeof(original))
            self.assertEqual(bytes(events), bytes(original))

    def test_postprocessing_changes_follow_configuration(self):
        for name in ("CapsWriter", "新的热词"):
            options = Settings(words=name + "|开会", replacements=f"{name} = 结果")
            warm_up(options)
            self.assertEqual(process("开会", options), "结果")
            self.assertEqual(process("开会", Settings()), "开会")
