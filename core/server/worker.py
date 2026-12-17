import base64
import json
import time
from pathlib import Path

import win32api
import win32file

from core.settings import Settings

options = Settings.load()
MODEL = Path(options.model)


def load():
    import numpy as np

    from .inference import ASREngineConfig, SenseVoiceInference

    engine = SenseVoiceInference(
        ASREngineConfig(
            str(MODEL / "SenseVoice-Encoder.fp16.onnx"),
            str(MODEL / "SenseVoice-CTC.fp16.onnx"),
            str(MODEL / "tokenizer.bpe.model"),
            onnx_provider="CPU",
            top_k=options.top_k,
            hotwords=[
                line.strip()
                for line in options.server_words.splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ],
        )
    )
    engine(np.zeros(16000, dtype=np.float32))
    return engine


def speech(samples):
    import numpy as np
    import webrtcvad

    vad = webrtcvad.Vad(2)
    frames = samples[: len(samples) // 320 * 320].reshape(-1, 320)
    voiced = 0
    for frame in frames:
        pcm = (np.clip(frame, -1, 1) * 32767).astype("<i2")
        if (
            vad.is_speech(pcm.tobytes(), 16000)
            and np.dot(frame, frame) > 320 * 0.002**2
        ):
            voiced += 1
            if voiced >= 6:
                return True
    return False


def recognize(engine, request):
    import numpy as np

    from core.protocol import RecognitionMessage

    start = time.time()
    samples = np.frombuffer(base64.b64decode(request.data, validate=True), dtype="<f4")
    text = (
        engine(
            samples,
            lid=options.language,
            itn=options.itn,
            chunk_size=options.segment,
            overlap=options.overlap,
        ).text
        if speech(samples)
        else ""
    )
    return RecognitionMessage(
        request.task_id,
        True,
        len(samples) / 16000,
        request.time_start,
        start,
        time.time(),
        text,
    )


def run():
    # Windowed PyInstaller has no sys.stdin/stdout. Use the inherited pipes directly.
    key = win32file.ReadFile(win32api.GetStdHandle(-10), 64)[1].decode()
    if len(key) != 64:
        return
    from websockets.sync.server import serve

    from core.protocol import AudioMessage

    engine = load()

    def handle(ws):
        if ws.recv(timeout=3) != key:
            return
        ws.send("ready")
        for data in ws:
            request = AudioMessage.from_dict(json.loads(data))
            if request.is_final and request.source == "mic":
                ws.send(recognize(engine, request).to_json())
            del data, request

    with serve(
        handle,
        "127.0.0.1",
        options.port,
        compression=None,
        max_size=128 << 20,
        origins=[None],
        close_timeout=1,
    ) as server:
        port = server.socket.getsockname()[1]
        win32file.WriteFile(win32api.GetStdHandle(-11), f"{port}\n".encode())
        server.serve_forever()
