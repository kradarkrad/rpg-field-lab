import unittest

from PIL import Image, ImageDraw

from rpg_field_lab.fixture_layout import (
    FIELD_COLOR,
    FIELD_HEIGHT,
    FIELD_WIDTH,
    MARKER_COLOR,
    MARKER_RADIUS,
    STATUS_BACKGROUNDS,
)
from rpg_field_lab.recognition import Observation, recognize


class RecognitionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.image = Image.new("RGB", (FIELD_WIDTH + 24, FIELD_HEIGHT + 84), "#eeeeee")
        self.draw = ImageDraw.Draw(self.image)
        self.draw.rectangle((12, 38, 11 + FIELD_WIDTH, 37 + FIELD_HEIGHT), fill=FIELD_COLOR)
        self.set_status("待機中")

    def set_status(self, status: str) -> None:
        self.draw.rectangle((12, FIELD_HEIGHT + 46, 104, FIELD_HEIGHT + 72), fill=STATUS_BACKGROUNDS[status])

    def draw_marker(self, x: int, y: int) -> None:
        r = MARKER_RADIUS
        self.draw.polygon(((x, y - r), (x + r, y), (x, y + r), (x - r, y)), outline=MARKER_COLOR, width=3)

    def test_marker_is_reported_in_image_coordinates(self) -> None:
        self.draw_marker(700, 400)
        self.assertEqual(recognize(self.image), Observation(marker=(700, 400), arrived=False))

    def test_arrival_is_detected_below_field_only(self) -> None:
        self.draw.rectangle((240, 310, 270, 340), fill=STATUS_BACKGROUNDS["到着"])
        self.assertEqual(recognize(self.image), Observation(marker=None, arrived=False))
        self.set_status("到着")
        self.assertEqual(recognize(self.image), Observation(marker=None, arrived=True))

    def test_small_or_ambiguous_markers_are_ignored(self) -> None:
        self.draw.rectangle((200, 200, 210, 210), fill=MARKER_COLOR)
        self.assertIsNone(recognize(self.image).marker)
        self.draw_marker(300, 250)
        self.draw_marker(750, 500)
        self.assertIsNone(recognize(self.image).marker)

    def test_incomplete_frame_raises_instead_of_reporting_marker_missing(self) -> None:
        field_only = self.image.crop((12, 38, 12 + FIELD_WIDTH, 38 + FIELD_HEIGHT))
        with self.assertRaises(ValueError):
            recognize(field_only)
