from dataclasses import replace
import unittest

from rpg_field_lab.hunt import (
    Action, Drop, Enemy, EnemyState, HuntRun, HuntSettings, LootFilter, Companion, CompanionState, Observation,
    Phase, World, parse_patrol_route,
)
from rpg_field_lab.hunt_scene import POTION_LIMIT, SLOTS, SPAWN, Arena, Scenario


class HuntTests(unittest.TestCase):
    def simulate(self, scenario: Scenario, *, initial_inventory: list[Drop] | None = None, **overrides) -> tuple:
        config = {"max_kills": 1, **overrides}
        settings = HuntSettings(**config)
        run = HuntRun(settings, now=0)
        arena = Arena(scenario, patrol_route=settings.patrol_route)
        if initial_inventory is not None:
            arena.inventory = initial_inventory.copy()
        actions = []
        outcomes = []
        for tick in range(250):
            enemy = Enemy(SPAWN, arena.enemy_state, arena.enemy_hp) if arena.enemy_state is not None else None
            observed = Observation(
                world=arena.world, player=arena.player, hp=arena.hp, enemy=enemy, drops=tuple(arena.drops),
                material_count=arena.inventory.count(Drop.MATERIAL), crystal_count=arena.inventory.count(Drop.CRYSTAL),
                free_slots=SLOTS - len(arena.inventory), potions=arena.potions, companion=arena.companion,
            )
            decision = run.advance(observed, now=tick * 0.12)
            if decision.action is not None:
                actions.append(decision.action)
                arena.perform(decision.action, decision.destination or run.target, decision.item)
            if decision.event is not None:
                outcomes.append((decision.event, decision.detail))
            if not run.active:
                self.assertIsNone(run.advance(observed, now=tick * 0.12 + 1).action)
                return run, arena, actions, outcomes
            if decision.cycle_complete:
                arena.respawn()
        self.fail(f"{scenario.name} did not stop")

    def test_pickup_after_the_last_kill(self) -> None:
        run, arena, actions, outcomes = self.simulate(Scenario.NORMAL)
        self.assertEqual((run.kills, run.pickups), (1, 1))
        self.assertEqual(arena.inventory, [Drop.MATERIAL])
        self.assertEqual(actions, [Action.MOVE] * 5 + [Action.ATTACK] * 3 + [Action.PICKUP])
        self.assertEqual([name for name, _ in outcomes], ["target", "kill", "loot"])

    def test_direct_pickup_never_sends_a_pickup_action(self) -> None:
        run, arena, actions, outcomes = self.simulate(Scenario.DIRECT)
        self.assertEqual((run.kills, run.pickups), (1, 1))
        self.assertEqual(arena.inventory, [Drop.MATERIAL])
        self.assertNotIn(Action.PICKUP, actions)
        self.assertEqual(outcomes[-1], ("loot", "所持品へ直接取得"))

    def test_missing_disallowed_or_unknown_drops(self) -> None:
        cases = ((Scenario.NO_DROP, "ドロップなし", True),
                 (Scenario.OTHER_DROP, "対象外の品", True),
                 (Scenario.UNKNOWN_DROP, "取得可否不明", True),
                 (Scenario.NORMAL, "設定により地面の品を見送り", False))
        for scenario, reason, pick_up in cases:
            with self.subTest(scenario=scenario):
                run, _, actions, outcomes = self.simulate(scenario, pick_up=pick_up)
                self.assertEqual((run.kills, run.pickups), (1, 0))
                self.assertNotIn(Action.PICKUP, actions)
                self.assertEqual(outcomes[-1], ("skip", reason))

    def test_pickup_that_removes_the_drop_without_transfer(self) -> None:
        run, arena, actions, outcomes = self.simulate(Scenario.PICKUP_FAILED)
        self.assertEqual((run.kills, run.pickups), (1, 0))
        self.assertEqual(arena.drops, [])
        self.assertEqual(arena.inventory, [])
        self.assertEqual(actions.count(Action.PICKUP), 1)
        self.assertEqual(outcomes[-1][0], "skip")

    def test_target_or_world_that_is_invalid_from_the_start(self) -> None:
        for scenario in (Scenario.UNKNOWN_ENEMY, Scenario.BUSY, Scenario.OUTSIDE, Scenario.FULL):
            with self.subTest(scenario=scenario):
                run, _, actions, _ = self.simulate(scenario)
                self.assertEqual(actions, [])
                self.assertEqual((run.kills, run.pickups), (0, 0))

    def test_interruption_after_the_first_attack(self) -> None:
        cases = {
            Scenario.LOST_ENEMY: "見失いました",
            Scenario.LOW_HP: "HP",
            Scenario.DEAD: "死亡",
            Scenario.DISCONNECTED: "切断",
            Scenario.DIALOG: "確認ダイアログ",
            Scenario.ATTACK_TIMEOUT: "進行",
        }
        for scenario, reason in cases.items():
            with self.subTest(scenario=scenario):
                run, _, actions, _ = self.simulate(scenario)
                self.assertIn(reason, run.reason)
                self.assertEqual((run.kills, run.pickups), (0, 0))
                self.assertEqual(actions, [Action.MOVE] * 5 + [Action.ATTACK])

    def test_last_inventory_slot_is_counted_before_stop(self) -> None:
        run, arena, actions, _ = self.simulate(Scenario.NORMAL, max_kills=SLOTS + 1)
        self.assertEqual((run.kills, run.pickups, len(arena.inventory)), (SLOTS, SLOTS, SLOTS))
        self.assertEqual(actions.count(Action.PICKUP), SLOTS)
        self.assertIn("満杯", run.reason)

    def test_runtime_limit_stops_before_pickup(self) -> None:
        run, _, actions, _ = self.simulate(Scenario.NORMAL, max_seconds=1)
        self.assertEqual(actions, [Action.MOVE] * 5 + [Action.ATTACK] * 3)
        self.assertEqual((run.kills, run.pickups), (0, 0))
        self.assertIn("稼働時間", run.reason)

    def test_heal_then_resume_original_attack_and_collect_loot(self) -> None:
        run, arena, actions, outcomes = self.simulate(Scenario.RECOVERY)
        self.assertEqual(actions, [Action.MOVE] * 5 + [Action.ATTACK, Action.HEAL, Action.ATTACK, Action.ATTACK, Action.PICKUP])
        self.assertEqual((run.kills, run.pickups, arena.hp, arena.potions), (1, 1, 90, POTION_LIMIT - 1))
        self.assertEqual([event for event, _ in outcomes], ["target", "heal", "kill", "loot"])

    def test_missing_potions_stops_only_when_healing_is_needed(self) -> None:
        run, _, actions, _ = self.simulate(Scenario.NO_POTIONS)
        self.assertEqual(actions, [Action.MOVE] * 5 + [Action.ATTACK])
        self.assertIn("残数が0", run.reason)

        run, _, actions, _ = self.simulate(Scenario.NO_POTIONS, recovery_threshold=0)
        self.assertNotIn(Action.HEAL, actions)
        self.assertEqual((run.kills, run.pickups), (1, 1))

    def test_partial_recovery_is_not_confirmed_or_retried(self) -> None:
        for scenario in (Scenario.NO_HEAL_EFFECT, Scenario.NO_HEAL_CONSUMPTION):
            with self.subTest(scenario=scenario):
                run, _, actions, outcomes = self.simulate(scenario)
                self.assertEqual(actions, [Action.MOVE] * 5 + [Action.ATTACK, Action.HEAL])
                self.assertEqual([event for event, _ in outcomes], ["target"])
                self.assertIn("確認できませんでした", run.reason)

    def test_potion_stock_persists_across_encounters(self) -> None:
        run, arena, actions, _ = self.simulate(Scenario.RECOVERY, max_kills=POTION_LIMIT + 1)
        self.assertEqual(actions.count(Action.HEAL), POTION_LIMIT)
        self.assertEqual((run.kills, run.pickups, arena.potions), (POTION_LIMIT, POTION_LIMIT, 0))
        self.assertIn("残数が0", run.reason)

    def test_recovery_can_start_before_target_selection_and_yield_to_emergency_stop(self) -> None:
        observed = Observation(World.ARENA, (1, 1), 50, None, (), 0, 0, SLOTS, 1, Companion(CompanionState.ACTIVE, 100))
        run = HuntRun(HuntSettings(), now=0)
        self.assertEqual(run.advance(observed, now=0.1).action, Action.HEAL)
        self.assertIsNone(run.target)
        self.assertEqual(run.status_phase, Phase.RECOVERY)
        self.assertIsNone(run.advance(replace(observed, hp=30, potions=0), now=0.2).action)
        self.assertEqual(run.status_phase, Phase.STOPPED)
        self.assertIn("下限", run.reason)

    def test_invalid_recovery_thresholds_are_rejected(self) -> None:
        for threshold in (-1, 30, 101):
            with self.subTest(threshold=threshold), self.assertRaises(ValueError):
                HuntSettings(recovery_threshold=threshold)

    def test_companion_scenarios_stop_before_another_action(self) -> None:
        cases = ((Scenario.COMPANION_LOW_HP, "停止下限"), (Scenario.COMPANION_DOWN, "戦闘不能"), (Scenario.COMPANION_UNREADABLE, "読み取れません"))
        for scenario, reason in cases:
            with self.subTest(scenario=scenario):
                run, _, actions, _ = self.simulate(scenario)
                self.assertEqual(actions, [Action.MOVE] * 5 + [Action.ATTACK])
                self.assertEqual((run.kills, run.pickups), (0, 0))
                self.assertIn(reason, run.reason)

    def test_companion_threshold_is_independent_and_inclusive(self) -> None:
        run, _, _, _ = self.simulate(Scenario.COMPANION_LOW_HP, companion_minimum_hp=20)
        self.assertIn("20%", run.reason)
        run, _, _, _ = self.simulate(Scenario.COMPANION_LOW_HP, companion_minimum_hp=19)
        self.assertEqual((run.kills, run.pickups), (1, 1))
        for invalid in (0, 101):
            with self.assertRaises(ValueError):
                HuntSettings(companion_minimum_hp=invalid)

    def test_unreadable_companion_blocks_potion_use(self) -> None:
        observed = Observation(World.ARENA, (1, 1), 50, None, (), 0, 0, SLOTS, 1, Companion(CompanionState.UNKNOWN, None))
        run = HuntRun(HuntSettings(), now=0)
        self.assertIsNone(run.advance(observed, now=0.1).action)
        self.assertFalse(run.active)
        self.assertIn("同行者", run.reason)

    def test_pickup_filters_on_simultaneous_drops(self) -> None:
        cases = ((LootFilter.MATERIAL, [Drop.MATERIAL]), (LootFilter.CRYSTAL, [Drop.CRYSTAL]),
                 (LootFilter.BOTH, [Drop.MATERIAL, Drop.CRYSTAL]))
        for loot_filter, expected in cases:
            with self.subTest(loot_filter=loot_filter):
                run, arena, actions, _ = self.simulate(Scenario.MIXED_DROPS, loot_filter=loot_filter)
                self.assertEqual(arena.inventory, expected)
                self.assertEqual(run.pickups, len(expected))
                self.assertEqual(actions.count(Action.PICKUP), len(expected))

        run, arena, actions, _ = self.simulate(Scenario.MIXED_DROPS, loot_filter=LootFilter.BOTH, pick_up=False)
        self.assertEqual((run.kills, run.pickups, arena.inventory), (1, 0, []))
        self.assertNotIn(Action.PICKUP, actions)

    def test_crystal_pickup_verifies_crystal_count(self) -> None:
        run, arena, actions, _ = self.simulate(Scenario.CRYSTAL_DROP, loot_filter=LootFilter.CRYSTAL)
        self.assertEqual((run.received[Drop.CRYSTAL], run.received[Drop.MATERIAL], arena.inventory), (1, 0, [Drop.CRYSTAL]))
        self.assertEqual(actions.count(Action.PICKUP), 1)

        run, arena, actions, outcomes = self.simulate(Scenario.CRYSTAL_PICKUP_FAILED, loot_filter=LootFilter.CRYSTAL)
        self.assertEqual((run.kills, run.pickups, arena.inventory, arena.drops), (1, 0, [], []))
        self.assertEqual(actions.count(Action.PICKUP), 1)
        self.assertIn("訓練結晶", outcomes[-1][1])

    def test_other_inventory_change_does_not_confirm_requested_crystal(self) -> None:
        ready = Enemy(SPAWN, EnemyState.READY, 1)
        defeated = replace(ready, state=EnemyState.DEFEATED, hp=0)
        observed = Observation(World.ARENA, (6, 1), 100, ready, (), 0, 0, SLOTS, 3, Companion(CompanionState.ACTIVE, 100))
        run = HuntRun(HuntSettings(max_kills=1, loot_filter=LootFilter.CRYSTAL), now=0)
        run.advance(observed, now=0.1)
        self.assertIs(run.advance(observed, now=0.2).action, Action.ATTACK)
        floor = replace(observed, enemy=defeated, drops=(Drop.CRYSTAL,))
        run.advance(floor, now=0.3)
        self.assertIs(run.advance(floor, now=0.4).item, Drop.CRYSTAL)
        wrong_item = replace(floor, drops=(), material_count=1, free_slots=SLOTS - 1)
        self.assertIsNone(run.advance(wrong_item, now=0.5).event)
        self.assertEqual(run.advance(wrong_item, now=3).event, "skip")
        self.assertEqual(run.pickups, 0)

    def test_mixed_loot_respects_the_last_available_slot(self) -> None:
        run, arena, actions, _ = self.simulate(Scenario.MIXED_DROPS, loot_filter=LootFilter.BOTH, max_kills=4,
                                              initial_inventory=[Drop.OTHER] * (SLOTS - 1))
        self.assertEqual((run.kills, run.pickups, len(arena.inventory)), (1, 1, SLOTS))
        self.assertEqual(arena.drops, [Drop.CRYSTAL])
        self.assertIn("満杯", run.reason)
        self.assertEqual(actions.count(Action.PICKUP), 1)

    def test_two_confirmed_direct_transfers_are_recorded_before_full_stop(self) -> None:
        ready = Enemy(SPAWN, EnemyState.READY, 1)
        before = Observation(World.ARENA, (6, 1), 100, ready, (), 0, 0, 2, 3, Companion(CompanionState.ACTIVE, 100))
        run = HuntRun(HuntSettings(max_kills=1), now=0)
        run.advance(before, now=0.1)
        self.assertIs(run.advance(before, now=0.2).action, Action.ATTACK)
        after = replace(before, enemy=replace(ready, hp=0, state=EnemyState.DEFEATED),
                        material_count=1, crystal_count=1, free_slots=0)
        self.assertEqual(run.advance(after, now=0.3).event, "kill")
        first = run.advance(after, now=0.4)
        second = run.advance(after, now=0.5)
        self.assertEqual([(first.item, first.quantity), (second.item, second.quantity)], [(Drop.MATERIAL, 1), (Drop.CRYSTAL, 1)])
        self.assertIsNone(first.action)
        self.assertIsNone(second.action)
        self.assertEqual(run.pickups, 2)
        self.assertIn("満杯", run.reason)

    def test_empty_arena_patrols_configured_waypoints_in_order(self) -> None:
        run, _, actions, outcomes = self.simulate(Scenario.EMPTY_PATROL, patrol_route=((1, 2), (3, 2)), max_seconds=2)
        self.assertTrue(actions)
        self.assertTrue(all(action is Action.PATROL for action in actions))
        self.assertEqual(outcomes[:3], [("waypoint", f"巡回地点 {cell} に到着") for cell in ((1, 2), (3, 2), (1, 2))])
        self.assertIn("稼働時間", run.reason)

    def test_patrol_yields_to_combat_and_resumes_at_the_next_waypoint(self) -> None:
        run, _, _, outcomes = self.simulate(Scenario.PATROL, max_kills=2)
        self.assertEqual((run.kills, run.pickups), (2, 2))
        labels = [event for event, _ in outcomes]
        self.assertEqual(labels[:6], ["waypoint", "waypoint", "target", "kill", "loot", "waypoint"])
        self.assertIn("(8, 1)", outcomes[5][1])

    def test_patrol_stops_without_repeating_a_blocked_action(self) -> None:
        run, arena, actions, outcomes = self.simulate(Scenario.PATROL_BLOCKED)
        self.assertEqual(arena.player, (1, 1))
        self.assertEqual(actions, [Action.PATROL])
        self.assertEqual(outcomes, [])
        self.assertIn("巡回地点 (3, 1)", run.reason)
        self.assertIn("現在地 (1, 1)", run.reason)

    def test_patrol_settings_reject_invalid_entries_and_allow_stationary_search(self) -> None:
        self.assertEqual(parse_patrol_route("1,2  3,2"), ((1, 2), (3, 2)))
        self.assertEqual(parse_patrol_route("   "), ())
        with self.assertRaises(ValueError):
            parse_patrol_route("1,2,3")
        for invalid in (((1, 1),), ((1, 1), (1, 1)), ((1, 1), (10, 1)), ((1, 1), (1, -1))):
            with self.subTest(route=invalid), self.assertRaises(ValueError):
                HuntSettings(patrol_route=invalid)
        run, _, actions, _ = self.simulate(Scenario.EMPTY_PATROL, patrol_route=())
        self.assertEqual(actions, [])
        self.assertIn("攻撃対象が見つかりません", run.reason)
