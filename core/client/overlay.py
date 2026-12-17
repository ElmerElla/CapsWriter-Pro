import ctypes
import math
import time
from functools import lru_cache
import numpy as np

from PySide6.QtCore import QRectF, Qt, QTimer
from PySide6.QtGui import QColor, QImage, QGuiApplication, QPainter
from PySide6.QtWidgets import QWidget


class Wave:
    def __init__(self, reduced=False):
        self.reduced = reduced
        self.values = [0.0] * 6
        self.elapsed = 0.0
        self.last = 0.0
        self.bars = [3.0] * 6

    def frame(self, t, level, age):
        if t - self.last >= 1 / 30:
            self.bars = self.heights(t, t - self.last, level, age)
            self.last = t
        return self.bars

    def heights(self, t, dt, level, age):
        dt = max(0, min(dt, 1 / 15))
        self.elapsed += dt
        t = self.elapsed
        result = []
        for i, w in enumerate((0.64, 0.88, 1, 1, 0.82, 0.58)):
            factor = (
                0.8
                if self.reduced
                else 0.72 + 0.28 * math.sin((4.6 + 0.71 * i) * t + 1.67 * i)
            )
            goal = 0 if age > 0.3 else level * w * factor
            tau = 0.04 if goal > self.values[i] else 0.16
            self.values[i] += (goal - self.values[i]) * (1 - math.exp(-dt / tau))
            s = t - i * 0.0275
            progress = max(0, min(s / 0.09, 1, (0.265 - s) / 0.15))
            pulse = 0 if self.reduced else 0.5 - 0.5 * math.cos(math.pi * progress)
            result.append(3 + 13 * max(pulse, self.values[i]))
        return result


def spin_angle(t):
    return -6 * (math.floor(30 * t) % 60)


def origin(area, width, height, centered=False):
    # All dimensions are Qt logical pixels. Exclude the taskbar and respect
    # negative origins on monitors to the left or above the primary screen.
    x = area.x() + (area.width() - width) // 2
    y = (area.height() - height) // 2 if centered else area.height() - 32 - height // 2
    return x, area.y() + max(0, y)


@lru_cache(maxsize=180)
def ring(angle, dpr):
    # A soft radial profile keeps the thin spinner legible at fractional DPI.
    side = round(16 * dpr)
    y, x = np.mgrid[:side, :side]
    x = (x + 0.5 - side / 2) / dpr
    y = (y + 0.5 - side / 2) / dpr
    radius = np.hypot(x, y)
    phase = np.arctan2(y, x) + math.radians(angle)
    arc = np.clip((np.cos(phase) - 0.71) * 5 + 0.5, 0, 1)
    alpha = (155 - 124 * arc) * np.exp(
        -0.5 * ((radius - 4.54) / (0.48 + 0.12 / dpr)) ** 2
    )
    buf = np.rint(alpha).astype(np.uint8)
    image = QImage(buf.data, side, side, side, QImage.Format_Grayscale8).copy()
    image.setDevicePixelRatio(dpr)
    return image


def bars_image(heights):
    # Four subpixel samples per pixel, matching the compact canvas at 100%.
    y, x = np.mgrid[-8:8, 0:28]
    i = np.minimum(x // 5, 5)
    half = np.array(heights)[i] / 2
    coverage = np.zeros_like(x)
    for dx, dy in ((0.375, 0.125), (0.875, 0.375), (0.125, 0.625), (0.625, 0.875)):
        distance = np.maximum(0, np.abs(y + dy) - half + 1)
        coverage += (x + dx - 1.5 - i * 5) ** 2 + distance**2 <= 0.94**2
    buf = (coverage * 255 / 4 + 0.25).astype(np.uint8)
    return QImage(buf.data, 28, 16, 28, QImage.Format_Grayscale8).copy()


class Overlay(QWidget):
    def __init__(self):
        super().__init__(
            None,
            Qt.Tool
            | Qt.FramelessWindowHint
            | Qt.WindowStaysOnTopHint
            | Qt.WindowDoesNotAcceptFocus
            | Qt.WindowTransparentForInput,
        )
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_ShowWithoutActivating)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFixedSize(88, 46)
        self.timer = QTimer(self, timerType=Qt.PreciseTimer)
        self.timer.timeout.connect(self.update)
        self.waiting = False

    def listen(self, point, audio, motion="system", placement="cursor"):
        screen = QGuiApplication.screenAt(point) or QGuiApplication.primaryScreen()
        self.setScreen(screen)
        centered = placement == "center"
        area = screen.geometry() if centered else screen.availableGeometry()
        self.move(*origin(area, self.width(), self.height(), centered))
        enabled = ctypes.c_int(1)
        ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)
        self.wave = Wave(
            motion == "reduced" or (motion == "system" and not enabled.value)
        )
        self.audio = audio
        self.waiting = False
        self.start = time.monotonic()
        self.show()
        self.timer.start(round(1000 / max(60, screen.refreshRate())))

    def wait(self):
        self.waiting = True
        self.start = time.monotonic()
        self.update()

    def clear(self):
        self.timer.stop()
        self.hide()
        self.audio = None

    def paintEvent(self, event):
        now = time.monotonic()
        t = now - self.start
        p = QPainter(self)
        p.setRenderHint(QPainter.Antialiasing)
        p.setPen(Qt.NoPen)
        for i in range(6, 0, -1):
            p.setBrush(QColor(0, 0, 0, 7 - i))
            p.drawRoundedRect(
                QRectF(8 - i, 12 - i, 72 + 2 * i, 30 + 2 * i), 15 + i, 15 + i
            )
        p.setBrush(Qt.black)
        p.drawRoundedRect(QRectF(8, 8, 72, 30), 15, 15)
        if self.waiting:
            angle = 0 if self.wave.reduced else spin_angle(t)
            p.drawImage(36, 15, ring(angle, self.devicePixelRatioF()))
        else:
            level, stamp = self.audio.level
            heights = self.wave.frame(t, level, now - stamp)
            if self.devicePixelRatioF() == 1:
                p.drawImage(30, 15, bars_image(heights))
            else:
                p.setBrush(Qt.white)
                for i, h in enumerate(heights):
                    p.drawRoundedRect(QRectF(30.5 + i * 5, 23 - h / 2, 2, h), 1, 1)
        p.end()
