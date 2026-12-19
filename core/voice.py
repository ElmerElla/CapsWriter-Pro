"""Shared necessary conditions for 16 kHz mono speech detection."""

FRAME = 320
MIN_VOICED = 6
MIN_RMS = 0.002


def below_speech_floor(samples):
    # No frame's RMS can exceed its peak. Leave a margin for float32
    # rounding. Never skip individual quiet frames in a stateful VAD.
    if len(samples) < MIN_VOICED * FRAME:
        return True
    peak = 0.95 * MIN_RMS
    return samples.max() <= peak and samples.min() >= -peak
