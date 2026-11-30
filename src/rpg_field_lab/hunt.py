"""Decisions for one target at a time in the local hunting test."""

from dataclasses import dataclass, replace
from enum import Enum


Cell = tuple[int, int]
COLS, ROWS = 10, 4
DEFAULT_PATROL_ROUTE = ((3, 1), (5, 1), (8, 1))
ACTION_TIMEOUT = 2.0
DROP_WAIT = 0.30
MAX_KILLS = 999
MAX_SECONDS = 9999


class World(Enum):
    ARENA = "訓練場"
    OUTSIDE = "狩場外"
    DEAD = "死亡"
    DISCONNECTED = "切断"
    BLOCKED = "確認ダイアログ"


class EnemyState(Enum):
    READY = "訓練スライム"
    BUSY = "他のプレイヤーが交戦中"
    UNKNOWN = "識別できない対象"
    DEFEATED = "撃破"


class CompanionState(Enum):
    ACTIVE = "行動可能"
    DOWN = "戦闘不能"
    UNKNOWN = "不明"


class Drop(Enum):
    MATERIAL = "訓練素材"
    CRYSTAL = "訓練結晶"
    OTHER = "対象外の品"
    UNKNOWN = "取得可否不明"


COLLECTIBLE_DROPS = (Drop.MATERIAL, Drop.CRYSTAL)


class LootFilter(str, Enum):
    MATERIAL = Drop.MATERIAL.value
    CRYSTAL = Drop.CRYSTAL.value
    BOTH = "訓練素材と訓練結晶"

    def accepts(self, item: Drop) -> bool:
        return item in COLLECTIBLE_DROPS and (self is LootFilter.BOTH or self.value == item.value)


class Action(Enum):
    MOVE = "接近"
    PATROL = "巡回"
    ATTACK = "攻撃"
    PICKUP = "拾得"
    HEAL = "回復"


class Phase(Enum):
    SEARCH = "探索"
    PATROL = "巡回"
    APPROACH = "接近"
    ATTACK = "攻撃"
    KILL_CONFIRMED = "撃破確認"
    PICKUP = "取得確認"
    RECOVERY = "回復確認"
    STOPPED = "停止"


@dataclass(frozen=True)
class Enemy:
    cell: Cell
    state: EnemyState
    hp: int


@dataclass(frozen=True)
class Companion:
    state: CompanionState
    hp: int | None


@dataclass(frozen=True)
class Observation:
    world: World
    player: Cell
    hp: int
    enemy: Enemy | None
    drops: tuple[Drop, ...]
    material_count: int
    crystal_count: int
    free_slots: int
    potions: int
    companion: Companion

    def count(self, item: Drop) -> int:
        if item is Drop.MATERIAL:
            return self.material_count
        if item is Drop.CRYSTAL:
            return self.crystal_count
        return 0


@dataclass(frozen=True)
class HuntSettings:
    minimum_hp: int = 30
    max_kills: int = 3
    max_seconds: int = 60
    pick_up: bool = True
    recovery_threshold: int = 50
    companion_minimum_hp: int = 30
    loot_filter: LootFilter = LootFilter.MATERIAL
    patrol_route: tuple[Cell, ...] = DEFAULT_PATROL_ROUTE

    def __post_init__(self) -> None:
        if not (1 <= self.minimum_hp <= 100 and 1 <= self.max_kills <= MAX_KILLS and 1 <= self.max_seconds <= MAX_SECONDS):
            raise ValueError(f"HP下限は1〜100、討伐上限は1〜{MAX_KILLS}、稼働上限は1〜{MAX_SECONDS}秒です。")
        if self.recovery_threshold != 0 and not self.minimum_hp < self.recovery_threshold <= 100:
            raise ValueError("回復開始HPは停止下限より高く、100%以下にしてください。0で無効にできます。")
        if not 1 <= self.companion_minimum_hp <= 100:
            raise ValueError("同行者HP下限は1〜100%です。")
        if self.patrol_route and len(set(self.patrol_route)) < 2:
            raise ValueError("巡回地点を2か所以上指定してください。空欄にするとその場で探索します。")
        if any(not in_arena(cell) for cell in self.patrol_route):
            raise ValueError(f"巡回地点はXが0〜{COLS - 1}、Yが0〜{ROWS - 1}の範囲にしてください。")


@dataclass(frozen=True)
class Decision:
    action: Action | None = None
    event: str | None = None
    detail: str | None = None
    cycle_complete: bool = False
    item: Drop | None = None
    quantity: int = 0
    destination: Cell | None = None


@dataclass(frozen=True)
class Recovery:
    hp: int
    potions: int
    started_at: float


def distance(a: Cell, b: Cell) -> int:
    return abs(a[0] - b[0]) + abs(a[1] - b[1])


def in_arena(cell: Cell) -> bool:
    return 0 <= cell[0] < COLS and 0 <= cell[1] < ROWS


def parse_patrol_route(value: str) -> tuple[Cell, ...]:
    try:
        pairs = (point.split(",") for point in value.replace("，", ",").split())
        return tuple((int(x), int(y)) for x, y in pairs)
    except ValueError as error:
        raise ValueError("巡回地点は「3,1 5,1 8,1」のように半角空白で区切ってください。") from error


class HuntRun:
    def __init__(self, settings: HuntSettings, now: float) -> None:
        self.settings = settings
        self.phase = Phase.SEARCH
        self.ends_at = now + settings.max_seconds
        self.deadline = now + ACTION_TIMEOUT
        self.target: Cell | None = None
        self.enemy_hp = 0
        self.inventory_before: dict[Drop, int] = {}
        self.attempted: set[Drop] = set()
        self.pending_item: Drop | None = None
        self.kills = 0
        self.received = dict.fromkeys(COLLECTIBLE_DROPS, 0)
        self.reason = ""
        self.recovery: Recovery | None = None
        self.waypoint_index = 0
        self.patrol_distance: int | None = None

    @property
    def active(self) -> bool:
        return self.phase is not Phase.STOPPED

    @property
    def status_phase(self) -> Phase:
        return Phase.RECOVERY if self.recovery is not None else self.phase

    @property
    def pickups(self) -> int:
        return sum(self.received.values())

    @property
    def waypoint(self) -> Cell | None:
        route = self.settings.patrol_route
        return route[self.waypoint_index] if route else None

    def stop(self, reason: str) -> Decision:
        self.phase = Phase.STOPPED
        self.reason = reason
        self.recovery = None
        return Decision()

    def advance(self, current: Observation, now: float) -> Decision:
        if not self.active:
            return Decision()
        if now >= self.ends_at:
            return self.stop("稼働時間の上限に達しました。")
        if current.world is not World.ARENA:
            return self.stop(f"画面の状態が「{current.world.value}」です。")
        if not in_arena(current.player):
            return self.stop(f"現在地 {current.player} が狩場外です。")
        if current.hp <= self.settings.minimum_hp:
            return self.stop("HPが下限に達しました。")
        if current.companion.state is CompanionState.DOWN:
            return self.stop("同行者が戦闘不能です。")
        if current.companion.state is not CompanionState.ACTIVE or current.companion.hp is None:
            return self.stop("同行者の状態を読み取れませんでした。")
        if current.companion.hp <= self.settings.companion_minimum_hp:
            return self.stop(f"同行者のHPが停止下限に達しました（{current.companion.hp}%）。")
        if self.recovery is not None:
            return self.confirm_recovery(current, now, self.recovery)
        if self.phase in (Phase.SEARCH, Phase.PATROL, Phase.APPROACH) and current.free_slots == 0:
            return self.stop("所持品が満杯です。")
        if current.free_slots > 0 and current.hp < 100 and current.hp <= self.settings.recovery_threshold:
            if current.potions == 0:
                return self.stop("回復が必要ですが、回復薬の残数が0です。")
            self.recovery = Recovery(current.hp, current.potions, now)
            return Decision(action=Action.HEAL)

        if self.phase in (Phase.SEARCH, Phase.PATROL):
            return self.search(current, now)
        if self.phase in (Phase.APPROACH, Phase.ATTACK):
            return self.fight(current, now)
        return self.collect(current, now)

    def confirm_recovery(self, current: Observation, now: float, previous: Recovery) -> Decision:
        elapsed = now - previous.started_at
        if elapsed >= ACTION_TIMEOUT:
            return self.stop("HPの増加と回復薬が1個減ったことを確認できませんでした。")
        if current.hp > previous.hp and current.potions == previous.potions - 1:
            self.recovery = None
            self.deadline += elapsed
            return Decision(event="heal", detail=f"回復確認 HP {previous.hp}% → {current.hp}%、回復薬 残り {current.potions}個")
        return Decision()

    def search(self, current: Observation, now: float) -> Decision:
        enemy = current.enemy
        waypoint = self.waypoint
        if waypoint is not None and (enemy is None or (self.phase is Phase.PATROL and current.player == waypoint)):
            return self.patrol(current.player, waypoint, now)
        if enemy is None:
            if now >= self.deadline:
                return self.stop("攻撃対象が見つかりませんでした。")
            return Decision()
        if enemy.state is not EnemyState.READY:
            self.stop("攻撃できる対象がいません。")
            return Decision(event="skip", detail=enemy.state.value)

        self.target = enemy.cell
        self.patrol_distance = None
        self.inventory_before = {item: current.count(item) for item in COLLECTIBLE_DROPS}
        self.attempted.clear()
        self.pending_item = None
        self.phase = Phase.APPROACH
        self.deadline = now + ACTION_TIMEOUT
        return Decision(event="target", detail=enemy.state.value)

    def patrol(self, player: Cell, waypoint: Cell, now: float) -> Decision:
        self.phase = Phase.PATROL
        self.target = None
        remaining = distance(player, waypoint)
        if remaining == 0:
            self.waypoint_index = (self.waypoint_index + 1) % len(self.settings.patrol_route)
            self.patrol_distance = None
            return Decision(event="waypoint", detail=f"巡回地点 {waypoint} に到着", destination=waypoint)
        if self.patrol_distance is None or remaining < self.patrol_distance:
            self.patrol_distance = remaining
            self.deadline = now + ACTION_TIMEOUT
            return Decision(action=Action.PATROL, destination=waypoint)
        if now >= self.deadline:
            return self.stop(f"巡回地点 {waypoint} へ進めませんでした（現在地 {player}）。")
        return Decision()

    def fight(self, current: Observation, now: float) -> Decision:
        enemy = current.enemy
        if enemy is None or enemy.cell != self.target:
            return self.stop("攻撃対象を見失いました。撃破は未確認です。")
        if enemy.state is EnemyState.DEFEATED and self.phase is Phase.ATTACK:
            self.kills += 1
            self.phase = Phase.KILL_CONFIRMED
            self.deadline = now + DROP_WAIT
            return Decision(event="kill", detail="撃破表示を確認")
        if enemy.state is not EnemyState.READY:
            return self.stop(f"攻撃対象の状態が「{enemy.state.value}」に変わりました。")
        if current.free_slots == 0:
            return self.stop("所持品が満杯です。")
        if now >= self.deadline:
            return self.stop("接近または攻撃の進行を確認できませんでした。")

        if distance(current.player, enemy.cell) > 1:
            if self.phase is Phase.APPROACH:
                return Decision(action=Action.MOVE)
            return self.stop("攻撃対象が射程外になりました。")
        if self.phase is Phase.APPROACH:
            self.phase = Phase.ATTACK
        elif enemy.hp >= self.enemy_hp:
            return Decision()

        self.enemy_hp = enemy.hp
        self.deadline = now + ACTION_TIMEOUT
        return Decision(action=Action.ATTACK)

    def collect(self, current: Observation, now: float) -> Decision:
        enemy = current.enemy
        if enemy is None or enemy.cell != self.target or enemy.state is not EnemyState.DEFEATED:
            return self.stop("撃破した対象とドロップの対応を確認できませんでした。")
        pending = self.pending_item
        if pending is not None and current.count(pending) == self.inventory_before[pending] + 1:
            return self.record_loot(current, now, pending, "地面から拾得")
        direct = self.direct_drop(current)
        if direct is not None:
            return self.record_loot(current, now, direct, "所持品へ直接取得")

        if current.free_slots == 0:
            return self.stop("所持品が満杯です。")
        if pending is not None:
            if now < self.deadline:
                return Decision()
            missed = Decision(event="skip", item=pending, detail=f"{pending.value}の所持数が1個増えず、取得を確認できませんでした。")
            return self.finish_item(current, now, missed)

        remaining = self.remaining_drops(current)
        if not remaining:
            if self.attempted:
                return self.finish_cycle(current, now, Decision())
            if now >= self.deadline:
                return self.finish_cycle(current, now, Decision(event="skip", detail="ドロップなし"))
            return Decision()

        item = next((drop for drop in remaining if self.settings.pick_up and self.settings.loot_filter.accepts(drop)), None)
        if item is None:
            item = remaining[0]
            if len(remaining) > 1:
                detail = "設定により見送り: " + "、".join(drop.value for drop in remaining)
            elif item not in COLLECTIBLE_DROPS:
                detail = item.value
            elif not self.settings.pick_up:
                detail = "設定により地面の品を見送り"
            else:
                detail = f"取得対象外のため見送り: {item.value}"
            return self.finish_cycle(current, now, Decision(event="skip", item=item, detail=detail))

        self.attempted.add(item)
        self.pending_item = item
        self.inventory_before[item] = current.count(item)
        self.phase = Phase.PICKUP
        self.deadline = now + ACTION_TIMEOUT
        return Decision(action=Action.PICKUP, item=item)

    def remaining_drops(self, current: Observation) -> tuple[Drop, ...]:
        return tuple(drop for drop in current.drops if drop not in self.attempted)

    def direct_drop(self, current: Observation) -> Drop | None:
        if self.attempted:
            return None
        return next((item for item in COLLECTIBLE_DROPS if current.count(item) > self.inventory_before[item]), None)

    def record_loot(self, current: Observation, now: float, item: Drop, method: str) -> Decision:
        count = current.count(item)
        quantity = count - self.inventory_before[item]
        self.inventory_before[item] = count
        self.received[item] += quantity
        return self.finish_item(current, now, Decision(event="loot", item=item, quantity=quantity, detail=method))

    def finish_item(self, current: Observation, now: float, decision: Decision) -> Decision:
        self.pending_item = None
        if self.direct_drop(current) is None and (current.free_slots == 0 or not self.remaining_drops(current)):
            return self.finish_cycle(current, now, decision)
        self.phase = Phase.KILL_CONFIRMED
        self.deadline = now + DROP_WAIT
        return decision

    def finish_cycle(self, current: Observation, now: float, decision: Decision) -> Decision:
        if current.free_slots == 0:
            self.stop("所持品が満杯です。")
        elif self.kills >= self.settings.max_kills:
            self.stop("討伐数の上限に達しました。")
        else:
            self.phase = Phase.SEARCH
            self.deadline = now + ACTION_TIMEOUT
        return replace(decision, cycle_complete=True)
