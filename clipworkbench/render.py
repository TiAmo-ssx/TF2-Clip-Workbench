"""Local TF2 movie export. All game commands and filenames are generated here."""
import atexit
import contextlib
import errno
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import uuid
from pathlib import Path

from . import i18n
from . import camera, library, playback, session
from .session import send_game

SIZES = {720: 1280, 1080: 1920, 1440: 2560}
ROOT = library.PROJECT / "data"
HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
H264 = ["-c:v", "libx264", "-crf", "16", "-preset", "veryfast", "-pix_fmt", "yuv420p",
        "-movflags", "+faststart"]


def encoder():
    for path in [os.environ.get("TF2_FFMPEG"), library.PROJECT / "bin/ffmpeg.exe",
                 ROOT / "ffmpeg.exe", shutil.which("ffmpeg")]:
        if path and Path(path).is_file():
            return str(Path(path).resolve())
    try:
        import imageio_ffmpeg
        return imageio_ffmpeg.get_ffmpeg_exe()
    except (ImportError, RuntimeError):
        return None


def game_dir():
    return next((p for p in playback.tf2_dirs() if (p.parent / "tf_win64.exe").is_file()), None)


def running(image="tf_win64.exe"):
    result = subprocess.run(["tasklist.exe", "/FI", f"IMAGENAME eq {image}", "/NH", "/FO", "CSV"],
                           capture_output=True, creationflags=HIDDEN, timeout=10, check=True)
    return image.encode("ascii") in result.stdout.lower()


def make_vdm(ranges, interval, token, settings, player=None, keep=False, restore=None):
    actions = []

    def append(kind, tick, key, value):
        n = len(actions) + 1
        actions.append(f'"{n}"\n{{\nfactory "{kind}"\nname "cw{n}"\nstarttick "{tick}"\n{key} "{value}"\n}}')

    previous = 0
    warmup = max(5, round(.35 / interval))
    for i, (start, end) in enumerate(ranges):
        seek = previous + 2 if i else 1
        target = start - warmup
        if target > seek + 2:
            # A fixed capture step slows long demo skips. Restore it during
            # pre-roll, before any camera change or frame/audio capture.
            fast = settings.get("fastSeek", False) and warmup >= 10 and (target - seek) * interval >= 5
            if fast:
                append("PlayCommands", seek, "commands", "host_framerate 0")
                seek += 1
            append("SkipAhead", seek, "skiptotick", target)
            if fast:
                append("PlayCommands", target + 2, "commands", f"host_framerate {settings['fps']}")
        commands = ["gameui_hide"]
        if player:
            commands.append(camera.commands(player))
        if settings["hideHud"]:
            commands.extend(["cl_drawhud 0", "r_drawvgui 0"])
        if settings["hideChat"]:
            commands.append("hud_saytext_time 0")
        append("PlayCommands", max(previous + 1, start - 4), "commands", "; ".join(commands))
        append("PlayCommands", max(1, start), "commands", f"startmovie {token}/s{i}/frame")
        append("PlayCommands", end, "commands", "endmovie")
        previous = end
    finish = "stopdemo; echo CW_IDLE_" + token if keep else "quit"
    if restore:
        finish = "exec " + restore
    elif settings["hideHud"]:
        finish = "r_drawvgui 1; " + finish
    append("PlayCommands", previous + 4, "commands", finish)
    return "demoactions\n{\n" + "\n".join(actions) + "\n}\n"


def options(body):
    if not isinstance(body, dict):
        raise ValueError("请检查渲染参数。")
    if body.get("engine", "native") != "native":
        raise ValueError("当前仅支持 TF2 原生录制。请刷新页面后重新提交。")
    settings = dict(height=1080, fps=60, audio=True, hideHud=False, hideChat=True,
                    merge=False, background=True, keepWarm=False, original=False, fastSeek=False)
    for key, default in settings.items():
        value = body.get(key, default)
        if type(value) is not type(default):
            raise ValueError("渲染参数类型不正确。")
        settings[key] = value
    if settings["height"] not in SIZES or settings["fps"] not in (30, 60, 120):
        raise ValueError("请选择支持的分辨率和帧率。")
    return settings


def inputs(db, body):
    clips = body.get("clips")
    if not isinstance(clips, list) or not 1 <= len(clips) <= 100:
        raise ValueError("一次请选择 1 到 100 段素材。")
    jobs = []
    for entry in clips:
        if not isinstance(entry, dict):
            raise ValueError("片段参数不正确。")
        if "id" in entry:
            if not isinstance(entry["id"], str):
                raise ValueError("收藏编号不正确。")
            row = db.execute("SELECT payload FROM clips WHERE id=?", (entry["id"],)).fetchone()
            if not row:
                raise ValueError("收藏已变化，请刷新素材箱。")
            entry = json.loads(row[0])
        did, start, end = (entry.get(k) for k in ("demo_id", "start", "end"))
        if any(type(n) is not int or not 0 <= n <= 2**32 for n in (did, start, end)):
            raise ValueError("请选择录像并填写有效的整数 Tick。")
        row = db.execute("SELECT id,hash,name,source,ticks,interval,recorder FROM demos WHERE id=?", (did,)).fetchone()
        if not row or not row["interval"] or not 0 <= start < end <= row["ticks"]:
            raise ValueError("请检查录像、时间基准和入出点范围。")
        duration = (end - start) * row["interval"]
        if duration < 0.25:
            raise ValueError("单段至少需要 0.25 秒，请调整入出点。")
        player = camera.target(db, row, None if body.get("original") else entry.get("user"))
        first, last = entry.get("first", start), entry.get("last", end - 1)
        if player and (type(first) is not int or type(last) is not int or not start <= first <= last <= end):
            raise ValueError("击杀 Tick 必须位于片段范围内。")
        jobs.append(dict(demo=dict(row), start=start, end=end, player=player, first=first, last=last))
    grouped = {}
    for job in jobs:
        grouped.setdefault((job["demo"]["id"], (job["player"] or {}).get("user")), []).append(job)
    result = []
    for items in grouped.values():
        demo = items[0]["demo"]
        ranges = []
        player = items[0]["player"]
        for item in sorted(items, key=lambda item: item["start"]):
            start, end = item["start"], min(item["end"], demo["ticks"] - 6)
            if end <= start:
                raise ValueError("入点太接近录像末尾，请提前入点。")
            if ranges and start <= ranges[-1][1]:
                ranges[-1] = (ranges[-1][0], max(end, ranges[-1][1]))
            else:
                ranges.append((start, end))
        duration = sum(end - start for start, end in ranges) * demo["interval"]
        result.append(dict(demo=demo, ranges=ranges, selected=len(items), duration=duration, player=player, items=items))
    return result


class Cancelled(Exception):
    pass


def check(cancel):
    if cancel.is_set():
        raise Cancelled()


def run_encoder(args, cancel, seconds):
    with tempfile.TemporaryFile() as errors:
        process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                   stderr=errors, creationflags=HIDDEN)
        try:
            deadline = time.monotonic() + max(120, seconds * 8)
            while process.poll() is None:
                check(cancel)
                if time.monotonic() > deadline:
                    raise ValueError("视频编码超时。")
                cancel.wait(.25)
            if process.returncode:
                errors.seek(0)
                raise ValueError("FFmpeg 编码失败。 " + errors.read().decode("utf8", "replace")[-500:])
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()


def pipe_frames(folder, target, settings, ffmpeg, game, job, cancel, status):
    """Read TF2's uncompressed, top-down BGR frames as they arrive."""
    h, fps = settings["height"], settings["fps"]
    w = SIZES[h]
    expected = round(job["duration"] * fps)

    def start_encoder(size, errors):
        filters = []
        if size != (w, h):
            # Preserve the user's display mode. Fit the actual game frame into the export.
            filters = ["-vf", f"scale={w}:{h}:force_original_aspect_ratio=decrease:"
                       f"force_divisible_by=2,pad={w}:{h}:(ow-iw)/2:(oh-ih)/2,setsar=1"]
        cmd = [ffmpeg, "-v", "error", "-n", "-f", "rawvideo", "-pixel_format", "bgr24",
               "-video_size", f"{size[0]}x{size[1]}", "-framerate", str(fps), "-i", "pipe:0",
               *filters, *H264, str(target)]
        return subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL,
                                stderr=errors, creationflags=HIDDEN)

    started = last_update = time.monotonic()
    count = 0
    last_frame = started
    interval = job["demo"]["interval"]
    wait_for_load = 210 + job["start"] * interval * .25
    with tempfile.TemporaryFile() as errors:
        proc = None
        input_size = None
        try:
            while True:
                check(cancel)
                now = time.monotonic()
                if now - last_update >= .5:
                    if min(shutil.disk_usage(path).free for path in (folder, target.parent)) < 1024**3:
                        raise ValueError("剩余空间不足，已停止渲染。")
                    if count:
                        status(count)
                    last_update = now
                if now - last_frame > (45 if count else wait_for_load):
                    raise ValueError("回放长时间没有输出画面，请检查 Steam 和地图是否可用。")
                if count > expected + fps:
                    raise ValueError("回放未在出点停止，已中止录制。")
                frame = folder / f"frame{count:04d}.tga"
                following = job.get("following")
                exited = game.poll() is not None or (following is not None and following.is_file())
                # A subsequent frame guarantees that TF2 has closed the previous one.
                if not exited and now - last_frame > .15:
                    exited = idle_marker(job.get("idle"))
                ready = exited or (folder / f"frame{count + 1:04d}.tga").is_file()
                if not ready and now - last_frame > 2:
                    if frame.is_file() and frame.stat().st_size >= 18:
                        with frame.open("rb") as stream:
                            fw, fh = struct.unpack_from("<HH", stream.read(18), 12)
                        ready = frame.stat().st_size >= 18 + fw * fh * 3
                if not ready:
                    if count and count >= expected - 3 and now - last_frame > 10:
                        break
                    cancel.wait(.04)
                    continue
                if not frame.is_file():
                    if exited:
                        break
                    raise ValueError("逐帧文件不连续，请检查游戏盘剩余空间。")
                with frame.open("rb") as stream:
                    header = stream.read(18)
                    if len(header) != 18 or header[:3] != b"\0\0\2" or header[16:] != b"\x18\x20":
                        raise ValueError("TF2 输出的帧格式异常，无法读取 24 位 TGA。")
                    size = struct.unpack("<HH", header[12:16])
                    if min(size) < 1 or max(size) > 16384 or size[0] * size[1] > 40_000_000:
                        raise ValueError("TF2 输出的画面尺寸异常。")
                    if input_size and input_size != size:
                        raise ValueError("录制中游戏分辨率发生变化，请保持画面尺寸不变。")
                    length = size[0] * size[1] * 3
                    pixels = stream.read(length)
                if len(pixels) != length:
                    raise ValueError("TF2 输出的画面不完整。")
                if proc is None:
                    input_size = size
                    proc = start_encoder(size, errors)
                proc.stdin.write(pixels)
                frame.unlink()
                count += 1
                if count == 1:
                    status(1)
                last_frame = time.monotonic()
            if proc is None:
                raise ValueError("TF2 没有输出任何画面，请检查录像和地图。")
            proc.stdin.close()
            if proc.wait(timeout=60):
                raise BrokenPipeError()
        except OSError as exc:
            if not isinstance(exc, BrokenPipeError) and exc.errno != errno.EINVAL:
                raise
            errors.seek(0)
            detail = errors.read().decode("utf8", "replace")[-500:]
            raise ValueError("FFmpeg 编码失败。 " + (detail or str(exc))) from exc
        finally:
            if proc:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()
                with contextlib.suppress(OSError):
                    proc.stdin.close()
    if not count or abs(count - expected) > max(4, fps * .2):
        raise ValueError(f"录制不完整，预计 {expected} 帧，收到 {count} 帧。请检查 DEM 能否正常播放。")
    return count


def mux(folder, video, target, job, settings, ffmpeg, cancel):
    if not settings["audio"]:
        video.replace(target)
        return
    wav = folder / "frame.wav"
    if not wav.is_file() or wav.stat().st_size < 100:
        raise ValueError("没有录到游戏声音。请检查音频设备，或选择静音导出。")
    run_encoder([ffmpeg, "-nostdin", "-v", "error", "-n", "-i", str(video), "-i", str(wav),
                 "-af", "apad", "-shortest", "-c:v", "copy", "-c:a", "aac", "-b:a", "192k",
                 "-movflags", "+faststart", str(target)], cancel, job["duration"])
    video.unlink()


def hide_game_window(game, finished):
    """Hide only windows belonging to the TF2 process launched for this recording."""
    import ctypes
    from ctypes import wintypes
    user = ctypes.WinDLL("user32", use_last_error=True)
    user.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user.IsWindowVisible.argtypes = [wintypes.HWND]
    user.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def hide(hwnd, _):
        pid = wintypes.DWORD()
        user.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value == game.pid and user.IsWindowVisible(hwnd):
            user.ShowWindowAsync(hwnd, 0)
        return True

    while game.poll() is None and not finished.is_set():
        user.EnumWindows(hide, 0)
        finished.wait(.15)


def check_game():
    if running():
        raise ValueError("TF2 状态已变化，请重新提交以复用已有游戏。")
    if not running("steam.exe"):
        raise ValueError("请先启动 Steam 并登录，再重新提交。")


def prepare_demo(cleanup, tf, token, demo, source, actions):
    copy = tf / (token + ".dem")
    script = tf / (token + ".vdm")
    with open(source, "rb") as src, copy.open("xb") as dest:
        cleanup.callback(copy.unlink, missing_ok=True)
        shutil.copyfileobj(src, dest)
    if not playback.matches_demo(copy, demo["hash"]):
        raise ValueError("临时副本校验失败，请检查源文件。")
    with script.open("x", encoding="ascii") as f:
        cleanup.callback(script.unlink, missing_ok=True)
        f.write(actions)


def playback_vdm(tick, player=None):
    actions = ['demoactions', '{']
    if tick > 2:
        actions.append(f'1 {{ factory "SkipAhead" name "seek" starttick "1" skiptotick "{tick - 1}" }}')
    command = (camera.commands(player) + "; " if player else "") + "demoui"
    actions.append(f'2 {{ factory "PlayCommands" name "ui" starttick "{max(tick, 1)}" commands "{command}" }}')
    return "\n".join(actions + ["}", ""])


class WarmGame:
    def __init__(self):
        self.lock = threading.Lock()
        self.idle = None

    def take(self, signature=None, expected=None):
        with self.lock:
            if not self.idle or (expected is not None and self.idle[0] is not expected):
                return None
            game, previous, timer = self.idle
            self.idle = None
            timer.cancel()
            if game.poll() is None:
                if signature == previous:
                    return game
                game.terminate()
                game.wait(timeout=15)
            for log in game.workbench_logs:
                log.unlink(missing_ok=True)

    def save(self, game, signature):
        timer = threading.Timer(90, self.take, kwargs={"expected": game})
        timer.daemon = True
        with self.lock:
            self.idle = (game, signature, timer)
            timer.start()

    def available(self):
        with self.lock:
            return bool(self.idle and self.idle[0].poll() is None)


warm = WarmGame()
atexit.register(warm.take)


def idle_marker(path):
    if path and path.is_file():
        with path.open("rb") as stream:
            stream.seek(max(0, path.stat().st_size - 8192))
            return ("CW_IDLE_" + path.stem).encode() in stream.read()
    return False


_preview = None


def preview_owned():
    return bool(_preview and isinstance(_preview[0], subprocess.Popen) and _preview[0].poll() is None)


def retire_preview():
    global _preview
    if _preview:
        _preview[3].set()
        _preview = None


def launch_playback(demo, tick, player=None):
    global _preview
    tf = game_dir()
    if os.name != "nt" or not tf:
        raise ValueError("未找到 Windows 版 TF2。")
    warm.take()
    key = (demo["hash"], (player or {}).get("user"))
    source = playback.replay_source(demo)["source"]
    if not source:
        raise ValueError("请先重新关联原始 DEM。")
    if player:
        spans = camera.coverage(source, demo["hash"], demo["ticks"])
        camera.visible_range(spans, player, tick, tick + 1, tick, tick)
    current = _preview
    game = current[0] if current and current[0].poll() is None else session.find(tf)
    reused = game is not None
    playing = False
    if reused:
        playing, _ = session.inspect(game, tf)
        if playing and current and game is current[0] and current[1] == key:
            commands = ["+demo_gototick", str(tick), "0", "0", "+demo_resume"]
            if player:
                commands.extend(["+spec_autodirector", "0", "+spec_mode", "4",
                                 "+spec_player", "#" + str(player["user"])])
            send_game(game, tf, commands)
            return True
    else:
        check_game()
    token = "cw" + uuid.uuid4().hex[:16]
    with contextlib.ExitStack() as cleanup:
        prepare_demo(cleanup, tf, token, demo, source, playback_vdm(tick, player))
        if player:
            camera.enable_spectator(tf / (token + ".dem"))
        commands = (["+stopdemo"] if playing else []) + (["+tv_transmitall", "1"] if player else [])
        commands += ["+playdemo", token]
        if reused:
            send_game(game, tf, commands)
        else:
            game = subprocess.Popen([str(tf.parent / "tf_win64.exe"), "-steam", "-game", "tf",
                                     "-noip", "-insecure", "-novid", "-nojoy", *commands], cwd=tf.parent)
        files = cleanup.pop_all()
        retire_preview()
        retired = threading.Event()
        _preview = game, key, source, retired

    def on_exit():
        with contextlib.suppress(OSError):
            files.close()

    atexit.register(on_exit)

    def release():
        while not retired.wait(1) and game.poll() is None:
            pass
        atexit.unregister(on_exit)
        # Source can still hold the previous copy open during a map change.
        on_exit()
        for delay in (.3, 1, 3, 10):
            try:
                (tf / (token + ".dem")).unlink(missing_ok=True)
                return
            except PermissionError:
                time.sleep(delay)
    threading.Thread(target=release, daemon=True).start()
    return reused


def finish_existing(game, tf, log, restore):
    if game.poll() is not None or idle_marker(log):
        return
    # On cancellation or a failed capture, the final VDM action may never run.
    send_game(game, tf, ["+endmovie", "+exec", restore], timeout=60)
    deadline = time.monotonic() + 8
    while game.poll() is None and not idle_marker(log):
        if time.monotonic() > deadline:
            raise ValueError("TF2 未确认停止，请检查游戏控制台并执行 endmovie、host_framerate 0。")
        time.sleep(.05)


def capture(job, settings, tf, ffmpeg, target, cancel, status):
    started = time.perf_counter()
    recording = finishing = 0.0
    keep = settings.get("keepWarm", False) and settings.get("background", False)
    demo = job["demo"]
    token = "cw" + uuid.uuid4().hex[:16]
    folder = tf / token
    status("正在核对录像")
    source = playback.replay_source(demo)["source"]
    if not source:
        raise ValueError("没有匹配的原始 DEM，请先在 Demo 管理中重新关联。")
    player = job.get("player")
    if player:
        status(f"正在检查 {player['name']} 的可见区间")
        spans = camera.coverage(source, demo["hash"], demo["ticks"])
        ranges = []
        for item in sorted(job["items"], key=lambda item: item["start"]):
            first, last = item["first"], item["last"]
            left, right = camera.visible_range(spans, player, item["start"], min(item["end"], demo["ticks"]-6), first, last)
            if left > first or right < last or (right-left)*demo["interval"] < .25:
                raise ValueError(f"可见时间过短，无法完整录制 {player['name']} 的击杀。")
            if ranges and left <= ranges[-1][1]:
                ranges[-1] = ranges[-1][0], max(ranges[-1][1], right)
            else:
                ranges.append((left, right))
        job["ranges"] = ranges
        job["duration"] = sum(b-a for a,b in ranges) * demo["interval"]
    h = settings["height"]
    fps = settings["fps"]
    expected = round(job["duration"] * fps)
    need = Path(source).stat().st_size + 2 * 1024**3
    need += min(expected + 15, 250) * h * SIZES[h] * 3
    if shutil.disk_usage(tf).free < need:
        raise ValueError(f"游戏盘需约 {math.ceil(need / 1024**3)} GB 临时空间，请缩短片段或降低画质。")
    with contextlib.ExitStack() as cleanup:
        folder.mkdir()
        cleanup.callback(shutil.rmtree, folder)
        ranges = job["ranges"]
        for i in range(len(ranges)):
            (folder / f"s{i}").mkdir()
        check(cancel)
        existing = None if warm.available() else session.find(tf)
        restore = log = None
        if existing:
            status("正在检查已打开的 TF2")
            state = session.inspect(existing, tf)
            commands, restore, log = session.capture_commands(cleanup, tf, token, state, settings, player)
        prepare_demo(cleanup, tf, token, demo, source,
                     make_vdm(ranges, demo["interval"], token, settings, player, keep, restore))
        job["filteredNotifications"] = playback.suppress_recorded_notifications(tf / (token + ".dem"))
        if player:
            camera.enable_spectator(tf / (token + ".dem"))
        args = [str(tf.parent / "tf_win64.exe"), "-steam", "-game", "tf", "-insecure", "-noip",
                "-windowed", "-w", str(SIZES[h]), "-h", str(h), "-novid", "-nojoy"]
        if player:
            args += ["+tv_transmitall", "1"]
        if settings["hideChat"]:
            args += ["+hud_saytext_time", "0"]
        startup = None
        if settings["background"] and not existing:
            args += ["-noborder", "-x", "30000", "-y", "30000", "+engine_no_focus_sleep", "0",
                     "+snd_mute_losefocus", "0"]
            startup = subprocess.STARTUPINFO()
            startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            startup.wShowWindow = 4  # SW_SHOWNOACTIVATE
        args += ["+host_framerate", str(fps)]
        if settings["hideHud"]:
            args += ["+sv_cheats", "1", "+cl_drawhud", "0"]
        check(cancel)
        signature = tuple(args)
        if existing:
            game = existing
            reused = True
        else:
            log = tf / (token + ".log") if keep else None
            commands = (["+con_logfile", log.name] if log else []) + ["+playdemo", token]
            game = warm.take(signature if keep else None)
            reused = game is not None
            if not reused:
                check_game()
                game = subprocess.Popen(args + commands, cwd=tf.parent, startupinfo=startup)
                game.workbench_logs = []
            if log:
                game.workbench_logs.append(log)
        finished = threading.Event()
        parts = []
        total = 0
        sent = False
        try:
            if existing:
                send_game(game, tf, commands)
                sent = True
                retire_preview()
            elif reused:
                send_game(game, tf, ["+host_framerate", str(fps), *commands])
            elif settings["background"]:
                threading.Thread(target=hide_game_window, args=(game, finished), daemon=True).start()
            for i, (start, stop) in enumerate(ranges):
                prefix = f"第 {i+1}/{len(ranges)} 段 · "
                status(prefix + ("复用 TF2 · " if reused else "") + f"定位 Tick {start}")
                video = target.parent / f"raw{i}.mp4"
                part = target.parent / f"part{i}.mp4"
                frames_dir = folder / f"s{i}"
                segment = dict(demo=demo, start=start, duration=(stop-start)*demo["interval"],
                               following=folder / f"s{i+1}" / "frame0000.tga", idle=log)
                first_output = None

                def report(count):
                    nonlocal first_output
                    if first_output is None:
                        first_output = time.perf_counter()
                    status(prefix + "录制并编码", total + count, expected)

                total += pipe_frames(frames_dir, video, settings, ffmpeg, game, segment, cancel, report)
                encoded = time.perf_counter()
                recording += encoded - (first_output or encoded)
                check(cancel)
                status(prefix + "封装 MP4", total, expected)
                mux(frames_dir, video, part, segment, settings, ffmpeg, cancel)
                finishing += time.perf_counter() - encoded
                parts.append(part)
            end_capture = time.perf_counter()
            if not existing and keep and game.poll() is None and idle_marker(log):
                warm.save(game, signature)
                game = None
        finally:
            if existing:
                if sent:
                    finish_existing(game, tf, log, restore)
            elif game is not None:
                finished.set()
                if game.poll() is None:
                    game.terminate()
                    game.wait(timeout=15)
                for path in game.workbench_logs:
                    path.unlink(missing_ok=True)
        check(cancel)
        if len(parts) == 1:
            parts[0].replace(target)
        else:
            status(f"按时间顺序拼接 {len(parts)} 段")
            concatenate(parts, target, ffmpeg, cancel, total / fps)
        finished_at = time.perf_counter()
        elapsed = finished_at - started
        finishing += finished_at - end_capture
        job["timing"] = dict(reused=reused, existing=bool(existing), total=round(elapsed, 3),
                             setup=round(elapsed - finishing - recording, 3),
                             recording=round(recording, 3), finishing=round(finishing, 3))
        return round(total / fps, 3)


def concatenate(movies, target, ffmpeg, cancel, seconds):
    # Only internally generated file names are written to the concat list.
    with tempfile.TemporaryDirectory(dir=movies[0].parent) as folder:
        playlist = Path(folder) / "list.txt"
        playlist.write_text("".join(f"file '../{path.name}'\n" for path in movies), encoding="ascii")
        run_encoder([ffmpeg, "-nostdin", "-v", "error", "-n", "-f", "concat", "-safe", "0",
                     "-i", str(playlist), "-c", "copy", "-movflags", "+faststart", str(target)],
                    cancel, seconds)


def prerequisites():
    if os.name != "nt" or not game_dir():
        return "需要 Windows 和 Steam 版 64 位 TF2。可设置 TF2_GAME_DIR 指向 tf 文件夹。"
    if not encoder():
        return "找不到 FFmpeg。请安装 imageio-ffmpeg 或设置 TF2_FFMPEG。"
    return ""


def movie_name(row):
    # Old exports use the ID alone. Derive paths here, never from a client-supplied path.
    stem = row["id"]
    if row.get("renamed"):
        label = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", row["title"]).strip(" .")
        stem = (label[:80] or "TF2") + "_" + stem
    return stem + ".mp4"


class RenderQueue:
    def __init__(self, root, history=()):
        self.lock = threading.Lock()
        self.active = None
        self.changing_storage = False
        self.jobs = []
        self.waiting = []
        self.cancel = threading.Event()
        self.set_directories(root, history)

    def set_directories(self, root, history):
        with self.lock:
            self.root = root
            self.locations = {}
            self.jobs = [row for row in self.jobs if row["state"] != "done"]
            for folder in (root, *history):
                try:
                    manifests = list(folder.glob("*.json"))
                except OSError:
                    continue
                for manifest in manifests:
                    try:
                        if (not re.fullmatch("[a-f0-9]{32}", manifest.stem) or manifest.is_symlink()
                                or manifest.stem in self.locations):
                            continue
                        row = json.loads(manifest.read_text(encoding="utf8"))
                        if row["id"] != manifest.stem or row["state"] != "done":
                            continue
                        movie = folder / movie_name(row)
                        if movie.is_file() and not movie.is_symlink():
                            row.update(size=movie.stat().st_size, created=movie.stat().st_mtime)
                            self.locations[row["id"]] = folder
                            self.jobs.append(row)
                    except (OSError, ValueError, KeyError, TypeError, AttributeError):
                        continue
            self.jobs.sort(key=lambda row: row.get("created", 0))

    def snapshot(self):
        with self.lock:
            return [dict(row, filename=movie_name(row), directory=str(self.locations[row["id"]]))
                    if row["state"] == "done" else dict(row) for row in self.jobs]

    def manage(self, key, changes):
        with self.lock:
            row = next((item for item in self.jobs if item["id"] == key), None)
            if not row or row["state"] != "done":
                raise ValueError("只能管理已完成的视频，请刷新列表。")
            if any(key in job.get("sources", ()) and job["state"] in ("waiting", "running")
                   for job in self.jobs):
                raise ValueError("该视频正在用于生成合集，请等合并结束。")
            root = self.locations[key]
            movie = root / movie_name(row)
            manifest = root / (key + ".json")
            if movie.is_symlink() or manifest.is_symlink() or not manifest.is_file():
                raise ValueError("文件记录异常，请检查输出目录。")
            if changes is None:
                # Restore the record if Windows refuses to remove an open video.
                staged = root / (uuid.uuid4().hex + ".deleting")
                manifest.rename(staged)
                try:
                    movie.unlink(missing_ok=True)
                except OSError:
                    staged.rename(manifest)
                    raise
                self.jobs.remove(row)
                del self.locations[key]
                staged.unlink()
                return
            if not movie.is_file():
                raise ValueError("找不到视频文件，请检查输出目录。")
            title, note = changes.get("title"), changes.get("note", row.get("note", ""))
            if not isinstance(title, str) or not title.strip(" .") or len(title) > 160:
                raise ValueError("请填写 1 到 160 个字符的视频名称。")
            if not isinstance(note, str) or len(note) > 1000:
                raise ValueError("备注最多 1000 个字符。")
            updated = dict(row, title=title.strip(), note=note.strip())
            if updated["title"] != row["title"]:
                updated.setdefault("originalTitle", row["title"])
                updated["renamed"] = True
            dest = root / movie_name(updated)
            rename = dest.name != movie.name
            if rename and dest.exists() and not dest.samefile(movie):
                raise ValueError("已存在同名文件，请更换名称。")
            with tempfile.TemporaryDirectory(dir=root) as folder:
                meta = Path(folder) / "updated.json"
                meta.write_text(json.dumps(updated, ensure_ascii=False), encoding="utf8")
                if rename:
                    movie.rename(dest)
                try:
                    meta.replace(manifest)
                except OSError:
                    if rename:
                        dest.rename(movie)
                    raise
                row.update(updated)

    def submit(self, jobs, settings):
        reason = prerequisites()
        if reason:
            raise ValueError(reason)
        try:
            self.root.mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            raise ValueError("视频目录不可用，请在存储设置中选择可写目录。") from exc
        with self.lock:
            group = []
            for job in jobs:
                ranges = job["ranges"]
                label = f"{ranges[0][0]}–{ranges[0][1]}" if len(ranges) == 1 else i18n.translate("{0} 段拼接", len(ranges))
                name = f"{job['demo']['name']} · {label}"
                row = self.add(name, job["duration"], settings, job)
                row.update(ranges=ranges, selected=job["selected"])
                if job.get("player"):
                    row["view"] = job["player"]["name"]
                    row["title"] += " · " + i18n.translate("{0} 观战视角", row["view"])
                group.append(row)
            if settings["merge"] and len(group) > 1:
                merged = self.add(i18n.translate("合集 · {0} 个视频", len(group)), sum(r["seconds"] for r in group), settings, group)
                merged["sources"] = [item["id"] for item in group]
            if self.active is None:
                self.active = threading.Thread(target=self.worker, daemon=True)
                self.active.start()

    def add(self, title, seconds, settings, payload):
        row = dict(id=uuid.uuid4().hex, title=title, seconds=round(seconds, 3),
                   state="waiting", message="排队中", settings=settings)
        self.jobs.append(row)
        self.waiting.append((row, payload))
        return row

    def stop(self, key):
        with self.lock:
            for row in self.jobs:
                if row["id"] != key:
                    continue
                if row["state"] == "running":
                    self.cancel.set()
                    row["message"] = "正在停止"
                elif row["state"] == "waiting":
                    row.update(state="cancelled", message="已取消")
                return

    def worker(self):
        while True:
            with self.lock:
                if not self.waiting:
                    self.active = None
                    return
                row, payload = self.waiting.pop(0)
                if row["state"] != "waiting":
                    continue
                self.cancel.clear()
                row.update(state="running", message="准备中")
            def status(text, frames=None, expected=None):
                with self.lock:
                    row["message"] = text
                    if frames is not None:
                        row.update(frames=frames, expected=expected)
            key = row["id"]
            final = self.root / (key + ".mp4")
            try:
                with tempfile.TemporaryDirectory(dir=self.root) as folder:
                    target = Path(folder) / "movie.mp4"
                    if isinstance(payload, list):
                        if any(item["state"] != "done" for item in payload):
                            raise ValueError("有录像未成功，已跳过合集。其他已完成的视频仍可下载。")
                        status("正在合并")
                        with self.lock:
                            row["seconds"] = round(sum(item["seconds"] for item in payload), 3)
                        movies = [self.root / (item["id"] + ".mp4") for item in payload]
                        concatenate(movies, target, encoder(), self.cancel, row["seconds"])
                    else:
                        duration = capture(payload, row["settings"], game_dir(), encoder(), target, self.cancel, status)
                        if duration:
                            with self.lock:
                                row["seconds"] = duration
                                row["ranges"] = payload["ranges"]
                                if payload.get("filteredNotifications"):
                                    row["filteredNotifications"] = payload["filteredNotifications"]
                                if "timing" in payload:
                                    row["timing"] = payload["timing"]
                    check(self.cancel)
                    if target.stat().st_size < 1024:
                        raise ValueError("没有生成有效视频。")
                    completed = dict(row, state="done", message="已完成", size=target.stat().st_size,
                                     created=target.stat().st_mtime)
                    meta = Path(folder) / "movie.json"
                    meta.write_text(json.dumps(completed, ensure_ascii=False), encoding="utf8")
                    target.replace(final)
                    meta.replace(final.with_suffix(".json"))
                with self.lock:
                    self.locations[key] = self.root
                    row.update(completed)
            except Cancelled:
                with self.lock:
                    row.update(state="cancelled", message="已取消")
            except Exception as exc:
                with self.lock:
                    row.update(state="failed", message=str(exc) or "渲染失败，请检查游戏和磁盘空间。")


def register(app, paths):
    from flask import abort, jsonify, request, send_file
    queue = RenderQueue(paths.video, paths.history)
    app.extensions["renders"] = queue

    @app.post("/api/demos/<int:demo_id>/play")
    def play(demo_id):
        body = request.get_json(silent=True)
        tick = body.get("tick") if isinstance(body, dict) else None
        with library.connect(paths.db) as db:
            demo = db.execute("SELECT id,name,source,hash,ticks,recorder FROM demos WHERE id=?", (demo_id,)).fetchone()
            player = camera.target(db, demo, body.get("user")) if demo and isinstance(body, dict) else None
        if not demo or type(tick) is not int or not 0 <= tick < demo["ticks"]:
            raise ValueError("请填写录像范围内的整数 Tick。")
        with queue.lock:
            if queue.active:
                raise ValueError("请等待录制结束后再打开回放。")
            reused = launch_playback(dict(demo), tick, player)
        return jsonify(ok=True, reused=bool(reused))

    @app.get("/api/game")
    def game_status():
        try:
            return jsonify(existing=os.name == "nt" and not warm.available() and running())
        except (OSError, subprocess.SubprocessError):
            return jsonify(existing=False)

    def localized_jobs():
        jobs = queue.snapshot()
        for job in jobs:
            job["message"] = i18n.message(job.get("message", ""))
        return jobs

    @app.get("/api/renders")
    def list_renders():
        return jsonify(jobs=localized_jobs(), warm=warm.available(), directory=str(queue.root.resolve()),
                       problem=i18n.message(prerequisites()))

    @app.post("/api/renders/release")
    def release_game():
        warm.take()
        return jsonify(ok=True)

    @app.post("/api/renders")
    def submit_renders():
        body = request.get_json(silent=True)
        settings = options(body)
        with library.connect(paths.db) as db:
            jobs = inputs(db, body)
        queue.submit(jobs, settings)
        return jsonify(jobs=localized_jobs()), 202

    @app.post("/api/renders/<key>/cancel")
    def stop_render(key):
        queue.stop(key)
        return jsonify(ok=True)

    @app.route("/api/renders/<key>", methods=["POST", "DELETE"])
    def manage_render(key):
        if not re.fullmatch("[a-f0-9]{32}", key):
            abort(404)
        changes = None
        if request.method == "POST":
            changes = request.get_json(silent=True)
            if not isinstance(changes, dict):
                raise ValueError("请检查视频名称和备注。")
        try:
            queue.manage(key, changes)
        except OSError:
            return jsonify(error="文件操作失败，请关闭占用视频的程序并检查目录权限。"), 409
        return jsonify(ok=True)

    @app.get("/api/renders/<key>/video")
    def video(key):
        if not re.fullmatch("[a-f0-9]{32}", key):
            abort(404)
        row = next((item for item in queue.snapshot() if item["id"] == key and item["state"] == "done"), None)
        if not row:
            abort(404)
        path = Path(row["directory"]) / movie_name(row)
        if not path.is_file() or path.is_symlink():
            abort(404)
        title = re.sub(r'[^\w.-]+', '_', row["title"])[:100]
        return send_file(path.resolve(), mimetype="video/mp4", conditional=True,
                         as_attachment=request.args.get("download") == "1", download_name=title + ".mp4")



