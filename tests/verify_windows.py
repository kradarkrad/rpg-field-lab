"""Verify the live Windows fixture in an interactive desktop session."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import tkinter as tk
import unittest
from unittest.mock import patch

from rpg_field_lab.auto_move import ARRIVAL_TIMEOUT, MoveState
from rpg_field_lab.capture import require_test_window_focus
from rpg_field_lab.fixture_layout import WINDOW_TITLE
from rpg_field_lab.test_window import LocalTestWindow, MARKER_POSITION


class WindowsMovementTests(unittest.TestCase):
    simulated_focus = False

    def setUp(self) -> None:
        temporary = TemporaryDirectory(prefix="rpg-field-move-")
        self.addCleanup(temporary.cleanup)
        self.log_path = Path(temporary.name) / "auto-move.jsonl"
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.title(WINDOW_TITLE)
        self.root.geometry("+24+24")
        self.root.resizable(False, False)
        self.callback_errors = []
        self.root.report_callback_exception = self.report_callback_exception
        self.app = LocalTestWindow(self.root, log_path=self.log_path)
        self.app.pack()
        self.clicks = []
        self.app.field.bind("<<AutoMoveClick>>", self.note_click, add="+")
        self.root.update()
        self.root.focus_force()
        self.root.update()
        if self.simulated_focus:
            self.has_focus = True
            focus_check = patch("rpg_field_lab.test_window.require_test_window_focus", self.check_simulated_focus)
            focus_check.start()
            self.addCleanup(focus_check.stop)
        else:
            try:
                require_test_window_focus(self.app.winfo_id())
            except RuntimeError as error:
                self.fail(f"{error} 前面にできるPowerShellから実行するか、--simulated-focus を指定してください。")

    def check_simulated_focus(self, _widget_id: int) -> None:
        if not self.has_focus:
            raise RuntimeError("テスト画面がフォーカスを失いました。")

    def report_callback_exception(self, _error_type, error, _traceback) -> None:
        self.callback_errors.append(error)

    def note_click(self, event: tk.Event) -> None:
        self.clicks.append((event.x, event.y))

    def wait_for(self, condition, timeout: float = ARRIVAL_TIMEOUT + 3.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.root.update()
            if self.callback_errors:
                raise self.callback_errors[0]
            if condition():
                return
            time.sleep(0.01)
        self.fail(f"State: {self.app.auto_move.state.name}. {self.app.auto_move.reason}")

    def events(self) -> list[dict]:
        return [json.loads(line) for line in self.log_path.read_text(encoding="utf-8").splitlines()]

    def assert_stopped(self, reason: str, clicks: int) -> None:
        self.wait_for(lambda: self.app.auto_move.state is MoveState.STOPPED)
        self.assertIn(reason, self.app.auto_move.reason)
        self.assertIsNone(self.app.auto_timer)
        self.assertIsNone(self.app.move_timer)
        self.assertEqual(len(self.clicks), clicks)
        events = self.events()
        self.assertEqual(sum(event["event"] == "click" for event in events), clicks)
        self.assertEqual(events[-1]["state"], "STOPPED")
        self.assertIn(reason, events[-1]["reason"])

    def test_reaches_the_marker_at_least_19_times_in_20_runs(self) -> None:
        arrivals = 0
        failures = []
        for _ in range(20):
            self.app.reset()
            self.app.auto_button.invoke()
            self.wait_for(lambda: not self.app.auto_move.active)
            if self.app.auto_move.state is MoveState.COMPLETE and self.app.position == MARKER_POSITION:
                arrivals += 1
            else:
                failures.append(self.app.auto_move.reason)
        print(f"\nArrivals: {arrivals}/20", flush=True)
        self.assertGreaterEqual(arrivals, 19, failures)

        events = self.events()
        starts = [event for event in events if event.get("state") == "SEARCHING"]
        logged_arrivals = [event for event in events if event.get("state") == "COMPLETE"]
        self.assertEqual(len(starts), 20)
        self.assertEqual(len({event["run_id"] for event in starts}), 20)
        self.assertEqual(len(logged_arrivals), arrivals)
        self.assertTrue(all(event["timestamp"] for event in events))
        self.assertTrue(all(point == MARKER_POSITION for point in self.clicks))

    def test_escape_stops_the_run_after_one_click(self) -> None:
        self.app.auto_button.invoke()
        self.wait_for(lambda: len(self.clicks) == 1)
        self.app.field.event_generate("<KeyPress-Escape>")
        self.assert_stopped("Esc", clicks=1)

    def test_focus_loss_prevents_the_first_click(self) -> None:
        other = tk.Toplevel(self.root)
        other.title("Focus test")
        other.geometry("280x120+90+100")
        other.update()
        self.root.focus_force()
        self.root.update()
        self.app.auto_button.invoke()
        other.focus_force()
        if self.simulated_focus:
            self.has_focus = False
        self.assert_stopped("フォーカス", clicks=0)

    def test_marker_loss_stops_after_one_click(self) -> None:
        self.app.auto_button.invoke()
        self.wait_for(lambda: len(self.clicks) == 1)
        self.app.marker_button.invoke()
        self.assert_stopped("目印", clicks=1)
        self.assertNotEqual(self.app.position, MARKER_POSITION)

    def test_arrival_timeout_does_not_retry_the_click(self) -> None:
        self.app.field.bind("<<AutoMoveClick>>", self.note_click)
        self.app.auto_button.invoke()
        self.assert_stopped("到着", clicks=1)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulated-focus", action="store_true", help="Simulate foreground selection only.")
    args, unittest_args = parser.parse_known_args()
    WindowsMovementTests.simulated_focus = args.simulated_focus
    unittest.main(argv=[__file__, *unittest_args], verbosity=2)
