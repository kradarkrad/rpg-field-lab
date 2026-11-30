"""Render and read an original local arena for the hunting tests."""

from enum import Enum
import tkinter as tk

from PIL import Image, ImageColor

from .hunt import (
    COLLECTIBLE_DROPS, COLS, DEFAULT_PATROL_ROUTE, ROWS, Action, Cell, Drop, Enemy, EnemyState,
    Companion, CompanionState, Observation, World, distance,
)


WIDTH, HEIGHT = 896, 508
SLOTS = 6
POTION_LIMIT = 3
GRID_X, GRID_Y, TILE = 28, 164, 84
PLAYER_START = (1, 1)
PATROL_BARRIER = (2, 1)
COMPANION_CELL = (3, 3)
SPAWN = (7, 1)
MAX_ENEMY_HP = 3
BACKGROUND = "#142028"
PLAYER = "#51b5f5"
EMPTY = "#34434e"
HP = "#68d5a3"
POTION = "#80b9f8"
COMPANION_HP = "#b1a5f2"
COMPANION_COLORS = {
    CompanionState.ACTIVE: "#393853",
    CompanionState.DOWN: "#853741",
    CompanionState.UNKNOWN: "#565160",
}
WORLD_COLORS = {
    World.ARENA: "#225458",
    World.OUTSIDE: "#745529",
    World.DEAD: "#853741",
    World.DISCONNECTED: "#50496f",
    World.BLOCKED: "#60434e",
}
ENEMY_COLORS = {
    EnemyState.READY: "#f2758c",
    EnemyState.BUSY: "#e29c6b",
    EnemyState.UNKNOWN: "#7d8798",
    EnemyState.DEFEATED: "#377972",
}
DROP_COLORS = {
    Drop.MATERIAL: "#ffd274",
    Drop.CRYSTAL: "#54e1e6",
    Drop.OTHER: "#a99df0",
    Drop.UNKNOWN: "#a3aaaf",
}
TEXT = "#eef4f7"
MUTED = "#b6c7d1"


class Scenario(Enum):
    NORMAL = "通常・地面から拾得"
    PATROL = "巡回で敵を発見・拾得後に再開"
    EMPTY_PATROL = "敵なしで巡回を続ける"
    PATROL_BLOCKED = "巡回中に障害物で詰まる"
    CRYSTAL_DROP = "結晶だけドロップ"
    MIXED_DROPS = "素材と結晶が同時にドロップ"
    CRYSTAL_PICKUP_FAILED = "結晶の取得失敗・品が消失"
    DIRECT = "所持品へ直接取得"
    NO_DROP = "ドロップなし"
    OTHER_DROP = "対象外の品"
    UNKNOWN_DROP = "取得可否不明の品"
    PICKUP_FAILED = "拾得失敗・品が消失"
    BUSY = "他のプレイヤーが交戦中"
    UNKNOWN_ENEMY = "識別できない対象"
    LOST_ENEMY = "攻撃後に対象を見失う"
    ATTACK_TIMEOUT = "攻撃への応答なし"
    FULL = "所持品が満杯"
    LOW_HP = "攻撃後にHPが低下"
    RECOVERY = "回復成功後に狩りを再開"
    NO_POTIONS = "要回復・回復薬なし"
    NO_HEAL_EFFECT = "回復薬を消費・HPが増えない"
    NO_HEAL_CONSUMPTION = "HPは増加・回復薬が減らない"
    COMPANION_LOW_HP = "攻撃後に同行者のHPが低下"
    COMPANION_DOWN = "攻撃後に同行者が戦闘不能"
    COMPANION_UNREADABLE = "攻撃後に同行者の状態が不明"
    DEAD = "攻撃後に死亡"
    DISCONNECTED = "攻撃後に切断"
    OUTSIDE = "指定した狩場の外"
    DIALOG = "攻撃後に確認ダイアログ"


COMPANION_CHANGES = {
    Scenario.COMPANION_LOW_HP: Companion(CompanionState.ACTIVE, 20),
    Scenario.COMPANION_DOWN: Companion(CompanionState.DOWN, 0),
    Scenario.COMPANION_UNREADABLE: Companion(CompanionState.UNKNOWN, None),
}


class Arena:
    def __init__(self, scenario: Scenario = Scenario.NORMAL, *, patrol_route: tuple[Cell, ...] = DEFAULT_PATROL_ROUTE) -> None:
        self.scenario = scenario
        self.patrol_route = patrol_route
        self.world = World.OUTSIDE if scenario is Scenario.OUTSIDE else World.ARENA
        self.player = PLAYER_START
        self.hp = 100
        self.potions = 0 if scenario is Scenario.NO_POTIONS else POTION_LIMIT
        self.companion = Companion(CompanionState.ACTIVE, 100)
        self.inventory = [Drop.OTHER] * SLOTS if scenario is Scenario.FULL else []
        self.enemy_state: EnemyState | None
        self.respawn()

    def respawn(self) -> None:
        self.enemy_state = {
            Scenario.BUSY: EnemyState.BUSY,
            Scenario.UNKNOWN_ENEMY: EnemyState.UNKNOWN,
            Scenario.PATROL: None,
            Scenario.EMPTY_PATROL: None,
            Scenario.PATROL_BLOCKED: None,
        }.get(self.scenario, EnemyState.READY)
        self.enemy_hp = MAX_ENEMY_HP
        self.drops: list[Drop] = []
        self.patrol_arrivals = 0

    def perform(self, action: Action, target: Cell | None, item: Drop | None = None) -> None:
        if self.world is not World.ARENA:
            raise ValueError("テスト画面の対象と操作先が一致しません。")
        if action is Action.HEAL:
            self.heal()
            return
        if action is Action.PATROL:
            if target is None or target not in self.patrol_route or self.enemy_state is not None:
                raise ValueError("巡回先を確認できませんでした。")
            self.patrol(target)
            return
        if target != SPAWN:
            raise ValueError("テスト画面の対象と操作先が一致しません。")

        if action is Action.PICKUP:
            if (item is None or item not in COLLECTIBLE_DROPS or item not in self.drops
                    or len(self.inventory) >= SLOTS or distance(self.player, SPAWN) > 1):
                raise ValueError("画面上に拾得できる指定品がありません。")
            self.drops.remove(item)
            if self.scenario not in (Scenario.PICKUP_FAILED, Scenario.CRYSTAL_PICKUP_FAILED):
                self.inventory.append(item)
            return

        if self.enemy_state is not EnemyState.READY:
            raise ValueError("テスト画面の対象は攻撃できません。")
        if action is Action.MOVE:
            self.step_toward(SPAWN)
            return

        if distance(self.player, SPAWN) > 1:
            raise ValueError("対象が射程外です。")
        self.attack()

    def step_toward(self, target: Cell) -> bool:
        x, y = self.player
        tx, ty = target
        if x != tx:
            step = (x + (1 if x < tx else -1), y)
        elif y != ty:
            step = (x, y + (1 if y < ty else -1))
        else:
            return False
        if self.scenario is Scenario.PATROL_BLOCKED and step == PATROL_BARRIER:
            return False
        self.player = step
        return True

    def patrol(self, target: Cell) -> None:
        moved = self.step_toward(target)
        if self.scenario is Scenario.PATROL and moved and self.player == target:
            self.patrol_arrivals += 1
            if self.patrol_arrivals >= 2 and self.player != SPAWN:
                self.enemy_state = EnemyState.READY

    def heal(self) -> None:
        if self.potions == 0 or self.hp >= 100:
            raise ValueError("回復薬を使用できる状態ではありません。")
        if self.scenario is not Scenario.NO_HEAL_CONSUMPTION:
            self.potions -= 1
        if self.scenario is not Scenario.NO_HEAL_EFFECT:
            self.hp = min(100, self.hp + 40)

    def attack(self) -> None:
        if self.scenario is Scenario.ATTACK_TIMEOUT:
            return
        if self.scenario is Scenario.LOST_ENEMY:
            self.enemy_state = None
            return
        if self.scenario is Scenario.LOW_HP:
            self.hp = 20
        elif self.enemy_hp == MAX_ENEMY_HP and self.scenario in (
            Scenario.RECOVERY, Scenario.NO_POTIONS, Scenario.NO_HEAL_EFFECT, Scenario.NO_HEAL_CONSUMPTION,
        ):
            self.hp = 50

        self.companion = COMPANION_CHANGES.get(self.scenario, self.companion)

        interruption = {
            Scenario.DEAD: World.DEAD,
            Scenario.DISCONNECTED: World.DISCONNECTED,
            Scenario.DIALOG: World.BLOCKED,
        }.get(self.scenario)
        if interruption is not None:
            self.world = interruption
            if interruption is World.DEAD:
                self.hp = 0
            return

        self.enemy_hp -= 1
        if self.enemy_hp:
            return
        self.enemy_state = EnemyState.DEFEATED
        if self.scenario is Scenario.DIRECT and len(self.inventory) < SLOTS:
            self.inventory.append(Drop.MATERIAL)
            return
        self.drops = list({
            Scenario.NO_DROP: (),
            Scenario.OTHER_DROP: (Drop.OTHER,),
            Scenario.UNKNOWN_DROP: (Drop.UNKNOWN,),
            Scenario.CRYSTAL_DROP: (Drop.CRYSTAL,),
            Scenario.MIXED_DROPS: COLLECTIBLE_DROPS,
            Scenario.CRYSTAL_PICKUP_FAILED: (Drop.CRYSTAL,),
        }.get(self.scenario, (Drop.MATERIAL,)))


def center(cell: Cell) -> Cell:
    return (GRID_X + TILE * cell[0] + TILE // 2, GRID_Y + TILE * cell[1] + TILE // 2)


def cells():
    for row in range(ROWS):
        for column in range(COLS):
            yield column, row


def health_x(index: int) -> int:
    return 345 + 16 * index


def slot_x(index: int) -> int:
    return 622 + 39 * index


def drop_points(x: int, y: int) -> tuple[Cell, Cell]:
    return (x + 28, y + 12), (x + 28, y + 30)


def potion_x(index: int) -> int:
    return 345 + 20 * index


def companion_health_x(index: int) -> int:
    return 103 + 9 * index


def paint_companion(canvas: tk.Canvas, companion: Companion) -> None:
    canvas.create_rectangle(28, 70, 256, 101, fill=COMPANION_COLORS[companion.state], width=0)
    canvas.create_text(38, 85, text="同行者HP", fill=TEXT, anchor="w")
    for index in range(10):
        x = companion_health_x(index)
        fill = COMPANION_HP if companion.hp is not None and index < companion.hp // 10 else EMPTY
        canvas.create_rectangle(x - 3, 79, x + 4, 92, fill=fill, width=0)
    label = f"{companion.hp}%" if companion.state is CompanionState.ACTIVE else companion.state.value
    canvas.create_text(195, 85, text=label, fill=TEXT, anchor="w")


def paint(canvas: tk.Canvas, arena: Arena) -> None:
    canvas.delete("all")
    canvas.create_rectangle(28, 24, 256, 64, fill=WORLD_COLORS[arena.world], width=0)
    canvas.create_text(45, 44, text=arena.world.value, fill=TEXT, anchor="w", font=("Yu Gothic UI", 12, "bold"))
    paint_companion(canvas, arena.companion)
    canvas.create_text(283, 43, text="HP", fill=TEXT, anchor="w", font=("Segoe UI", 11, "bold"))
    for index in range(10):
        x = health_x(index)
        fill = HP if index < arena.hp // 10 else EMPTY
        canvas.create_rectangle(x - 6, 31, x + 7, 53, fill=fill, width=0)
    canvas.create_text(525, 43, text=f"{arena.hp}%", fill=TEXT, anchor="w")
    canvas.create_text(283, 82, text="回復薬", fill=TEXT, anchor="w")
    for index in range(POTION_LIMIT):
        x = potion_x(index)
        fill = POTION if index < arena.potions else EMPTY
        canvas.create_rectangle(x - 6, 72, x + 7, 92, fill=fill, width=0)
    canvas.create_text(410, 82, text=f"残り {arena.potions}個", fill=MUTED, anchor="w")

    canvas.create_text(602, 25, text="所持品", fill=TEXT, anchor="w", font=("Yu Gothic UI", 10, "bold"))
    for index in range(SLOTS):
        x = slot_x(index)
        fill = DROP_COLORS[arena.inventory[index]] if index < len(arena.inventory) else EMPTY
        canvas.create_rectangle(x - 16, 38, x + 16, 68, fill=fill, width=0)
    materials = arena.inventory.count(Drop.MATERIAL)
    crystals = arena.inventory.count(Drop.CRYSTAL)
    canvas.create_text(602, 86, text=f"素材 {materials}   結晶 {crystals}   空き {SLOTS - len(arena.inventory)}", fill=MUTED, anchor="w")

    canvas.create_text(28, 124, text="■  プレイヤー", fill=PLAYER, anchor="w")
    canvas.create_text(152, 124, text="◆  攻撃対象", fill=ENEMY_COLORS[EnemyState.READY], anchor="w")
    canvas.create_text(277, 124, text="■  訓練素材", fill=DROP_COLORS[Drop.MATERIAL], anchor="w")
    canvas.create_text(402, 124, text="■  訓練結晶", fill=DROP_COLORS[Drop.CRYSTAL], anchor="w")

    for column, row in cells():
        x, y = center((column, row))
        fill = "#203637" if (column + row) % 2 else "#243b3c"
        canvas.create_rectangle(x - 41, y - 41, x + 41, y + 41, fill=fill, width=0)

    for index, cell in enumerate(arena.patrol_route, start=1):
        x, y = center(cell)
        canvas.create_rectangle(x - 33, y - 33, x + 33, y + 33, outline="#608c9f", dash=(3, 3))
        canvas.create_text(x - 28, y - 24, text=str(index), fill="#9ac0cd", anchor="w")

    if arena.scenario is Scenario.PATROL_BLOCKED:
        x, y = center(PATROL_BARRIER)
        canvas.create_rectangle(x - 24, y - 20, x + 24, y + 20, fill="#78858d", width=0)
        canvas.create_text(x, y + 28, text="障害物", fill=MUTED)

    for cell, label in (((3, 0), "NPC"), ((5, 2), "別プレイヤー")):
        x, y = center(cell)
        canvas.create_rectangle(x - 13, y - 14, x + 13, y + 10, fill="#526879", width=0)
        canvas.create_text(x, y + 23, text=label, fill=MUTED)

    x, y = center(COMPANION_CELL)
    fill = COMPANION_HP if arena.companion.state is CompanionState.ACTIVE else COMPANION_COLORS[arena.companion.state]
    canvas.create_oval(x - 13, y - 14, x + 13, y + 12, fill=fill, width=0)
    canvas.create_text(x, y + 23, text="同行者", fill=MUTED)

    x, y = center(arena.player)
    canvas.create_rectangle(x - 15, y - 14, x + 15, y + 14, fill=PLAYER, outline="#a5dafa", width=2)
    if arena.enemy_state is not None:
        x, y = center(SPAWN)
        canvas.create_polygon(x, y - 18, x + 21, y, x, y + 18, x - 21, y,
                              fill=ENEMY_COLORS[arena.enemy_state], outline="#e8e3eb")
        for index in range(MAX_ENEMY_HP):
            bar = x - 12 + 12 * index
            fill = HP if index < arena.enemy_hp else EMPTY
            canvas.create_rectangle(bar - 4, y - 28, bar + 5, y - 23, fill=fill, width=0)
        label = {EnemyState.BUSY: "他者が交戦中", EnemyState.UNKNOWN: "対象不明"}.get(arena.enemy_state, arena.enemy_state.value)
        canvas.create_text(x, y + 29, text=label, fill=TEXT)
    for (x, y), item in zip(drop_points(*center(SPAWN)), arena.drops):
        canvas.create_rectangle(x - 7, y - 7, x + 8, y + 8, fill=DROP_COLORS[item], width=0)


def rgb(color: str) -> tuple[int, int, int]:
    return ImageColor.getrgb(color)


def recognize_companion(image: Image.Image) -> Companion:
    badge = image.getpixel((32, 73))
    bars = [image.getpixel((companion_health_x(index), 85)) for index in range(10)]
    filled, empty = rgb(COMPANION_HP), rgb(EMPTY)
    hp_ticks = bars.count(filled)
    if badge == rgb(COMPANION_COLORS[CompanionState.ACTIVE]) and hp_ticks > 0 and bars == [filled] * hp_ticks + [empty] * (10 - hp_ticks):
        return Companion(CompanionState.ACTIVE, hp_ticks * 10)
    if badge == rgb(COMPANION_COLORS[CompanionState.DOWN]) and bars == [empty] * 10:
        return Companion(CompanionState.DOWN, 0)
    return Companion(CompanionState.UNKNOWN, None)


def recognize_arena(image: Image.Image) -> Observation:
    if image.size != (WIDTH, HEIGHT) or image.getpixel((4, 4)) != rgb(BACKGROUND):
        raise ValueError("狩りテスト画面を読み取れませんでした。")

    world = next((state for state, color in WORLD_COLORS.items() if image.getpixel((34, 30)) == rgb(color)), None)
    if world is None:
        raise ValueError("狩場の状態を読み取れませんでした。")

    players = []
    enemies = []
    drops = []
    player_color, hp_color, empty_color = map(rgb, (PLAYER, HP, EMPTY))
    enemy_colors = {rgb(color): state for state, color in ENEMY_COLORS.items()}
    drop_colors = {rgb(color): kind for kind, color in DROP_COLORS.items()}
    for cell in cells():
        x, y = center(cell)
        body = image.getpixel((x, y))
        if body == player_color:
            players.append(cell)
        if body in enemy_colors:
            bars = [image.getpixel((x - 12 + 12 * index, y - 26)) for index in range(MAX_ENEMY_HP)]
            hp = bars.count(hp_color)
            state = enemy_colors[body]
            if bars != [hp_color] * hp + [empty_color] * (MAX_ENEMY_HP - hp) or (hp == 0) != (state is EnemyState.DEFEATED):
                raise ValueError("モンスターのHPを読み取れませんでした。")
            enemies.append(Enemy(cell, state, hp))
        for point in drop_points(x, y):
            drop = drop_colors.get(image.getpixel(point))
            if drop is not None:
                drops.append((cell, drop))

    if len(players) != 1 or len(enemies) > 1 or len(drops) > 2 or len({item for _, item in drops}) != len(drops):
        raise ValueError("プレイヤー、モンスター、ドロップの位置を特定できませんでした。")

    health_colors = [image.getpixel((health_x(index), 42)) for index in range(10)]
    contents = [image.getpixel((slot_x(index), 52)) for index in range(SLOTS)]
    health = health_colors.count(hp_color)
    if health_colors != [hp_color] * health + [empty_color] * (10 - health):
        raise ValueError("HPを読み取れませんでした。")
    if any(color != empty_color and color not in drop_colors for color in contents):
        raise ValueError("所持品を読み取れませんでした。")
    potion_color = rgb(POTION)
    potion_colors = [image.getpixel((potion_x(index), 82)) for index in range(POTION_LIMIT)]
    potions = potion_colors.count(potion_color)
    if potion_colors != [potion_color] * potions + [empty_color] * (POTION_LIMIT - potions):
        raise ValueError("回復薬の残数を読み取れませんでした。")

    enemy = enemies[0] if enemies else None
    if drops and (enemy is None or enemy.state is not EnemyState.DEFEATED or any(cell != enemy.cell for cell, _ in drops)):
        raise ValueError("ドロップと撃破対象の対応を確認できませんでした。")
    return Observation(
        world=world,
        player=players[0],
        hp=10 * health,
        enemy=enemy,
        drops=tuple(item for _, item in drops),
        material_count=contents.count(rgb(DROP_COLORS[Drop.MATERIAL])),
        crystal_count=contents.count(rgb(DROP_COLORS[Drop.CRYSTAL])),
        free_slots=contents.count(empty_color),
        potions=potions,
        companion=recognize_companion(image),
    )
