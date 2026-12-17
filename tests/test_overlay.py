from unittest import TestCase
from PySide6.QtCore import QRect
from core.client.overlay import origin, spin_angle, bars_image
from core.settings import Settings


class PositionTests(TestCase):
    def test_codex_default(self):
        self.assertEqual(Settings().placement, "cursor")
        self.assertEqual(origin(QRect(0, 0, 1600, 900), 88, 46), (756, 845))

    def test_secondary_150(self):
        self.assertEqual(origin(QRect(-1280, -80, 1280, 688), 88, 46), (-684, 553))

    def test_center(self):
        self.assertEqual(origin(QRect(0, 0, 1440, 960), 88, 46, True), (676, 457))

    def test_spin_and_quiet(self):
        self.assertEqual(
            [spin_angle(t) for t in (0, 0.03, 0.04, 1, 2)], [0, 0, -6, -180, 0]
        )
        img = bars_image([3] * 6)
        self.assertEqual(
            [
                img.pixelColor(i, 7).red()
                for i in range(28)
                if img.pixelColor(i, 7).red() == 255
            ],
            [255] * 6,
        )
