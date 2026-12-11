#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""循环播放的彩色像素舞者。

运行：
    python3 dancer.py
    python3 dancer.py --terminal

这是一个只依赖 Python 标准库 tkinter 的小型像素动画。画面先在 128x80
的逻辑网格上绘制，再放大到窗口，因此人物由密集的像素方块组成，而不是
由几根线条勾勒出来。系统没有 tkinter 时会自动改用 ANSI 彩色终端模式。
窗口模式按空格暂停/继续、按 Esc 退出；终端模式按 Ctrl-C 退出。
"""

from __future__ import annotations

import argparse
import math
import sys
import time
from dataclasses import dataclass
from typing import Iterable, Sequence

try:
    import tkinter as tk
except (ImportError, ModuleNotFoundError) as error:
    # Homebrew 的部分 Python 版本可能没有编译 _tkinter；这种情况下
    # 使用下方的 ANSI 终端渲染器，不影响像素绘制逻辑。
    if getattr(error, "name", None) not in {"tkinter", "_tkinter"}:
        raise
    tk = None  # type: ignore[assignment]


GRID_WIDTH = 128
GRID_HEIGHT = 80
PIXEL_SIZE = 8
DEFAULT_FPS = 12


COLORS = {
    "night": "#0b0820",
    "night_2": "#151039",
    "night_3": "#211653",
    "violet": "#49308b",
    "pink": "#e85aa8",
    "cyan": "#57e5e6",
    "cyan_dark": "#187caa",
    "gold": "#ffd66b",
    "white": "#fff1e6",
    "outline": "#070817",
    "hair_dark": "#29183d",
    "hair": "#6b2e63",
    "hair_light": "#cf5d86",
    "skin_shadow": "#c96c75",
    "skin": "#f1ad98",
    "skin_light": "#ffd5b8",
    "dress_dark": "#542166",
    "dress": "#a835a2",
    "dress_light": "#ef62b2",
    "boots": "#302357",
    "boots_light": "#7253bd",
}


@dataclass(frozen=True)
class Pose:
    """一帧舞姿的关键点；身体细节由这些点之间的厚像素笔触填充。"""

    left_elbow: tuple[int, int]
    left_hand: tuple[int, int]
    right_elbow: tuple[int, int]
    right_hand: tuple[int, int]
    left_knee: tuple[int, int]
    left_foot: tuple[int, int]
    right_knee: tuple[int, int]
    right_foot: tuple[int, int]


POSES: tuple[Pose, ...] = (
    Pose((46, 40), (37, 30), (82, 40), (92, 27), (56, 64), (47, 74), (73, 63), (80, 74)),
    Pose((44, 31), (36, 20), (83, 38), (94, 42), (56, 64), (49, 75), (73, 62), (79, 74)),
    Pose((46, 39), (39, 49), (82, 30), (87, 18), (57, 62), (51, 73), (75, 64), (87, 69)),
    Pose((47, 32), (42, 20), (81, 34), (87, 48), (55, 62), (45, 70), (73, 65), (78, 76)),
    Pose((45, 38), (34, 42), (83, 39), (95, 29), (57, 64), (49, 75), (74, 62), (83, 72)),
    Pose((46, 31), (39, 18), (82, 33), (91, 23), (55, 63), (47, 75), (74, 62), (84, 70)),
    Pose((45, 40), (36, 51), (83, 31), (92, 43), (56, 63), (47, 72), (73, 64), (79, 76)),
    Pose((46, 32), (35, 27), (82, 39), (91, 51), (57, 64), (51, 75), (74, 63), (84, 71)),
)


class PixelArt:
    """在低分辨率网格上填充图形，每个逻辑像素最后都会变成一个方块。"""

    def __init__(self, width: int, height: int, background: str) -> None:
        self.width = width
        self.height = height
        self.background = background
        self.pixels: list[list[str]] = []
        self.clear()

    def clear(self) -> None:
        self.pixels = [
            [self.background for _ in range(self.width)] for _ in range(self.height)
        ]

    def set_pixel(self, x: int, y: int, color: str) -> None:
        if 0 <= x < self.width and 0 <= y < self.height:
            self.pixels[y][x] = color

    def rect(self, x0: int, y0: int, x1: int, y1: int, color: str) -> None:
        for y in range(max(0, y0), min(self.height, y1 + 1)):
            for x in range(max(0, x0), min(self.width, x1 + 1)):
                self.pixels[y][x] = color

    def ellipse(self, x0: int, y0: int, x1: int, y1: int, color: str) -> None:
        """以整数椭圆填充像素，避免出现抗锯齿线条。"""
        rx = max((x1 - x0) / 2, 0.5)
        ry = max((y1 - y0) / 2, 0.5)
        cx = (x0 + x1) / 2
        cy = (y0 + y1) / 2
        for y in range(max(0, y0), min(self.height, y1 + 1)):
            for x in range(max(0, x0), min(self.width, x1 + 1)):
                if ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2 <= 1.0:
                    self.pixels[y][x] = color

    def polygon(self, points: Sequence[tuple[int, int]], color: str) -> None:
        """扫描线填充多边形，使裙摆和身体保持像素块质感。"""
        if len(points) < 3:
            return
        min_y = max(0, min(y for _, y in points))
        max_y = min(self.height - 1, max(y for _, y in points))
        for y in range(min_y, max_y + 1):
            intersections: list[float] = []
            for (x1, y1), (x2, y2) in zip(points, (*points[1:], points[0])):
                if y1 == y2:
                    continue
                if min(y1, y2) <= y < max(y1, y2):
                    intersections.append(x1 + (y - y1) * (x2 - x1) / (y2 - y1))
            intersections.sort()
            for start, end in zip(intersections[::2], intersections[1::2]):
                for x in range(max(0, math.ceil(start)), min(self.width, math.floor(end) + 1)):
                    self.pixels[y][x] = color

    def thick_line(
        self,
        start: tuple[int, int],
        end: tuple[int, int],
        width: int,
        color: str,
    ) -> None:
        """用连续的像素圆填充粗线，适合手臂、腿和飘动的头发。"""
        x0, y0 = start
        x1, y1 = end
        steps = max(abs(x1 - x0), abs(y1 - y0), 1) * 2
        radius = max(1, width // 2)
        for index in range(steps + 1):
            ratio = index / steps
            x = round(x0 + (x1 - x0) * ratio)
            y = round(y0 + (y1 - y0) * ratio)
            self.ellipse(x - radius, y - radius, x + radius, y + radius, color)

    def rows(self) -> Iterable[str]:
        return ("{" + " ".join(row) + "}" for row in self.pixels)


def draw_background(art: PixelArt, tick: int) -> None:
    """绘制低噪声舞台背景，让人物轮廓在终端中保持清楚。"""
    for y in range(GRID_HEIGHT):
        if y < 22:
            color = COLORS["night"]
        elif y < 51:
            color = COLORS["night_2"]
        else:
            color = COLORS["night_3"]
        art.rect(0, y, GRID_WIDTH - 1, y, color)

    # 人物背后的单个聚光灯，避免过多色块把人物淹没。
    art.ellipse(28, 4, 100, 70, "#251957")
    art.ellipse(39, 9, 89, 66, "#302267")

    # 流动的背景粒子和十字星。
    for index in range(18):
        x = (index * 37 + tick * (1 + index % 3)) % GRID_WIDTH
        y = (index * 17 + tick // 2 + index * index) % 28
        color = COLORS["cyan"] if index % 4 == 0 else COLORS["pink"]
        art.set_pixel(x, y, color)
        if index % 4 == 0:
            art.set_pixel(x - 1, y, color)
            art.set_pixel(x + 1, y, color)
            art.set_pixel(x, y - 1, color)
            art.set_pixel(x, y + 1, color)

    # 地面线和两侧跳动的均衡器，把舞台中央留给人物。
    art.rect(0, 71, GRID_WIDTH - 1, 72, COLORS["violet"])
    art.rect(0, 73, GRID_WIDTH - 1, 73, COLORS["cyan_dark"])
    for column in range(8):
        height = 2 + ((column * 7 + tick * (column % 3 + 1)) % 9)
        x = 4 + column * 5
        art.rect(x, 70 - height, x + 2, 70, COLORS["pink"] if column % 2 else COLORS["cyan"])
        art.rect(x + 1, 70 - height, x + 1, 70, COLORS["white"])
        right_x = 121 - column * 5
        art.rect(right_x, 70 - height, right_x + 2, 70, COLORS["cyan"] if column % 2 else COLORS["pink"])
        art.rect(right_x + 1, 70 - height, right_x + 1, 70, COLORS["white"])


def draw_limb(
    art: PixelArt,
    start: tuple[int, int],
    elbow: tuple[int, int],
    end: tuple[int, int],
    skin: bool = True,
) -> None:
    if skin:
        outline = COLORS["outline"]
        base = COLORS["skin"]
        light = COLORS["skin_light"]
        shadow = COLORS["skin_shadow"]
    else:
        outline = COLORS["outline"]
        base = COLORS["boots"]
        light = COLORS["boots_light"]
        shadow = COLORS["dress_dark"]

    art.thick_line(start, elbow, 11, outline)
    art.thick_line(elbow, end, 11, outline)
    art.thick_line(start, elbow, 8, base)
    art.thick_line(elbow, end, 8, base)
    art.thick_line((start[0] - 1, start[1] - 1), (elbow[0] - 1, elbow[1] - 1), 2, light)
    art.thick_line((elbow[0] - 1, elbow[1] - 1), (end[0] - 1, end[1] - 1), 2, light)
    art.ellipse(elbow[0] - 4, elbow[1] - 4, elbow[0] + 4, elbow[1] + 4, shadow)
    art.ellipse(elbow[0] - 2, elbow[1] - 3, elbow[0] + 1, elbow[1] - 1, light)


def draw_hair(art: PixelArt, head_x: int, head_y: int, tick: int) -> None:
    sway = round(math.sin(tick * 0.55) * 2)
    # 先画深色外轮廓，再叠加多层发束与高光像素。
    art.ellipse(head_x - 11, head_y - 11, head_x + 11, head_y + 14, COLORS["outline"])
    art.ellipse(head_x - 9, head_y - 10, head_x + 10, head_y + 13, COLORS["hair_dark"])
    art.ellipse(head_x - 8, head_y - 9, head_x + 8, head_y + 10, COLORS["hair"])
    art.thick_line((head_x - 8, head_y - 4), (head_x - 12 + sway, head_y + 18), 6, COLORS["hair"])
    art.thick_line((head_x + 7, head_y - 3), (head_x + 13 + sway, head_y + 17), 6, COLORS["hair"])
    art.thick_line((head_x - 5, head_y - 8), (head_x + 4, head_y - 10), 3, COLORS["hair_light"])
    art.thick_line((head_x - 8, head_y - 3), (head_x - 5, head_y + 5), 2, COLORS["hair_light"])
    art.rect(head_x + 7 + sway, head_y + 5, head_x + 9 + sway, head_y + 10, COLORS["hair_light"])


def draw_dancer(art: PixelArt, pose: Pose, tick: int) -> None:
    bob = round(math.sin(tick * 0.8))
    head_x, head_y = 64, 15 + bob
    shoulder_l = (53, 29 + bob)
    shoulder_r = (75, 29 + bob)
    hip_l = (58, 47 + bob)
    hip_r = (70, 47 + bob)

    # 先放置影子和飘带，再用人物的深色轮廓压住背景。
    art.ellipse(42, 73, 86, 77, "#090817")
    art.ellipse(51, 71, 77, 74, "#62449d")
    sway = round(math.sin(tick * 0.55) * 4)
    art.thick_line((70, 33 + bob), (92 + sway, 27), 3, COLORS["cyan_dark"])
    art.thick_line((70, 35 + bob), (94 + sway, 39), 2, COLORS["pink"])
    art.thick_line((57, 37 + bob), (35 - sway, 42), 2, COLORS["gold"])

    # 四肢采用更宽的轮廓和肤色填充，舞姿只改变关键点。
    draw_limb(art, shoulder_l, pose.left_elbow, pose.left_hand)
    draw_limb(art, shoulder_r, pose.right_elbow, pose.right_hand)
    draw_limb(art, hip_l, pose.left_knee, pose.left_foot, skin=False)
    draw_limb(art, hip_r, pose.right_knee, pose.right_foot, skin=False)

    # 长发后轮廓先画，脸部会在上面重新盖出清晰的脸型。
    draw_hair(art, head_x, head_y, tick)

    # 裙身：肩窄、腰收、裙摆宽，先画深色整块轮廓。
    art.polygon([(53, 28 + bob), (75, 28 + bob), (72, 48 + bob), (82, 62 + bob), (46, 62 + bob), (56, 48 + bob)], COLORS["outline"])
    art.polygon([(55, 30 + bob), (73, 30 + bob), (70, 47 + bob), (78, 59 + bob), (50, 59 + bob), (58, 47 + bob)], COLORS["dress_dark"])
    art.polygon([(58, 32 + bob), (70, 32 + bob), (68, 47 + bob), (74, 56 + bob), (54, 56 + bob), (60, 47 + bob)], COLORS["dress"])
    art.polygon([(65, 33 + bob), (70, 34 + bob), (68, 47 + bob), (74, 56 + bob), (69, 55 + bob), (64, 46 + bob)], COLORS["dress_light"])
    art.rect(48, 59 + bob, 80, 63 + bob, COLORS["outline"])
    art.rect(50, 58 + bob, 78, 61 + bob, COLORS["dress_light"])
    art.rect(54, 58 + bob, 75, 59 + bob, COLORS["pink"])
    for x, y in ((53, 54), (58, 51), (64, 55), (70, 52), (75, 57), (57, 59), (69, 60)):
        art.rect(x, y + bob, x + 1, y + 1 + bob, COLORS["gold"])

    # 上衣和腰带把四肢连接成一个完整躯干。
    art.polygon([(54, 28 + bob), (64, 25 + bob), (74, 28 + bob), (71, 45 + bob), (57, 45 + bob)], COLORS["outline"])
    art.polygon([(57, 29 + bob), (64, 27 + bob), (71, 29 + bob), (69, 43 + bob), (59, 43 + bob)], COLORS["dress"])
    art.rect(57, 41 + bob, 71, 46 + bob, COLORS["dress_dark"])
    art.rect(59, 42 + bob, 69, 43 + bob, COLORS["cyan"])
    art.rect(62, 29 + bob, 64, 37 + bob, COLORS["dress_light"])
    art.rect(63, 30 + bob, 64, 36 + bob, COLORS["white"])

    # 脖子、脸和五官：头发后画、脸前画，避免脸被头发覆盖。
    art.rect(60, 22 + bob, 68, 30 + bob, COLORS["outline"])
    art.rect(62, 22 + bob, 66, 30 + bob, COLORS["skin"])
    art.rect(62, 23 + bob, 63, 29 + bob, COLORS["skin_light"])
    art.ellipse(head_x - 8, head_y - 6, head_x + 8, head_y + 8, COLORS["outline"])
    art.ellipse(head_x - 7, head_y - 5, head_x + 7, head_y + 7, COLORS["skin"])
    art.rect(head_x - 5, head_y - 3, head_x - 2, head_y + 1, COLORS["skin_light"])
    art.rect(head_x + 4, head_y + 1, head_x + 6, head_y + 3, COLORS["skin_shadow"])
    art.rect(head_x - 4, head_y - 1, head_x - 2, head_y, COLORS["outline"])
    art.rect(head_x + 2, head_y - 1, head_x + 4, head_y, COLORS["outline"])
    art.set_pixel(head_x - 3, head_y - 1, COLORS["cyan"])
    art.set_pixel(head_x + 3, head_y - 1, COLORS["cyan"])
    art.rect(head_x - 2, head_y + 4, head_x + 2, head_y + 4, COLORS["pink"])

    # 前帘、发夹和手掌高光，强调“美女”而不是抽象色块。
    art.polygon([(head_x - 8, head_y - 6), (head_x + 8, head_y - 7), (head_x + 5, head_y - 1), (head_x + 1, head_y + 1), (head_x - 2, head_y - 2), (head_x - 6, head_y + 1)], COLORS["hair"])
    art.rect(head_x - 5, head_y - 6, head_x + 3, head_y - 5, COLORS["hair_light"])
    for hand_x, hand_y in (pose.left_hand, pose.right_hand):
        art.ellipse(hand_x - 4, hand_y - 4, hand_x + 4, hand_y + 4, COLORS["outline"])
        art.ellipse(hand_x - 3, hand_y - 3, hand_x + 3, hand_y + 3, COLORS["skin"])
        art.rect(hand_x - 2, hand_y - 3, hand_x, hand_y - 1, COLORS["skin_light"])
        art.rect(hand_x - 4, hand_y - 1, hand_x - 3, hand_y + 1, COLORS["cyan"])

    # 鞋底最后画出完整落脚点。
    for foot_x, foot_y in (pose.left_foot, pose.right_foot):
        art.rect(foot_x - 5, foot_y - 2, foot_x + 4, foot_y + 2, COLORS["outline"])
        art.rect(foot_x - 4, foot_y - 1, foot_x + 3, foot_y + 1, COLORS["boots_light"])
        art.rect(foot_x - 1, foot_y - 1, foot_x + 2, foot_y, COLORS["cyan"])


class PixelDancer:
    def __init__(self, fps: int) -> None:
        self.fps = max(4, min(fps, 30))
        self.root = tk.Tk()
        self.root.title("Pixel Dancer · 循环像素舞蹈")
        self.root.configure(bg=COLORS["night"])
        self.root.resizable(False, False)
        self.root.bind("<Escape>", lambda _event: self.root.destroy())
        self.root.bind("<space>", self.toggle_pause)

        self.image = tk.PhotoImage(width=GRID_WIDTH, height=GRID_HEIGHT)
        self.display_image = self.image.zoom(PIXEL_SIZE, PIXEL_SIZE)
        self.canvas = tk.Canvas(
            self.root,
            width=GRID_WIDTH * PIXEL_SIZE,
            height=GRID_HEIGHT * PIXEL_SIZE,
            bg=COLORS["night"],
            highlightthickness=0,
        )
        self.canvas.pack(padx=12, pady=(12, 4))
        self.image_item = self.canvas.create_image(0, 0, image=self.display_image, anchor="nw")
        self.caption = tk.Label(
            self.root,
            text="SPACE  暂停 / 继续     ESC  退出     ·     彩色像素舞者循环播放",
            fg=COLORS["skin_light"],
            bg=COLORS["night"],
            font=("Menlo", 11),
        )
        self.caption.pack(pady=(0, 11))
        self.art = PixelArt(GRID_WIDTH, GRID_HEIGHT, COLORS["night"])
        self.tick = 0
        self.paused = False

    def toggle_pause(self, _event: tk.Event[tk.Misc] | None = None) -> None:
        self.paused = not self.paused
        self.caption.configure(text=("已暂停 · SPACE 继续     ESC 退出" if self.paused else "SPACE  暂停 / 继续     ESC  退出     ·     彩色像素舞者循环播放"))

    def render(self) -> None:
        self.art.clear()
        draw_background(self.art, self.tick)
        draw_dancer(self.art, POSES[(self.tick // 2) % len(POSES)], self.tick)
        self.image.put(tuple(self.art.rows()))
        self.display_image = self.image.zoom(PIXEL_SIZE, PIXEL_SIZE)
        self.canvas.itemconfigure(self.image_item, image=self.display_image)

    def animate(self) -> None:
        if not self.paused:
            self.render()
            self.tick += 1
        self.root.after(round(1000 / self.fps), self.animate)

    def run(self) -> None:
        self.render()
        self.root.after(0, self.animate)
        self.root.mainloop()


def _rgb(color: str) -> tuple[int, int, int]:
    """将 #RRGGBB 颜色转换为终端真彩色需要的 RGB 三元组。"""
    return int(color[1:3], 16), int(color[3:5], 16), int(color[5:7], 16)


def terminal_frame(art: PixelArt) -> str:
    """用 ANSI 半方块字符显示像素画，每个字符承载上下两个像素。"""
    rows: list[str] = []
    for y in range(0, art.height, 2):
        cells: list[str] = []
        for x in range(art.width):
            top = _rgb(art.pixels[y][x])
            bottom = _rgb(art.pixels[min(y + 1, art.height - 1)][x])
            if top == bottom:
                cells.append(f"\033[48;2;{top[0]};{top[1]};{top[2]}m ")
            else:
                cells.append(
                    f"\033[38;2;{top[0]};{top[1]};{top[2]}m"
                    f"\033[48;2;{bottom[0]};{bottom[1]};{bottom[2]}m▀"
                )
        rows.append("".join(cells) + "\033[0m")
    return "\033[H" + "\n".join(rows)


class TerminalDancer:
    """没有 tkinter 时使用的纯终端循环播放器，退出键为 Ctrl-C。"""

    def __init__(self, fps: int) -> None:
        self.fps = max(4, min(fps, 30))
        self.art = PixelArt(GRID_WIDTH, GRID_HEIGHT, COLORS["night"])
        self.tick = 0

    def render(self) -> None:
        self.art.clear()
        draw_background(self.art, self.tick)
        draw_dancer(self.art, POSES[(self.tick // 2) % len(POSES)], self.tick)
        sys.stdout.write(terminal_frame(self.art))
        sys.stdout.flush()

    def run(self) -> None:
        sys.stdout.write("\033[2J\033[?25l")
        try:
            while True:
                self.render()
                self.tick += 1
                time.sleep(1 / self.fps)
        except KeyboardInterrupt:
            pass
        finally:
            sys.stdout.write("\033[0m\033[?25h\n")
            sys.stdout.flush()


def main() -> None:
    parser = argparse.ArgumentParser(description="循环播放彩色像素舞者")
    parser.add_argument("--fps", type=int, default=DEFAULT_FPS, help="动画帧率，范围 4-30，默认 12")
    parser.add_argument("--terminal", action="store_true", help="强制使用终端像素模式")
    args = parser.parse_args()
    if args.terminal or tk is None:
        if tk is None and not args.terminal:
            print("未检测到 tkinter，已自动切换为终端像素模式；按 Ctrl-C 退出。")
        TerminalDancer(args.fps).run()
    else:
        PixelDancer(args.fps).run()


if __name__ == "__main__":
    main()
