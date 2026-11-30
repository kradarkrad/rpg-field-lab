from datetime import datetime, timedelta, timezone
import json
import unittest

from rpg_field_lab.hunt_report import format_report, summarize


START = datetime(2026, 11, 29, 15, tzinfo=timezone.utc)


def record(run_id: str, event: str, seconds: int = 0, **details: object) -> str:
    return json.dumps({"run_id": run_id, "event": event,
                       "timestamp": (START + timedelta(seconds=seconds)).isoformat(), **details})


class HuntReportTests(unittest.TestCase):
    def test_interleaved_old_and_new_runs_count_confirmed_events(self) -> None:
        runs, invalid = summarize([
            record("old", "start", scenario="通常・地面から拾得"),
            record("live", "start", seconds=1),
            record("old", "kill", seconds=2),
            record("old", "loot", seconds=3, item="訓練素材", quantity=2),
            record("live", "kill", seconds=4),
            record("old", "loot", seconds=5, item="訓練結晶", quantity=1),
            record("old", "action", seconds=6, action="HEAL"),
            record("old", "heal", seconds=7),
            record("old", "action", seconds=8, action="PATROL"),
            record("old", "waypoint", seconds=9),
            record("live", "skip", seconds=10, item="訓練結晶", quantity=1),
            record("live", "action", seconds=11, action="PICKUP", item="訓練結晶"),
            record("old", "stop", seconds=60, reason="所持品が満杯です。", kills=99, pickups=99),
            record("old", "kill", seconds=61),
        ])
        old, live = runs
        self.assertEqual(invalid, 0)
        self.assertEqual((old.kills, old.materials, old.crystals, old.heals, old.waypoints), (1, 2, 1, 1, 1))
        self.assertEqual(old.elapsed_seconds, 60)
        self.assertEqual((live.kills, live.pickups, live.elapsed_seconds), (1, 0, None))
        report = format_report(runs, invalid)
        self.assertIn("[終了] old  2026-11-30 00:00:00 JST  通常・地面から拾得", report)
        self.assertIn("[途中] live", report)
        self.assertIn("終了記録なし", report)
        self.assertIn("全体  2件（終了 1件・途中 1件）", report)
        self.assertIn("1分あたり 討伐 1.00  取得 3.00（所要時間を計算できる終了分 1件）", report)

    def test_aggregate_uses_total_duration_and_groups_patrol_stops(self) -> None:
        runs, invalid = summarize([
            record("short", "start"),
            record("short", "kill", seconds=5),
            record("short", "loot", seconds=6, item="訓練素材", quantity=2),
            record("short", "stop", seconds=30, reason="巡回地点 (3, 1) へ進めませんでした（現在地 (1, 1)）。"),
            record("long", "start", seconds=40),
            record("long", "kill", seconds=50),
            record("long", "loot", seconds=55, item="訓練結晶", quantity=1),
            record("long", "stop", seconds=130, reason="巡回地点 (8, 1) へ進めませんでした（現在地 (7, 1)）。"),
            record("missing-start", "kill", seconds=131),
            record("missing-start", "stop", seconds=132),
            record("zero-duration", "start", seconds=135),
            record("zero-duration", "kill", seconds=135),
            record("zero-duration", "stop", seconds=135),
        ])
        report = format_report(runs, invalid)
        self.assertIn("終了分の合計  討伐 4  素材 2  結晶 1", report)
        self.assertIn("1分あたり 討伐 1.00  取得 1.50（所要時間を計算できる終了分 2件）", report)
        self.assertIn("2件  巡回中の移動の詰まり", report)
        self.assertIn("[終了] missing-start  開始時刻の記録なし", report)

    def test_damaged_records_do_not_discard_other_valid_runs(self) -> None:
        runs, invalid = summarize([
            record("a", "start"),
            b"\xff\n",
            "",
            "[]",
            record("a", "loot", item="訓練結晶", quantity=True),
            record("a", "loot", item="訓練結晶", quantity=0),
            record("a", "kill", timestamp="2026-11-30T00:00:00"),
            record("a", "loot", item="訓練結晶", quantity=2),
            record("a", "stop", timestamp="2026-11-29T15:00:10Z"),
            '{"run_id": "truncated"',
        ])
        self.assertEqual(invalid, 6)
        self.assertEqual(len(runs), 1)
        self.assertEqual((runs[0].kills, runs[0].crystals, runs[0].elapsed_seconds), (0, 2, 10))
        self.assertIn("読み取れない行を 6件除外しました。", format_report(runs, invalid))
