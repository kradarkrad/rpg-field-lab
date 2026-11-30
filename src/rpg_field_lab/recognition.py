"""Recognize the marker and arrival indicator from a local fixture image."""

import argparse
from dataclasses import asdict, dataclass
import json
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageColor

from .capture import capture_test_window
from .fixture_layout import (
    FIELD_COLOR,
    FIELD_HEIGHT,
    FIELD_WIDTH,
    MARKER_COLOR,
    MARKER_RADIUS,
    STATUS_BACKGROUNDS,
)


@dataclass(frozen=True)
class Observation:
    """Marker coordinates are relative to the top left of the image."""

    marker: tuple[int, int] | None
    arrived: bool


def color_mask(rgb: np.ndarray, color: str) -> np.ndarray:
    value = ImageColor.getrgb(color)
    return cv2.inRange(rgb, value, value)


def find_marker(field: np.ndarray) -> tuple[int, int] | None:
    mask = color_mask(field, MARKER_COLOR)
    _, _, components, centroids = cv2.connectedComponentsWithStats(mask, connectivity=8)
    # Allow a few additional pixels for the outline around the diamond.
    diameter = 2 * MARKER_RADIUS
    centers = [
        (round(cx), round(cy))
        for (_, _, width, height, area), (cx, cy) in zip(components[1:], centroids[1:])
        if diameter - 2 <= width <= diameter + 4
        and diameter - 2 <= height <= diameter + 4
        and area >= diameter * 2
    ]
    if len(centers) == 1:
        return centers[0]
    return None


def recognize(image: Image.Image) -> Observation:
    rgb = np.asarray(image.convert("RGB"))
    field_mask = color_mask(rgb, FIELD_COLOR)
    x, y, width, height = cv2.boundingRect(field_mask)
    if (width, height) != (FIELD_WIDTH, FIELD_HEIGHT) or cv2.countNonZero(field_mask) < width * height // 2:
        raise ValueError("画像に1024 × 768のテスト用フィールドが見つかりません。")

    footer = rgb[y + height:, x:x + width // 2]
    if not footer.size:
        raise ValueError("画像にフィールド下の状態表示がありません。")
    statuses = [
        status for status, background in STATUS_BACKGROUNDS.items()
        if cv2.countNonZero(color_mask(footer, background)) >= 100
    ]
    if len(statuses) != 1:
        raise ValueError("画像からフィールド下の状態表示を読み取れません。")

    marker = find_marker(rgb[y:y + height, x:x + width])
    if marker is not None:
        marker = (x + marker[0], y + marker[1])
    return Observation(marker=marker, arrived=statuses[0] == "到着")


def main() -> None:
    parser = argparse.ArgumentParser(description="ローカルテスト画面の目印と到着表示を認識します。")
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--live", action="store_true", help="起動中のローカルテスト画面を取得します。")
    source.add_argument("--image", type=Path, help="保存画像を読み込みます。")
    parser.add_argument("--save-png", type=Path, help="ライブ取得した画像をPNGで保存します。")
    args = parser.parse_args()
    if args.save_png and not args.live:
        parser.error("--save-png には --live が必要です。")

    try:
        if args.live:
            image = capture_test_window()
            if args.save_png:
                image.save(args.save_png, format="PNG")
            result = recognize(image)
        else:
            with Image.open(args.image) as image:
                result = recognize(image)
    except (OSError, RuntimeError, ValueError) as error:
        parser.exit(1, f"画面認識に失敗しました。{error}\n")

    print(json.dumps(asdict(result)))


if __name__ == "__main__":
    main()
