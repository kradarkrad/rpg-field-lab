"""Decide when to click the marker and when to stop observing."""

from enum import Enum

from .recognition import Observation


SEARCH_TIMEOUT = 5.0
ARRIVAL_TIMEOUT = 5.0


class MoveState(Enum):
    IDLE = "待機"
    SEARCHING = "探索"
    MOVING = "移動"
    VERIFYING = "到着確認"
    COMPLETE = "完了"
    STOPPED = "停止"


class AutoMove:
    def __init__(self) -> None:
        self.state = MoveState.IDLE
        self.deadline = 0.0
        self.reason = ""

    @property
    def active(self) -> bool:
        return self.state in (MoveState.SEARCHING, MoveState.MOVING, MoveState.VERIFYING)

    def start(self, now: float) -> None:
        self.state = MoveState.SEARCHING
        self.deadline = now + SEARCH_TIMEOUT
        self.reason = ""

    def stop(self, reason: str) -> None:
        self.state = MoveState.STOPPED
        self.reason = reason

    def observe(self, observation: Observation, now: float) -> tuple[int, int] | None:
        if not self.active:
            return None
        if now >= self.deadline:
            if self.state is MoveState.SEARCHING:
                self.stop("目印が見つかりませんでした。")
            else:
                self.stop("制限時間内に到着を確認できませんでした。")
            return None

        if self.state is MoveState.SEARCHING:
            if observation.arrived:
                self.state = MoveState.COMPLETE
            elif observation.marker is not None:
                self.state = MoveState.MOVING
                self.deadline = now + ARRIVAL_TIMEOUT
                return observation.marker
        elif observation.marker is None:
            self.stop("移動中に目印が見つからなくなりました。")
        elif not observation.arrived:
            self.state = MoveState.MOVING
        elif self.state is MoveState.MOVING:
            self.state = MoveState.VERIFYING
        else:
            self.state = MoveState.COMPLETE

        return None
