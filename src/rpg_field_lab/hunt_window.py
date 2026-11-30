"""Start the local Windows hunting and loot test window."""

from dataclasses import asdict
from pathlib import Path
from time import monotonic
import tkinter as tk
from tkinter import ttk
from uuid import uuid4

from .capture import capture_test_window, require_test_window_focus
from .fixture_layout import HUNT_WINDOW_TITLE
from .hunt import (
    MAX_KILLS, MAX_SECONDS, Drop, EnemyState, HuntRun, HuntSettings, LootFilter, Observation,
    Phase, World, parse_patrol_route,
)
from .hunt_scene import BACKGROUND, HEIGHT, WIDTH, Arena, Scenario, paint, recognize_arena
from .move_log import HUNT_LOG_PATH, append_move_event


OBSERVE_INTERVAL_MS = 120
SKIP_FLOOR_LOOT = "地面の品は見送り"
PICKUP_OPTIONS = tuple(option.value for option in LootFilter) + (SKIP_FLOOR_LOOT,)


class HuntWindow(ttk.Frame):
    def __init__(self, root: tk.Tk, *, log_path: Path = HUNT_LOG_PATH) -> None:
        super().__init__(root, padding=14)
        self.root = root
        self.log_path = log_path
        self.timer: str | None = None
        self.run: HuntRun | None = None
        self.run_id = ""
        self.last_outcome = ""
        self.log_failed = False
        self.arena = Arena()

        ttk.Label(self, text="狩りと拾得", font=("Yu Gothic UI", 16, "bold")).pack(anchor="w")

        selectors = ttk.Frame(self)
        selectors.pack(fill="x", pady=(8, 4))
        ttk.Label(selectors, text="再現ケース").pack(side="left")
        self.scenario = ttk.Combobox(selectors, state="readonly", width=30, values=[case.value for case in Scenario])
        self.scenario.pack(side="left", padx=(6, 18))
        self.scenario.set(Scenario.NORMAL.value)
        ttk.Label(selectors, text="取得対象").pack(side="left")
        self.pickup = ttk.Combobox(selectors, state="readonly", width=22, values=PICKUP_OPTIONS)
        self.pickup.pack(side="left", padx=(6, 0))
        self.pickup.set(Drop.MATERIAL.value)
        ttk.Label(selectors, text=f"{World.ARENA.value}  /  {EnemyState.READY.value}").pack(side="right")

        defaults = HuntSettings()
        health_limits = ttk.Frame(self)
        health_limits.pack(fill="x", pady=(0, 4))
        self.recovery_threshold = self.add_limit(health_limits, "回復開始HP (%)", defaults.recovery_threshold, 100, minimum=0)
        self.minimum_hp = self.add_limit(health_limits, "プレイヤーHP下限 (%)", defaults.minimum_hp, 100)
        self.companion_minimum_hp = self.add_limit(health_limits, "同行者HP下限 (%)", defaults.companion_minimum_hp, 100)

        route = ttk.Frame(self)
        route.pack(fill="x", pady=(0, 4))
        ttk.Label(route, text="巡回地点 (X,Y)").pack(side="left")
        self.patrol_route = ttk.Entry(route, width=31)
        self.patrol_route.insert(0, " ".join(f"{x},{y}" for x, y in defaults.patrol_route))
        self.patrol_route.pack(side="left", padx=6)
        ttk.Label(route, text="地点は空白で区切る。空欄ならその場で探索。").pack(side="left", padx=(2, 0))

        limits = ttk.Frame(self)
        limits.pack(fill="x", pady=(0, 8))
        self.max_kills = self.add_limit(limits, "討伐上限", defaults.max_kills, MAX_KILLS)
        self.max_seconds = self.add_limit(limits, "稼働上限 (秒)", defaults.max_seconds, MAX_SECONDS)
        self.start_button = ttk.Button(limits, text="狩りを開始", command=self.start)
        self.start_button.pack(side="right")
        self.stop_button = ttk.Button(limits, text="停止", command=lambda: self.stop("停止ボタンが押されました。"))
        self.stop_button.pack(side="right", padx=8)

        self.canvas = tk.Canvas(self, width=WIDTH, height=HEIGHT, background=BACKGROUND, highlightthickness=0)
        self.canvas.pack()
        self.status = ttk.Label(self, anchor="w", wraplength=WIDTH)
        self.status.pack(fill="x", pady=(8, 0))
        paint(self.canvas, self.arena)
        self.update_status()

        root.bind("<Escape>", self.stop_on_escape, add="+")
        root.bind("<FocusOut>", self.stop_on_focus_loss, add="+")

    def add_limit(self, parent: ttk.Frame, label: str, default: int, maximum: int, *, minimum: int = 1) -> ttk.Spinbox:
        ttk.Label(parent, text=label).pack(side="left")
        field = ttk.Spinbox(parent, from_=minimum, to=maximum, width=6)
        field.set(str(default))
        field.pack(side="left", padx=(6, 18))
        return field

    def start(self) -> None:
        if self.run is not None and self.run.active:
            return
        try:
            recovery_threshold = int(self.recovery_threshold.get())
            minimum_hp = int(self.minimum_hp.get())
            companion_minimum_hp = int(self.companion_minimum_hp.get())
            max_kills = int(self.max_kills.get())
            max_seconds = int(self.max_seconds.get())
        except ValueError:
            self.status.configure(text="設定値は整数で入力してください。")
            return

        try:
            pickup = self.pickup.get()
            pick_up = pickup != SKIP_FLOOR_LOOT
            settings = HuntSettings(
                minimum_hp=minimum_hp,
                max_kills=max_kills,
                max_seconds=max_seconds,
                pick_up=pick_up,
                recovery_threshold=recovery_threshold,
                companion_minimum_hp=companion_minimum_hp,
                loot_filter=LootFilter(pickup) if pick_up else LootFilter.MATERIAL,
                patrol_route=parse_patrol_route(self.patrol_route.get()),
            )
            scenario = Scenario(self.scenario.get())
        except ValueError as error:
            self.status.configure(text=str(error))
            return

        self.arena = Arena(scenario, patrol_route=settings.patrol_route)
        paint(self.canvas, self.arena)
        self.canvas.focus_set()
        self.run = HuntRun(settings, monotonic())
        self.run_id = uuid4().hex
        self.last_outcome = ""
        self.log_failed = False
        self.record("start", arena=World.ARENA.value, target=EnemyState.READY.value, scenario=scenario.value, **asdict(settings))
        self.record("state", state=self.run.phase.name)
        self.update_status()
        self.timer = self.after(OBSERVE_INTERVAL_MS, self.tick)

    def read_screen(self) -> Observation:
        with capture_test_window(widget_id=self.winfo_id()) as client:
            left = self.canvas.winfo_rootx() - self.root.winfo_rootx()
            top = self.canvas.winfo_rooty() - self.root.winfo_rooty()
            with client.crop((left, top, left + WIDTH, top + HEIGHT)) as field:
                return recognize_arena(field)

    def tick(self) -> None:
        self.timer = None
        run = self.run
        if run is None or not run.active:
            return

        phase = run.status_phase
        current = None
        try:
            require_test_window_focus(self.winfo_id())
            current = self.read_screen()
            require_test_window_focus(self.winfo_id())
            decision = run.advance(current, monotonic())
            item = decision.item.value if decision.item is not None else None
            destination = decision.destination if decision.destination is not None else run.target
            if decision.event is not None:
                self.record(decision.event, detail=decision.detail, target_cell=destination, player_cell=current.player, kills=run.kills,
                            item=item, quantity=decision.quantity, pickups=run.pickups,
                            hp=current.hp, potions=current.potions)
                if decision.event in ("loot", "skip", "heal", "waypoint"):
                    self.last_outcome = decision.detail or ""
                if decision.event == "loot":
                    self.last_outcome = f"{item} {decision.quantity}個（{decision.detail}）"
            if decision.action is not None:
                require_test_window_focus(self.winfo_id())
                self.arena.perform(decision.action, destination, decision.item)
                self.record("action", action=decision.action.name, target_cell=destination, player_cell=current.player, item=item,
                            hp=current.hp, potions=current.potions)
                paint(self.canvas, self.arena)
            if decision.cycle_complete and run.active:
                self.arena.respawn()
                paint(self.canvas, self.arena)
        except (OSError, RuntimeError, ValueError) as error:
            run.stop(str(error))

        if run.status_phase is not phase and run.active:
            self.record("state", state=run.status_phase.name)
        if run.active:
            self.update_status()
            self.timer = self.after(OBSERVE_INTERVAL_MS, self.tick)
        else:
            self.finish(run, current)

    def record(self, event: str, **details: object) -> None:
        try:
            append_move_event(self.log_path, self.run_id, event, **details)
        except OSError:
            self.log_failed = True

    def update_status(self) -> None:
        run = self.run
        active = run is not None and run.active
        for field in (self.recovery_threshold, self.minimum_hp, self.companion_minimum_hp,
                      self.max_kills, self.max_seconds, self.patrol_route):
            field.configure(state="disabled" if active else "normal")
        for selector in (self.scenario, self.pickup):
            selector.configure(state="disabled" if active else "readonly")
        self.start_button.configure(state="disabled" if active else "normal")
        self.stop_button.configure(state="normal" if active else "disabled")
        if run is None:
            text = "待機中"
        else:
            text = (f"{run.status_phase.value}　討伐 {run.kills}　取得 {run.pickups}"
                    f"（素材 {run.received[Drop.MATERIAL]}・結晶 {run.received[Drop.CRYSTAL]}）")
            if run.status_phase is Phase.PATROL:
                text += f"　次の巡回地点 {run.waypoint}"
            text += "　Escで停止" if active else f"　{run.reason}"
        if self.last_outcome:
            text += f"　{self.last_outcome}"
        if self.log_failed:
            text += "　操作ログに書き込めませんでした。"
        self.status.configure(text=text)

    def finish(self, run: HuntRun, current: Observation | None = None) -> None:
        if self.timer is not None:
            self.after_cancel(self.timer)
            self.timer = None
        self.record("stop", state="STOPPED", reason=run.reason, kills=run.kills, pickups=run.pickups,
                    player_cell=current.player if current is not None else None, next_waypoint=run.waypoint,
                    material_pickups=run.received[Drop.MATERIAL], crystal_pickups=run.received[Drop.CRYSTAL],
                    companion_state=current.companion.state.name if current is not None else None,
                    companion_hp=current.companion.hp if current is not None else None)
        self.update_status()

    def stop(self, reason: str) -> None:
        if self.run is not None and self.run.active:
            self.run.stop(reason)
            self.finish(self.run)

    def stop_on_escape(self, _event: tk.Event) -> str | None:
        if self.run is not None and self.run.active:
            self.stop("Escキーで緊急停止しました。")
            return "break"
        return None

    def stop_on_focus_loss(self, _event: tk.Event) -> None:
        if self.run is not None and self.run.active:
            try:
                require_test_window_focus(self.winfo_id())
            except RuntimeError as error:
                self.stop(str(error))


def main() -> None:
    root = tk.Tk()
    root.title(HUNT_WINDOW_TITLE)
    root.resizable(False, False)
    app = HuntWindow(root)
    app.pack()

    def close_window() -> None:
        app.stop("テスト画面を閉じました。")
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close_window)
    root.mainloop()


if __name__ == "__main__":
    main()
