"""Run the local desktop fixture for screen and input automation."""

import math
from pathlib import Path
from time import monotonic
import tkinter as tk
from tkinter import messagebox, ttk
from uuid import uuid4

from .auto_move import AutoMove, MoveState
from .capture import capture_test_window, require_test_window_focus
from .fixture_layout import (
    FIELD_COLOR,
    FIELD_HEIGHT,
    FIELD_WIDTH,
    MARKER_COLOR,
    MARKER_RADIUS,
    STATUS_BACKGROUNDS,
    WINDOW_TITLE,
)
from .move_log import MOVE_LOG_PATH, append_move_event
from .recognition import recognize

PLAYER_START = (160, 533)
MARKER_POSITION = (832, 203)
PLAYER_RADIUS = 12
MOVE_STEP = 8
FRAME_DELAY_MS = 16
OBSERVE_INTERVAL_MS = 120


class LocalTestWindow(ttk.Frame):
    def __init__(self, root: tk.Tk, *, log_path: Path = MOVE_LOG_PATH) -> None:
        super().__init__(root, padding=12)
        self.position: tuple[float, float] = PLAYER_START
        self.destination: tuple[int, int] | None = None
        self.move_timer: str | None = None
        self.auto_timer: str | None = None
        self.auto_move = AutoMove()
        self.log_path = log_path
        self.log_failed = False
        self.marker_visible = True

        ttk.Label(self, text="フィールドをクリックして青い円を移動します。").pack(anchor="w")

        self.field = tk.Canvas(
            self,
            width=FIELD_WIDTH,
            height=FIELD_HEIGHT,
            background=FIELD_COLOR,
            highlightthickness=0,
        )
        self.field.pack(pady=8)
        self.field.bind("<Button-1>", self.move_to_click)
        self.field.bind("<<AutoMoveClick>>", lambda event: self.move_to(event.x, event.y))

        for x in range(40, FIELD_WIDTH, 40):
            self.field.create_line(x, 0, x, FIELD_HEIGHT, fill="#253648")
        for y in range(40, FIELD_HEIGHT, 40):
            self.field.create_line(0, y, FIELD_WIDTH, y, fill="#253648")

        x, y = MARKER_POSITION
        self.field.create_polygon(
            x, y - MARKER_RADIUS, x + MARKER_RADIUS, y,
            x, y + MARKER_RADIUS, x - MARKER_RADIUS, y,
            fill="", outline=MARKER_COLOR, width=3, tags="marker",
        )
        self.player = self.field.create_oval(
            0, 0, 0, 0, fill="#38bdf8", outline="#e0f7ff", width=2,
        )
        self.field.tag_raise("marker")  # Keep the outline readable as the player crosses it.

        controls = ttk.Frame(self)
        controls.pack(fill="x")
        self.status = tk.Label(controls, anchor="w", padx=10, pady=4, width=10)
        self.status.pack(side="left")
        self.auto_button = ttk.Button(controls, text="自動移動を開始", command=self.start_auto_move)
        self.auto_button.pack(side="left", padx=8)
        self.auto_status = ttk.Label(controls)
        self.auto_status.pack(side="left")
        ttk.Button(controls, text="リセット", command=self.reset).pack(side="right")
        ttk.Button(controls, text="確認ダイアログ", command=self.show_confirmation).pack(
            side="right", padx=(0, 8),
        )
        self.marker_button = ttk.Button(
            controls, text="目印を隠す", width=14, command=self.toggle_marker,
        )
        self.marker_button.pack(side="right", padx=(0, 8))
        self.reset()
        root.bind("<Escape>", self.stop_on_escape, add="+")
        root.bind("<FocusOut>", self.stop_on_focus_loss, add="+")

    def move_to_click(self, event: tk.Event) -> None:
        self.cancel_auto_move("手動操作が行われました。")
        self.move_to(event.x, event.y)

    def move_to(self, x: int, y: int) -> None:
        inset = PLAYER_RADIUS + 2
        target = (
            min(max(x, inset), FIELD_WIDTH - inset),
            min(max(y, inset), FIELD_HEIGHT - inset),
        )
        if self.marker_visible and math.dist(target, MARKER_POSITION) <= MARKER_RADIUS:
            target = MARKER_POSITION

        self.stop_movement()
        self.destination = target
        self.status.configure(text="移動中", background=STATUS_BACKGROUNDS["移動中"], foreground="#1e3a8a")
        self.advance()

    def advance(self) -> None:
        self.move_timer = None
        if self.destination is None:
            return

        distance = math.dist(self.position, self.destination)
        if distance <= MOVE_STEP:
            self.position = self.destination
            self.destination = None
            self.draw_player()
            self.update_idle_status()
            return

        x, y = self.position
        target_x, target_y = self.destination
        fraction = MOVE_STEP / distance
        self.position = (x + (target_x - x) * fraction, y + (target_y - y) * fraction)
        self.draw_player()
        self.move_timer = self.after(FRAME_DELAY_MS, self.advance)

    def stop_movement(self) -> None:
        if self.move_timer is not None:
            self.after_cancel(self.move_timer)
            self.move_timer = None
        self.destination = None

    def draw_player(self) -> None:
        x, y = self.position
        radius = PLAYER_RADIUS
        self.field.coords(self.player, x - radius, y - radius, x + radius, y + radius)

    def update_idle_status(self) -> None:
        if self.marker_visible and self.position == MARKER_POSITION:
            self.status.configure(text="到着", background=STATUS_BACKGROUNDS["到着"], foreground="#14532d")
        else:
            self.status.configure(text="待機中", background=STATUS_BACKGROUNDS["待機中"], foreground="#27364a")

    def set_marker_visible(self, visible: bool) -> None:
        self.marker_visible = visible
        self.field.itemconfigure("marker", state="normal" if visible else "hidden")
        self.marker_button.configure(text="目印を隠す" if visible else "目印を表示")
        if self.destination is None:
            self.update_idle_status()

    def toggle_marker(self) -> None:
        self.set_marker_visible(not self.marker_visible)

    def start_auto_move(self) -> None:
        if self.auto_move.active:
            return
        self.stop_movement()
        self.update_idle_status()
        self.field.focus_set()
        self.auto_run_id = uuid4().hex
        self.log_failed = False
        self.auto_move.start(monotonic())
        self.record_auto_state()
        self.update_auto_status()
        self.auto_timer = self.after(OBSERVE_INTERVAL_MS, self.observe_auto_move)

    def observe_auto_move(self) -> None:
        self.auto_timer = None
        if not self.auto_move.active:
            return

        previous_state = self.auto_move.state
        try:
            require_test_window_focus(self.winfo_id())
            with capture_test_window(widget_id=self.winfo_id()) as image:
                observation = recognize(image)
            require_test_window_focus(self.winfo_id())
            marker = self.auto_move.observe(observation, monotonic())
            if marker is not None:
                self.click_recognized_marker(*marker)
        except (OSError, RuntimeError, ValueError) as error:
            self.auto_move.stop(str(error))

        if self.auto_move.state is MoveState.STOPPED:
            self.stop_movement()
            self.update_idle_status()
        if self.auto_move.state is not previous_state:
            self.record_auto_state()
        self.update_auto_status()
        if self.auto_move.active:
            self.auto_timer = self.after(OBSERVE_INTERVAL_MS, self.observe_auto_move)

    def click_recognized_marker(self, x: int, y: int) -> None:
        root = self.winfo_toplevel()
        x -= self.field.winfo_rootx() - root.winfo_rootx()
        y -= self.field.winfo_rooty() - root.winfo_rooty()
        if not (0 <= x < FIELD_WIDTH and 0 <= y < FIELD_HEIGHT):
            raise ValueError("認識した目印がフィールドの外にあります。")
        require_test_window_focus(self.winfo_id())
        self.field.event_generate("<<AutoMoveClick>>", x=x, y=y)
        self.record_auto_event("click", x=x, y=y)

    def record_auto_event(self, event: str, **details: object) -> None:
        try:
            append_move_event(self.log_path, self.auto_run_id, event, **details)
        except OSError:
            self.log_failed = True

    def record_auto_state(self) -> None:
        self.record_auto_event("state", state=self.auto_move.state.name, reason=self.auto_move.reason or None)

    def update_auto_status(self) -> None:
        text = f"自動移動 {self.auto_move.state.value}"
        if self.auto_move.reason:
            text += f"（{self.auto_move.reason}）"
        elif self.auto_move.active:
            text += "（Escで停止）"
        if self.log_failed:
            text += "（操作ログに書き込めません）"
        self.auto_status.configure(text=text)
        self.auto_button.configure(state="disabled" if self.auto_move.active else "normal")

    def clear_auto_timer(self) -> None:
        if self.auto_timer is not None:
            self.after_cancel(self.auto_timer)
            self.auto_timer = None

    def cancel_auto_move(self, reason: str) -> None:
        if self.auto_move.active:
            self.clear_auto_timer()
            self.auto_move.stop(reason)
            self.stop_movement()
            self.update_idle_status()
            self.record_auto_state()
            self.update_auto_status()

    def stop_on_escape(self, _event: tk.Event) -> str | None:
        if self.auto_move.active:
            self.cancel_auto_move("Escキーで緊急停止しました。")
            return "break"
        return None

    def stop_on_focus_loss(self, _event: tk.Event) -> None:
        if self.auto_move.active:
            try:
                require_test_window_focus(self.winfo_id())
            except RuntimeError as error:
                self.cancel_auto_move(str(error))

    def reset(self) -> None:
        self.cancel_auto_move("リセットされました。")
        self.auto_move = AutoMove()
        self.update_auto_status()
        self.stop_movement()
        self.position = PLAYER_START
        self.draw_player()
        self.set_marker_visible(True)

    def show_confirmation(self) -> None:
        self.cancel_auto_move("確認ダイアログが開かれました。")
        self.stop_movement()
        self.update_idle_status()
        messagebox.askokcancel(
            "操作の確認", "確認ダイアログの表示テストです。", parent=self.winfo_toplevel(),
        )


def main() -> None:
    root = tk.Tk()
    root.title(WINDOW_TITLE)
    root.resizable(False, False)
    app = LocalTestWindow(root)
    app.pack()

    def close_window() -> None:
        app.cancel_auto_move("テスト画面を閉じました。")
        root.destroy()

    root.protocol("WM_DELETE_WINDOW", close_window)
    root.mainloop()


if __name__ == "__main__":
    main()
