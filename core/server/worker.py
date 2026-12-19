import base64
import json
import time
from pathlib import Path

import win32api
import win32file

from core import catalog, models, online, probe
from core.settings import Settings
from core.startup import MAX_OPTIONS, WIRE
from core.voice import FRAME, MIN_RMS, MIN_VOICED, below_speech_floor


def infer(engine, samples, options):
    if options.model.startswith("local:") and catalog.parts(options.model)[1] != "F":
        from types import SimpleNamespace
        import numpy as np

        limit = min(options.segment, 28) * 16000
        texts = []
        while len(samples):
            end = len(samples)
            if end > limit:
                # Search the last quarter using whole 20 ms frames, even for odd seconds.
                frame = 320
                start = limit - (limit // 4 // frame) * frame
                frames = samples[start:limit].reshape(-1, frame)
                quietest = int(np.argmin(np.mean(frames**2, axis=1)))
                end = start + quietest * frame + frame // 2
            stream = engine.create_stream()
            stream.accept_waveform(16000, samples[:end])
            engine.decode_stream(stream)
            texts.append(stream.result.text.strip())
            samples = samples[end:]
        return SimpleNamespace(text=" ".join(filter(None, texts)))
    return engine(
        samples,
        lid=options.language,
        itn=options.itn,
        chunk_size=options.segment,
        overlap=options.overlap,
    )


def load(options):
    if online.is_online(options.model):
        online.validate(options.model)
        return None
    path, kind, names, _ = catalog.parts(options.model)
    folder = Path(path)
    if models.managed(folder, resolve=True):
        if not models.owned(folder.resolve()):
            raise ValueError("Invalid installation record")
        if kind != models.package_kind(folder.resolve()) or names != list(
            catalog.files(kind)
        ):
            raise ValueError("安装类型不匹配")
        models.verify_files(folder)
    else:
        # External tensors have a mandatory "location" key. Reject even
        # ambiguous files before giving a filename to a native runtime.
        import mmap

        models.validate(options.model)
        for n in names:
            if n.lower().endswith(".onnx"):
                with (
                    (folder / n).open("rb") as file,
                    mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data,
                ):
                    if data.find(b"location") >= 0:
                        raise ValueError("请使用不引用外部数据的独立 ONNX 文件")
    paths = [str(folder / n) for n in names]
    if kind != "F":
        from sherpa_onnx import OfflineRecognizer as ASR

        if kind == "P":
            return ASR.from_paraformer(*paths, num_threads=2)
        if kind == "Z":
            return ASR.from_zipformer_ctc(*paths[:2], num_threads=2)
        if kind == "W":
            return ASR.from_whisper(
                *paths,
                language=""
                if options.language in ("auto", "yue")
                else options.language,
                num_threads=2,
            )
        return ASR.from_sense_voice(
            *paths, language=options.language, use_itn=options.itn, num_threads=2
        )
    from .inference import ASREngineConfig, SenseVoiceInference

    engine = SenseVoiceInference(
        ASREngineConfig(
            *paths,
            onnx_provider="CPU",
            top_k=options.top_k,
            hotwords=[
                line.strip()
                for line in options.server_words.splitlines()
                if line.strip() and not line.lstrip().startswith("#")
            ],
        )
    )
    return engine


def speech(samples):
    import numpy as np
    import webrtcvad

    if below_speech_floor(samples):
        return False

    frames = samples[: len(samples) // FRAME * FRAME].reshape(-1, FRAME)
    vad = webrtcvad.Vad(2)
    voiced = 0
    energy_floor = FRAME * MIN_RMS**2
    for start in range(0, len(frames), 32):
        batch = frames[start : start + 32]
        pcm = (np.clip(batch, -1, 1) * 32767).astype("<i2")
        for frame, data in zip(batch, pcm):
            if (
                vad.is_speech(data.tobytes(), 16000)
                and np.dot(frame, frame) > energy_floor
            ):
                voiced += 1
                if voiced >= MIN_VOICED:
                    return True
    return False


def recognize(engine, request, options):
    import numpy as np

    from core.protocol import RecognitionMessage

    start = time.time()
    pcm = request.data
    if isinstance(pcm, str):
        pcm = base64.b64decode(pcm, validate=True)
    samples = np.frombuffer(pcm, dtype="<f4")
    text = error = ""
    if speech(samples):
        if online.is_online(options.model):
            try:
                text = online.transcribe(
                    samples,
                    options.language,
                    request.task_id,
                    request.deadline,
                    options.model,
                )
            except online.Error as exc:
                error = exc.code
        else:
            text = infer(engine, samples, options).text
    return RecognitionMessage(
        request.task_id,
        True,
        len(samples) / 16000,
        request.time_start,
        start,
        time.time(),
        text,
        error=error,
    )


def sample(language, root=None):
    import numpy as np

    audio = np.frombuffer(probe.read(language, root), dtype="<i2").astype("f") / 32768
    if not speech(audio):
        raise ValueError(probe.REPAIR)
    return audio


def read_exact(count):
    data = bytearray()
    while len(data) < count:
        block = win32file.ReadFile(
            win32api.GetStdHandle(-10), min(65536, count - len(data))
        )[1]
        if not block:
            raise EOFError
        data.extend(block)
    return data


def run():
    # Windowed PyInstaller has no sys.stdin/stdout.
    def report(line):
        win32file.WriteFile(win32api.GetStdHandle(-11), f"{line}\n".encode())

    stage = "config"
    try:
        key = read_exact(64).decode("ascii")
        size = int.from_bytes(read_exact(4), "little")
        if not 0 < size <= MAX_OPTIONS:
            raise ValueError
        values = json.loads(read_exact(size).decode())
        if not isinstance(values, dict) or set(values) != set(WIRE):
            raise ValueError
        options = Settings(**values).validate(False)
        import numpy as np
        from websockets.sync.server import serve
        from core.protocol import PCM_PROTOCOL, AudioMessage

        if online.is_online(options.model):
            stage = "online"
            engine = load(options)
        else:
            stage = "resource"
            audio = sample(options.language)
            stage = "load"
            models.validate(options.model)
            engine = load(options)
            stage = "validate"
            infer(engine, np.zeros(16000, dtype=np.float32), options)
            if not infer(engine, audio, options).text.strip():
                raise ValueError
    except Exception:
        report(stage)
        return

    def handle(ws):
        if ws.recv(timeout=3) != key:
            return
        ws.send("ready")
        for data in ws:
            request = AudioMessage.from_wire(data)
            if request.is_final and request.source == "mic":
                ws.send(recognize(engine, request, options).to_json())
            del data, request

    try:
        server = serve(
            handle,
            "127.0.0.1",
            options.port,
            compression=None,
            select_subprotocol=lambda ws, offered: (
                PCM_PROTOCOL if PCM_PROTOCOL in offered else None
            ),
            max_size=128 << 20,
            origins=[None],
            close_timeout=1,
        )
    except OSError:
        report("port")
        return
    with server:
        port = server.socket.getsockname()[1]
        report(port)
        server.serve_forever()
