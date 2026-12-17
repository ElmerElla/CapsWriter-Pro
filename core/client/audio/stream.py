"""Single sounddevice stream, adapted from CapsWriter-Offline v2.6."""

import math
import time

import numpy as np
import sounddevice as sd


def normalize(rms):
    return min(1.0, max(0.0, rms - 0.006) / 0.154) ** 0.6


def devices():
    return {
        item["name"]: item["index"]
        for item in sd.query_devices()
        if item["max_input_channels"]
        and sd.query_hostapis(item["hostapi"])["name"] == "Windows WASAPI"
    }


class AudioStreamManager:
    def __init__(self, name=""):
        self.blocks = None
        self.level = (0.0, 0.0)
        index = devices()[name] if name else None
        device = sd.query_devices(index, kind="input")
        self.name = device["name"]
        self.rate = int(device["default_samplerate"])
        self.stream = sd.InputStream(
            device=index,
            samplerate=self.rate,
            channels=1,
            dtype="float32",
            blocksize=round(self.rate * 0.02),
            latency="low",
            callback=self._audio_callback,
        )
        self.stream.start()

    def _audio_callback(self, indata, frames, info, status):
        blocks = self.blocks
        if blocks is None:
            return
        samples = indata[:, 0].copy()
        blocks.append(samples)
        # Match the 2048-sample visual envelope independently of the smaller capture blocks.
        meter = self.meter
        offset = 0
        while offset < frames and blocks is self.blocks:
            count = min(2048 - meter[0], frames - offset)
            part = samples[offset : offset + count]
            meter[0] += count
            meter[1] += float(np.dot(part, part))
            offset += count
            if meter[0] == 2048:
                if blocks is self.blocks:
                    self.level = (
                        normalize(math.sqrt(meter[1] / 2048)),
                        time.monotonic(),
                    )
                meter[:] = [0, 0.0]

    def begin(self):
        self.level = (0.0, 0.0)
        self.meter = [0, 0.0]
        self.blocks = []

    def end(self):
        blocks, self.blocks = self.blocks, None
        return blocks

    def close(self):
        self.end()
        self.stream.close()
