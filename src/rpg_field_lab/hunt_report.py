"""Summarize confirmed hunting results recorded in the local JSONL log."""

import argparse
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path

from .hunt import Drop
from .move_log import HUNT_LOG_PATH


JST = timezone(timedelta(hours=9), "JST")


@dataclass
class RunSummary:
    run_id: str
    scenario: str = ""
    started_at: datetime | None = None
    stopped_at: datetime | None = None
    stop_reason: str = ""
    kills: int = 0
    materials: int = 0
    crystals: int = 0
    heals: int = 0
    waypoints: int = 0

    @property
    def pickups(self) -> int:
        return self.materials + self.crystals

    @property
    def elapsed_seconds(self) -> float | None:
        if self.started_at is None or self.stopped_at is None or self.stopped_at < self.started_at:
            return None
        return (self.stopped_at - self.started_at).total_seconds()

    def add(self, event: dict, timestamp: datetime) -> None:
        if self.stopped_at is not None:
            return
        match event["event"]:
            case "start":
                if self.started_at is None:
                    self.started_at = timestamp
                    self.scenario = event.get("scenario", "") or ""
            case "stop":
                self.stopped_at = timestamp
                self.stop_reason = event.get("reason", "") or ""
            case "kill":
                self.kills += 1
            case "loot":
                if event["item"] == Drop.MATERIAL.value:
                    self.materials += event["quantity"]
                elif event["item"] == Drop.CRYSTAL.value:
                    self.crystals += event["quantity"]
            case "heal":
                self.heals += 1
            case "waypoint":
                self.waypoints += 1


def summarize(lines: Iterable[bytes | str]) -> tuple[list[RunSummary], int]:
    runs: dict[str, RunSummary] = {}
    invalid_lines = 0
    for line in lines:
        if not line.strip():
            continue
        try:
            entry = json.loads(line)
            if not isinstance(entry, dict) or not all(
                isinstance(entry.get(key), str) and entry[key].strip() for key in ("run_id", "event", "timestamp")
            ):
                raise ValueError("Missing run ID, event or timestamp")
            value = entry["timestamp"]
            timestamp = datetime.fromisoformat(value[:-1] + "+00:00" if value.endswith("Z") else value)
            if timestamp.tzinfo is None:
                raise ValueError("Expected a timestamp with time zone")
            if entry["event"] == "loot" and (
                not isinstance(entry.get("item"), str)
                or type(entry.get("quantity")) is not int
                or entry["quantity"] < 1
            ):
                raise ValueError("Invalid loot record")
            if entry["event"] in ("start", "stop"):
                text_key = "scenario" if entry["event"] == "start" else "reason"
                if text_key in entry and not isinstance(entry[text_key], str):
                    raise ValueError("Invalid start or stop record")
        except (ValueError, RecursionError):
            invalid_lines += 1
            continue

        run_id = entry["run_id"]
        if run_id not in runs:
            runs[run_id] = RunSummary(run_id)
        runs[run_id].add(entry, timestamp)
    return list(runs.values()), invalid_lines


def stop_category(reason: str) -> str:
    if reason.startswith("巡回地点 ") and "へ進めませんでした" in reason:
        return "巡回中の移動の詰まり"
    if reason.startswith("同行者のHPが停止下限に達しました"):
        return "同行者のHP下限"
    return reason or "理由の記録なし"


def format_rate(seconds: float | None, kills: int, pickups: int) -> str:
    if seconds is None or seconds <= 0:
        return "1分あたり —"
    return f"1分あたり 討伐 {kills * 60 / seconds:.2f}  取得 {pickups * 60 / seconds:.2f}"


def format_report(runs: list[RunSummary], invalid_lines: int) -> str:
    lines = ["狩りの実行結果"]
    if not runs:
        lines.append("集計できる実行はありません。")

    for run in runs:
        state = "終了" if run.stopped_at is not None else "途中"
        start = run.started_at.astimezone(JST).strftime("%Y-%m-%d %H:%M:%S JST") if run.started_at else "開始時刻の記録なし"
        elapsed = run.elapsed_seconds
        duration = f"{elapsed:.1f}秒" if elapsed is not None else "—"
        description = f"  {run.scenario}" if run.scenario else ""
        note = (run.stop_reason or "理由の記録なし") if state == "終了" else "終了記録なし"
        lines.extend((
            "",
            f"[{state}] {run.run_id}  {start}{description}",
            f"  所要時間 {duration}  討伐 {run.kills}  素材 {run.materials}  結晶 {run.crystals}  回復 {run.heals}  巡回地点への到着 {run.waypoints}",
            f"  {format_rate(elapsed, run.kills, run.pickups)}",
            f"  {note}",
        ))

    finished = [run for run in runs if run.stopped_at is not None]
    if runs:
        lines.extend(("", f"全体  {len(runs)}件（終了 {len(finished)}件・途中 {len(runs) - len(finished)}件）"))
    if finished:
        timed = [(run, seconds) for run in finished if (seconds := run.elapsed_seconds) is not None and seconds > 0]
        lines.append(f"  終了分の合計  討伐 {sum(run.kills for run in finished)}  "
                     f"素材 {sum(run.materials for run in finished)}  結晶 {sum(run.crystals for run in finished)}")
        rate = format_rate(sum(seconds for _, seconds in timed), sum(run.kills for run, _ in timed),
                           sum(run.pickups for run, _ in timed))
        lines.append(f"  {rate}（所要時間を計算できる終了分 {len(timed)}件）")
        lines.append("  停止理由")
        reasons = Counter(stop_category(run.stop_reason) for run in finished)
        for reason, count in sorted(reasons.items(), key=lambda entry: (-entry[1], entry[0])):
            lines.append(f"    {count}件  {reason}")

    if invalid_lines:
        lines.extend(("", f"読み取れない行を {invalid_lines}件除外しました。"))
    return "\n".join(lines)


def main() -> None:
    parser = argparse.ArgumentParser(description="狩りの実行ログから結果を集計します。")
    parser.add_argument("--log", type=Path, default=HUNT_LOG_PATH, help="読み込むJSONLファイル")
    parser.add_argument("--run-id", help="指定した実行IDのみ表示")
    args = parser.parse_args()

    try:
        with args.log.open("rb") as stream:
            runs, invalid_lines = summarize(stream)
    except FileNotFoundError:
        parser.exit(1, f"狩りのログが見つかりません。{args.log}\n")
    except OSError as error:
        parser.exit(1, f"狩りのログを読み込めませんでした。{error}\n")

    if args.run_id is not None:
        runs = [run for run in runs if run.run_id == args.run_id]
        if not runs:
            parser.exit(1, f"実行ID {args.run_id} の記録が見つかりません。\n")
    print(format_report(runs, invalid_lines))


if __name__ == "__main__":
    main()
