"""Run hunting acceptance checks on the original Tkinter test screen."""

import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic, sleep
import tkinter as tk
import unittest
from unittest.mock import patch

from rpg_field_lab.capture import require_test_window_focus
from rpg_field_lab.fixture_layout import HUNT_WINDOW_TITLE
from rpg_field_lab.hunt import Drop, LootFilter
from rpg_field_lab.hunt_scene import POTION_LIMIT, SPAWN, Scenario
from rpg_field_lab.hunt_window import SKIP_FLOOR_LOOT, HuntWindow


class WindowsHuntingTests(unittest.TestCase):
    simulated_focus = False

    def setUp(self) -> None:
        temporary = TemporaryDirectory(prefix="rpg-field-hunt-")
        self.addCleanup(temporary.cleanup)
        self.log_path = Path(temporary.name) / "hunt.jsonl"
        self.root = tk.Tk()
        self.addCleanup(self.root.destroy)
        self.root.title(HUNT_WINDOW_TITLE)
        self.root.geometry("+24+24")
        self.root.resizable(False, False)
        self.callback_errors = []
        self.root.report_callback_exception = lambda _type, error, _traceback: self.callback_errors.append(error)
        self.app = HuntWindow(self.root, log_path=self.log_path)
        self.app.pack()
        self.root.update()
        self.root.focus_force()
        self.root.update()
        if self.simulated_focus:
            self.foreground = True
            focus = patch("rpg_field_lab.hunt_window.require_test_window_focus", self.check_focus)
            focus.start()
            self.addCleanup(focus.stop)
        else:
            require_test_window_focus(self.app.winfo_id())

    def check_focus(self, _widget_id: int) -> None:
        if not self.foreground:
            raise RuntimeError("テスト画面がフォーカスを失いました。")

    def wait_for(self, condition, timeout: float = 8.0) -> None:
        deadline = monotonic() + timeout
        while monotonic() < deadline:
            self.root.update()
            if self.callback_errors:
                raise self.callback_errors[0]
            if condition():
                return
            sleep(0.01)
        self.fail(f"Timed out in {self.app.status.cget('text')}")

    def start(self, scenario: Scenario = Scenario.NORMAL, *, kills: int = 1, seconds: int = 60) -> None:
        self.app.scenario.set(scenario.value)
        self.app.max_kills.set(str(kills))
        self.app.max_seconds.set(str(seconds))
        self.app.start_button.invoke()
        self.assertTrue(self.app.run.active)

    def events(self) -> list[dict]:
        data = self.log_path.read_text(encoding="utf-8").splitlines()
        return [event for line in data if (event := json.loads(line))["run_id"] == self.app.run_id]

    def actions(self) -> list[str]:
        return [event["action"] for event in self.events() if event["event"] == "action"]

    def finish(self) -> list[dict]:
        self.wait_for(lambda: not self.app.run.active)
        self.assertIsNone(self.app.timer)
        events = self.events()
        self.assertEqual(events[-1]["event"], "stop")
        self.assertEqual((events[-1]["kills"], events[-1]["pickups"]), (self.app.run.kills, self.app.run.pickups))
        return events

    def test_normal_attack_and_pickup_20_times(self) -> None:
        successful = 0
        for _ in range(20):
            self.start()
            events = self.finish()
            actions = [event for event in events if event["event"] == "action"]
            self.assertTrue(all(event["target_cell"] == list(SPAWN) for event in actions))
            material_count = self.app.read_screen().material_count
            looted = [event["quantity"] for event in events if event["event"] == "loot"]
            if (self.app.run.kills, self.app.run.pickups, material_count, looted) == (1, 1, 1, [1]):
                self.assertEqual(self.actions(), ["MOVE"] * 5 + ["ATTACK"] * 3 + ["PICKUP"])
                self.assertIn("討伐数", self.app.run.reason)
                successful += 1
        print(f"\nCompleted with confirmed loot: {successful}/20", flush=True)
        self.assertGreaterEqual(successful, 19)

    def test_repeated_cycles_and_runtime_limit(self) -> None:
        self.start(kills=3)
        events = self.finish()
        self.assertEqual((self.app.run.kills, self.app.run.pickups, self.app.read_screen().material_count), (3, 3, 3))
        self.assertEqual([event["quantity"] for event in events if event["event"] == "loot"], [1, 1, 1])
        self.assertEqual(self.actions().count("PICKUP"), 3)

        self.start(seconds=1)
        events = self.finish()
        self.assertIn("稼働時間", events[-1]["reason"])
        self.assertNotIn("PICKUP", self.actions())

    def test_recovers_from_screen_evidence_then_resumes(self) -> None:
        self.start(Scenario.RECOVERY)
        events = self.finish()
        observed = self.app.read_screen()
        self.assertEqual((self.app.run.kills, self.app.run.pickups), (1, 1))
        self.assertEqual((observed.hp, observed.potions), (90, POTION_LIMIT - 1))
        self.assertEqual(self.actions(), ["MOVE"] * 5 + ["ATTACK", "HEAL", "ATTACK", "ATTACK", "PICKUP"])
        applied = [entry for entry in events if entry["event"] == "action" and entry["action"] == "HEAL"]
        confirmed = [entry for entry in events if entry["event"] == "heal"]
        self.assertEqual([(entry["hp"], entry["potions"]) for entry in applied], [(50, POTION_LIMIT)])
        self.assertEqual([(entry["hp"], entry["potions"]) for entry in confirmed], [(90, POTION_LIMIT - 1)])

    def test_stops_on_no_potions_or_unconfirmed_healing(self) -> None:
        cases = (
            (Scenario.NO_POTIONS, "残数が0", [], 50, 0),
            (Scenario.NO_HEAL_EFFECT, "確認できませんでした", ["HEAL"], 50, POTION_LIMIT - 1),
            (Scenario.NO_HEAL_CONSUMPTION, "確認できませんでした", ["HEAL"], 90, POTION_LIMIT),
        )
        for scenario, reason, recovery_actions, hp, potions in cases:
            with self.subTest(scenario=scenario):
                self.start(scenario)
                events = self.finish()
                self.assertIn(reason, events[-1]["reason"])
                self.assertEqual(self.actions(), ["MOVE"] * 5 + ["ATTACK"] + recovery_actions)
                self.assertFalse(any(entry["event"] == "heal" for entry in events))
                observed = self.app.read_screen()
                self.assertEqual((observed.hp, observed.potions), (hp, potions))

    def test_reads_companion_status_and_stops_before_another_action(self) -> None:
        cases = (
            (Scenario.COMPANION_LOW_HP, "停止下限", "ACTIVE", 20),
            (Scenario.COMPANION_DOWN, "戦闘不能", "DOWN", 0),
            (Scenario.COMPANION_UNREADABLE, "読み取れません", "UNKNOWN", None),
        )
        for scenario, reason, state, hp in cases:
            with self.subTest(scenario=scenario):
                self.start(scenario)
                entries = self.finish()
                observed = self.app.read_screen()
                self.assertEqual(observed.hp, 100)
                self.assertEqual((observed.companion.state.name, observed.companion.hp), (state, hp))
                self.assertEqual(self.actions(), ["MOVE"] * 5 + ["ATTACK"])
                self.assertEqual((self.app.run.kills, self.app.run.pickups), (0, 0))
                self.assertIn(reason, entries[-1]["reason"])
                self.assertIn(reason, self.app.status.cget("text"))
                self.assertEqual((entries[-1]["companion_state"], entries[-1]["companion_hp"]), (state, hp))

        self.app.companion_minimum_hp.set("19")
        self.start(Scenario.COMPANION_LOW_HP)
        self.finish()
        self.assertEqual((self.app.run.kills, self.app.run.pickups), (1, 1))
        self.assertEqual(self.app.read_screen().companion.hp, 20)

    def test_direct_pickup_missing_drop_and_failed_pickup(self) -> None:
        cases = (
            (Scenario.DIRECT, 1, 0), (Scenario.NO_DROP, 0, 0),
            (Scenario.OTHER_DROP, 0, 0), (Scenario.UNKNOWN_DROP, 0, 0), (Scenario.PICKUP_FAILED, 0, 1),
        )
        for scenario, expected_loot, inputs in cases:
            with self.subTest(scenario=scenario):
                self.start(scenario)
                events = self.finish()
                self.assertEqual((self.app.run.kills, self.app.run.pickups), (1, expected_loot))
                self.assertEqual(self.app.read_screen().material_count, expected_loot)
                self.assertEqual(self.actions().count("PICKUP"), inputs)
                self.assertEqual(events[-2]["event"], "loot" if expected_loot else "skip")
                self.assertIn(events[-2]["detail"], self.app.status.cget("text"))

    def test_filters_material_and_crystal_from_the_same_screen(self) -> None:
        cases = (
            (LootFilter.MATERIAL.value, [Drop.MATERIAL.value], (1, 0)),
            (LootFilter.CRYSTAL.value, [Drop.CRYSTAL.value], (0, 1)),
            (LootFilter.BOTH.value, [Drop.MATERIAL.value, Drop.CRYSTAL.value], (1, 1)),
            (SKIP_FLOOR_LOOT, [], (0, 0)),
        )
        for selection, picked, counts in cases:
            with self.subTest(selection=selection):
                self.app.pickup.set(selection)
                self.start(Scenario.MIXED_DROPS)
                entries = self.finish()
                observed = self.app.read_screen()
                self.assertEqual((observed.material_count, observed.crystal_count), counts)
                self.assertEqual((entries[-1]["material_pickups"], entries[-1]["crystal_pickups"]), counts)
                self.assertEqual([entry["item"] for entry in entries if entry.get("action") == "PICKUP"], picked)
                self.assertEqual([entry["item"] for entry in entries if entry["event"] == "loot"], picked)

    def test_crystal_is_only_counted_if_its_inventory_count_increases(self) -> None:
        self.app.pickup.set(LootFilter.CRYSTAL.value)
        for scenario, expected in ((Scenario.CRYSTAL_DROP, 1), (Scenario.CRYSTAL_PICKUP_FAILED, 0)):
            with self.subTest(scenario=scenario):
                self.start(scenario)
                entries = self.finish()
                self.assertEqual(self.actions().count("PICKUP"), 1)
                self.assertEqual(self.app.read_screen().crystal_count, expected)
                self.assertEqual(entries[-1]["crystal_pickups"], expected)
                self.assertEqual(entries[-2]["event"], "loot" if expected else "skip")
                self.assertEqual(entries[-2]["item"], Drop.CRYSTAL.value)

    def test_patrol_visits_registered_points_without_an_enemy(self) -> None:
        route = self.app.patrol_route
        route.delete(0, "end")
        route.insert(0, "1,2 10,2")
        self.app.start_button.invoke()
        self.assertIsNone(self.app.run)
        self.assertIn("範囲", self.app.status.cget("text"))

        route.delete(0, "end")
        route.insert(0, "1,2 3,2")
        self.start(Scenario.EMPTY_PATROL, seconds=3)
        entries = self.finish()
        reached = [entry for entry in entries if entry["event"] == "waypoint"]
        self.assertEqual([entry["target_cell"] for entry in reached[:3]], [[1, 2], [3, 2], [1, 2]])
        self.assertTrue(all(entry["target_cell"] == entry["player_cell"] for entry in reached))
        self.assertTrue(self.actions())
        self.assertEqual(set(self.actions()), {"PATROL"})
        self.assertIn("稼働時間", entries[-1]["reason"])

    def test_patrol_switches_to_combat_then_resumes_after_pickup(self) -> None:
        self.start(Scenario.PATROL, kills=2)
        entries = self.finish()
        outcomes = [entry for entry in entries if entry["event"] in ("waypoint", "target", "kill", "loot")]
        self.assertEqual([entry["event"] for entry in outcomes[:6]], ["waypoint", "waypoint", "target", "kill", "loot", "waypoint"])
        loot_at = next(index for index, entry in enumerate(entries) if entry["event"] == "loot")
        resumed = next(entry for entry in entries[loot_at + 1:] if entry.get("action") == "PATROL")
        self.assertEqual(resumed["target_cell"], [8, 1])
        self.assertEqual(outcomes[5]["player_cell"], [8, 1])
        self.assertEqual((self.app.run.kills, self.app.run.pickups, self.app.read_screen().material_count), (2, 2, 2))

    def test_patrol_blocked_records_position_and_destination_without_retry(self) -> None:
        self.start(Scenario.PATROL_BLOCKED)
        entries = self.finish()
        self.assertEqual(self.actions(), ["PATROL"])
        self.assertEqual(self.app.read_screen().player, (1, 1))
        self.assertEqual(entries[-1]["player_cell"], [1, 1])
        self.assertEqual(entries[-1]["next_waypoint"], [3, 1])
        self.assertIn("進めませんでした", entries[-1]["reason"])

    def test_rejects_invalid_targets_or_stops_on_interruptions(self) -> None:
        cases = (
            (Scenario.BUSY, "攻撃できる対象", 0), (Scenario.UNKNOWN_ENEMY, "攻撃できる対象", 0),
            (Scenario.OUTSIDE, "狩場外", 0), (Scenario.FULL, "満杯", 0),
            (Scenario.LOW_HP, "HP", 1), (Scenario.DEAD, "死亡", 1),
            (Scenario.DISCONNECTED, "切断", 1), (Scenario.DIALOG, "確認ダイアログ", 1),
            (Scenario.LOST_ENEMY, "見失い", 1), (Scenario.ATTACK_TIMEOUT, "進行", 1),
        )
        for scenario, reason, attacks in cases:
            with self.subTest(scenario=scenario):
                self.start(scenario)
                events = self.finish()
                self.assertEqual((self.app.run.kills, self.app.run.pickups), (0, 0))
                self.assertEqual(self.actions(), (["MOVE"] * 5 + ["ATTACK"]) if attacks else [])
                self.assertIn(reason, events[-1]["reason"])

    def test_escape_and_loss_of_focus_cancel_pending_operations(self) -> None:
        self.start()
        self.wait_for(lambda: "ATTACK" in self.actions())
        self.app.canvas.event_generate("<KeyPress-Escape>")
        self.assertIn("Esc", self.finish()[-1]["reason"])
        self.assertEqual(self.actions(), ["MOVE"] * 5 + ["ATTACK"])

        self.start()
        self.wait_for(lambda: "ATTACK" in self.actions())
        if self.simulated_focus:
            self.foreground = False
        else:
            other = tk.Toplevel(self.root)
            other.title("Focus test")
            other.update()
            other.focus_force()
        self.assertIn("フォーカス", self.finish()[-1]["reason"])
        self.assertEqual(self.actions(), ["MOVE"] * 5 + ["ATTACK"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--simulated-focus", action="store_true", help="Simulate foreground selection only.")
    args, unittest_args = parser.parse_known_args()
    WindowsHuntingTests.simulated_focus = args.simulated_focus
    unittest.main(argv=[__file__, *unittest_args], verbosity=2)
