import unittest

from rpg_field_lab.auto_move import ARRIVAL_TIMEOUT, SEARCH_TIMEOUT, AutoMove, MoveState
from rpg_field_lab.recognition import Observation


MARKER = (844, 241)
VISIBLE = Observation(marker=MARKER, arrived=False)
HIDDEN = Observation(marker=None, arrived=False)
ARRIVED = Observation(marker=MARKER, arrived=True)


class AutoMoveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.movement = AutoMove()
        self.movement.start(now=0.0)

    def test_search_waits_then_requests_one_click(self) -> None:
        self.assertIsNone(self.movement.observe(HIDDEN, now=0.5))
        self.assertEqual(self.movement.state, MoveState.SEARCHING)
        self.assertEqual(self.movement.observe(VISIBLE, now=1.0), MARKER)
        self.assertEqual(self.movement.state, MoveState.MOVING)
        self.assertIsNone(self.movement.observe(VISIBLE, now=1.5))

    def test_marker_loss_stops_without_another_click(self) -> None:
        self.assertEqual(self.movement.observe(VISIBLE, now=0.5), MARKER)
        self.assertIsNone(self.movement.observe(HIDDEN, now=1.0))
        self.assertEqual(self.movement.state, MoveState.STOPPED)
        self.assertIn("目印", self.movement.reason)
        self.assertIsNone(self.movement.observe(VISIBLE, now=1.5))

    def test_only_consecutive_arrival_readings_complete_the_run(self) -> None:
        self.movement.observe(VISIBLE, now=0.5)
        self.assertIsNone(self.movement.observe(ARRIVED, now=1.0))
        self.assertEqual(self.movement.state, MoveState.VERIFYING)
        self.assertIsNone(self.movement.observe(VISIBLE, now=1.5))
        self.assertEqual(self.movement.state, MoveState.MOVING)
        self.assertIsNone(self.movement.observe(ARRIVED, now=2.0))
        self.assertIsNone(self.movement.observe(ARRIVED, now=2.5))
        self.assertEqual(self.movement.state, MoveState.COMPLETE)
        self.assertIsNone(self.movement.observe(VISIBLE, now=3.0))

    def test_already_arrived_completes_without_clicking(self) -> None:
        self.assertIsNone(self.movement.observe(ARRIVED, now=0.5))
        self.assertEqual(self.movement.state, MoveState.COMPLETE)

    def test_expired_search_cannot_send_input(self) -> None:
        self.assertIsNone(self.movement.observe(VISIBLE, now=SEARCH_TIMEOUT))
        self.assertEqual(self.movement.state, MoveState.STOPPED)
        self.assertIn("目印", self.movement.reason)

    def test_arrival_has_its_own_deadline_and_never_retries_click(self) -> None:
        found_at = SEARCH_TIMEOUT - 0.5
        self.assertEqual(self.movement.observe(VISIBLE, now=found_at), MARKER)
        self.assertIsNone(self.movement.observe(ARRIVED, now=found_at + ARRIVAL_TIMEOUT - 0.5))
        self.assertEqual(self.movement.state, MoveState.VERIFYING)
        self.assertIsNone(self.movement.observe(ARRIVED, now=found_at + ARRIVAL_TIMEOUT))
        self.assertEqual(self.movement.state, MoveState.STOPPED)
        self.assertIn("到着", self.movement.reason)
