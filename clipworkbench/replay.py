"""Export an offline overhead MP4 from the events and movement in a TF2 Demo."""

import argparse
import bisect
import math
import os
import re
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from .library import PROJECT
from .playback import tf2_dirs
from .replay_map import read_bsp_map
from .weapons import lookup_weapon

WIDTH, HEIGHT, FPS = 1280, 720, 30
MAP = (29, 103, 892, 636)
SIDEBAR = (911, 103, 1251, 636)
BACKGROUND, PANEL, RULE = "#11181b", "#182124", "#314146"
TEXT, MUTED, ACCENT = "#eaf0ee", "#a9bcb7", "#b3e288"
TEAMS = {2: "#ff847c", 3: "#79bdfa"}


def demo_time(tick, interval):
    milliseconds = round(tick * interval * 1000)
    return f"{milliseconds // 60000:02d}:{milliseconds // 1000 % 60:02d}.{milliseconds % 1000:03d}"


def fonts():
    from PIL import ImageFont

    fonts_dir = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    fallback = ImageFont.load_default

    def font(file, size):
        source = fonts_dir / file
        return ImageFont.truetype(str(source), size) if source.is_file() else fallback(size=size)

    return {
        "title": font("msyhbd.ttc", 28), "heading": font("msyhbd.ttc", 17),
        "body": font("msyh.ttc", 15), "small": font("msyh.ttc", 13),
        "name": font("msyhbd.ttc", 13), "tick": font("consola.ttf", 17),
    }


def fit(draw, text, font, max_width):
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text + "…"


def viewport(frames):
    coords = [(p["x"], p["y"]) for frame in frames for p in frame["players"]]
    if not coords:
        raise ValueError("所选时间范围没有记录可用于绘制的玩家坐标。")
    xs, ys = zip(*coords)
    center_x, center_y = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
    scale = min((MAP[2] - MAP[0] - 82) / max(max(xs) - min(xs), 280),
                (MAP[3] - MAP[1] - 105) / max(max(ys) - min(ys), 280))
    return center_x, center_y, scale


def map_layer(frames, faces, font):
    from PIL import Image, ImageDraw

    view_x, view_y, scale = viewport(frames)
    x_center, y_center = (MAP[0] + MAP[2]) / 2, (MAP[1] + MAP[3]) / 2

    def project(x, y):
        return x_center + (x - view_x) * scale, y_center - (y - view_y) * scale

    image = Image.new("RGB", (WIDTH, HEIGHT), BACKGROUND)
    draw = ImageDraw.Draw(image)
    draw.rectangle(MAP, fill="#131c20")
    draw.rectangle(SIDEBAR, fill=PANEL, outline=RULE)
    plane = Image.new("RGB", (MAP[2] - MAP[0], MAP[3] - MAP[1]), "#131c20")
    grid = ImageDraw.Draw(plane)
    origin_x, origin_y = project(0, 0)
    step = max(25, scale * 256)
    for x in range(round((origin_x - MAP[0]) % step), plane.width, max(1, round(step))):
        grid.line((x, 0, x, plane.height), fill="#1e2b30")
    for y in range(round((origin_y - MAP[1]) % step), plane.height, max(1, round(step))):
        grid.line((0, y, plane.width, y), fill="#1e2b30")
    if faces:
        heights = sorted(p["z"] for frame in frames for p in frame["players"])
        low_height, high_height = heights[0] - 120, heights[-1] + 100
        for face in faces:
            if not low_height <= face.height <= high_height:
                continue
            points = [(x - MAP[0], y - MAP[1]) for x, y in (project(*point) for point in face.points)]
            xs, ys = zip(*points)
            if max(xs) < 0 or max(ys) < 0 or min(xs) > plane.width or min(ys) > plane.height:
                continue
            gain = round(10 * (face.height - low_height) / max(high_height - low_height, 1))
            grid.polygon(points, fill=(36 + gain, 48 + gain, 51 + gain), outline=(46 + gain, 61 + gain, 64 + gain))
    image.paste(plane, MAP[:2])
    draw.rectangle(MAP, outline=RULE)
    map_label = "地图俯视" if faces else "坐标网格"
    draw.text((49, 117), map_label, fill=MUTED, font=font["small"], stroke_width=2, stroke_fill="#131c20")
    draw.text((931, 122), "击杀记录", fill=TEXT, font=font["heading"])
    draw.line((930, 153, 1231, 153), fill=RULE)
    return image, project


def interpolate(frame, upcoming, tick):
    if frame is upcoming or not 0 < upcoming["tick"] - frame["tick"] <= 15:
        return frame["players"]
    progress = min(1.0, max(0.0, (tick - frame["tick"]) / (upcoming["tick"] - frame["tick"])))
    next_positions = {p["id"]: p for p in upcoming["players"]}
    players = []
    for player in frame["players"]:
        target = next_positions.get(player["id"])
        if target and target["team"] == player["team"] and math.hypot(
            target["x"] - player["x"], target["y"] - player["y"]
        ) < 200:
            player = {**player, **{key: player[key] + (target[key] - player[key]) * progress
                                  for key in ("x", "y")}}
        players.append(player)
    return players


def event_details(replay, parsed):
    users = parsed.get("users", {})
    events = []
    for event in parsed["deaths"]:
        if not replay["start"] <= event["tick"] <= replay["end"] or (event.get("death_flags") or 0) & 0x20:
            continue
        killer = users.get(str(event["killer"]), {}).get("name") or "环境"
        victim = users.get(str(event["victim"]), {}).get("name") or f"#{event['victim']}"
        weapon = lookup_weapon(event["weapon"], event.get("weapon_log") or "", event.get("weapon_def"))["zh"]
        if event.get("custom") in {1, 50}:
            weapon += " · 爆头"
        events.append({**event, "killer_name": killer, "victim_name": victim, "weapon_label": weapon})
    return sorted(events, key=lambda event: event["tick"])


def frames_for_video(replay, parsed, faces, focus):
    from PIL import ImageDraw

    font = fonts()
    frames = replay["frames"]
    background, project = map_layer(frames, faces, font)
    ticks = [frame["tick"] for frame in frames]
    events = event_details(replay, parsed)
    event_ticks = [event["tick"] for event in events]
    interval, start, end = replay["interval"], replay["start"], replay["end"]
    positions = {}
    for event in events:
        i = bisect.bisect_left(ticks, event["tick"]) - 1
        if i >= 0 and event["tick"] - ticks[i] <= 12:
            for player in frames[i]["players"]:
                if player["id"] == event["victim"]:
                    positions[id(event)] = project(player["x"], player["y"])
                    break

    for number in range(max(1, round((end - start) * interval * FPS))):
        tick = start + number / (FPS * interval)
        i = bisect.bisect_right(ticks, tick) - 1
        players = []
        if i >= 0 and tick - ticks[i] <= 15:
            players = interpolate(frames[i], frames[min(i + 1, len(frames) - 1)], tick)
        image = background.copy()
        draw = ImageDraw.Draw(image)
        draw.text((29, 20), replay["map"], fill=TEXT, font=font["title"])
        draw.text((31, 57), "TF2 Demo 俯视回放  ·  录像可见范围内的玩家", fill=MUTED, font=font["body"])
        draw.text((1249, 22), demo_time(tick, interval), fill=TEXT, font=font["tick"], anchor="ra")
        draw.text((1249, 48), f"TICK {int(tick):06d}", fill=MUTED, font=font["tick"], anchor="ra")
        draw.line((29, 88, 1251, 88), fill=RULE)

        recent = bisect.bisect_right(event_ticks, tick)
        for event in events[max(0, recent - 6):recent]:
            point = positions.get(id(event))
            age = (tick - event["tick"]) * interval
            if point and age <= 1.1:
                x, y = point
                radius = 8 + 14 * age
                draw.ellipse((x - radius, y - radius, x + radius, y + radius), outline="#edcc88", width=2)
        for player in players:
            x, y = project(player["x"], player["y"])
            color = TEAMS.get(player["team"], MUTED)
            radius = 6 if player["name"] == replay["recorder"] else 4
            draw.ellipse((x - radius, y - radius, x + radius, y + radius), fill=color,
                         outline=TEXT if radius == 6 else BACKGROUND, width=1)
            if player.get("yaw") is not None:
                angle = math.radians(player["yaw"])
                draw.line((x, y, x + 12 * math.cos(angle), y - 12 * math.sin(angle)), fill=color, width=2)
            if radius == 6 or len(players) <= 16:
                name = fit(draw, player["name"], font["name"], 110)
                name_x = x + 8 if x + 8 + draw.textlength(name, font=font["name"]) < MAP[2] - 4 else x - 8
                draw.text((name_x, y - 8), name, anchor="lt" if name_x > x else "rt",
                          fill=TEXT if radius == 6 else color, font=font["name"], stroke_width=2, stroke_fill="#11181b")

        if not recent:
            draw.text((931, 169), "等待片段中的首次击杀…", fill=MUTED, font=font["small"])
        for row, event in enumerate(reversed(events[max(0, recent - 6):recent])):
            y = 172 + 73 * row
            draw.text((932, y), demo_time(event["tick"], interval), fill=ACCENT if row == 0 else MUTED, font=font["small"])
            draw.text((932, y + 22), fit(draw, f"{event['killer_name']} → {event['victim_name']}", font["body"], 299),
                      fill=TEXT, font=font["body"])
            draw.text((932, y + 44), fit(draw, event["weapon_label"], font["small"], 299), fill=MUTED, font=font["small"])
            draw.line((931, y + 65, 1231, y + 65), fill=RULE)

        for y, color, label in [(114, TEAMS[2], "RED"), (137, TEAMS[3], "BLU")]:
            draw.ellipse((814, y + 6, 823, y + 15), fill=color)
            draw.text((833, y + 2), label, fill=TEXT, font=font["small"], stroke_width=2, stroke_fill="#131c20")
        left, right, y = 30, 1250, 663
        draw.line((left, y, right, y), fill=RULE, width=2)
        for event in events:
            x = left + (event["tick"] - start) / max(1, end - start) * (right - left)
            draw.line((x, y - 4, x, y + 4), fill="#8b9b9b")
        if focus is not None and start <= focus <= end:
            x = left + (focus - start) / max(1, end - start) * (right - left)
            draw.line((x, y - 9, x, y + 8), fill="#edcc88", width=2)
            draw.text((x, 678), f"TICK {focus}", fill="#edcc88", font=font["small"], anchor="ma")
        x = left + (tick - start) / max(1, end - start) * (right - left)
        draw.ellipse((x - 4, y - 4, x + 4, y + 4), fill=ACCENT)
        draw.text((left, 677), demo_time(start, interval), fill=MUTED, font=font["small"])
        draw.text((right, 677), demo_time(end, interval), fill=MUTED, font=font["small"], anchor="ra")
        yield image


def export_demo(demo, output, start, end, bsp=None, focus=None):
    import json
    from .render import encoder as find_encoder

    if not 0 <= start < end:
        raise ValueError("出点 tick 必须大于非负入点 tick。")
    if demo.suffix.lower() != ".dem" or not demo.is_file():
        raise ValueError("请选择存在的 .dem 文件。")
    if output.suffix.lower() != ".mp4":
        raise ValueError("输出文件的扩展名应为 .mp4。")
    ffmpeg = find_encoder()
    if not ffmpeg:
        raise ValueError("找不到 FFmpeg，请安装 imageio-ffmpeg 或设置 TF2_FFMPEG。")
    suffix = ".exe" if os.name == "nt" else ""
    bins = PROJECT / "bin"
    kwargs = {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}
    parser = bins / f"tf2-clip-parser{suffix}"
    position_parser = bins / f"tf2-position-replay{suffix}"
    replay = json.loads(subprocess.check_output([str(position_parser), str(demo), str(start), str(end)], **kwargs))
    parsed = json.loads(subprocess.check_output([str(parser), str(demo)], **kwargs))
    if not replay["interval"] or not replay["frames"]:
        raise ValueError("这个时间段没有足够的录像数据。")
    if bsp is None and re.fullmatch(r"[a-zA-Z0-9_-]+", replay["map"]):
        paths = (directory / "maps" / (replay["map"] + ".bsp") for directory in tf2_dirs())
        bsp = next((path for path in paths if path.is_file()), None)
    faces = read_bsp_map(bsp) if bsp else []

    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as temp:
        video = Path(temp) / "replay.mp4"
        command = [
            ffmpeg, "-hide_banner", "-loglevel", "error", "-f", "rawvideo",
            "-pixel_format", "rgb24", "-video_size", f"{WIDTH}x{HEIGHT}", "-framerate", str(FPS),
            "-i", "-", "-an", "-c:v", "libx264", "-preset", "fast", "-crf", "19",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(video),
        ]
        with subprocess.Popen(command, stdin=subprocess.PIPE, **kwargs) as encoder:
            try:
                for image in frames_for_video(replay, parsed, faces, focus):
                    encoder.stdin.write(image.tobytes())
            finally:
                encoder.stdin.close()
            if encoder.wait():
                raise RuntimeError("FFmpeg 无法编码 MP4。")
        video.replace(output)


def main():
    args = argparse.ArgumentParser(description="在本地将 TF2 Demo 转成俯视回放 MP4。")
    args.add_argument("demo", type=Path)
    args.add_argument("output", type=Path)
    args.add_argument("--start", type=int, required=True, help="入点 tick")
    args.add_argument("--end", type=int, required=True, help="出点 tick")
    args.add_argument("--bsp", type=Path, help="录像地图的 BSP 文件")
    args.add_argument("--focus", type=int, help="在时间轴上标记的 tick")
    options = args.parse_args()
    export_demo(options.demo, options.output, options.start, options.end, options.bsp, options.focus)


if __name__ == "__main__":
    main()
