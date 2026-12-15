"""Talk to an already open TF2 through Source's single-instance command forwarding."""
import contextlib
import ctypes
import os
import re
import subprocess
import time
import uuid
import weakref
from ctypes import wintypes
from pathlib import Path

HIDDEN = getattr(subprocess, "CREATE_NO_WINDOW", 0)
VARS = ("host_framerate", "demo_quitafterplayback", "hud_saytext_time", "cl_drawhud",
        "r_drawvgui", "engine_no_focus_sleep", "snd_mute_losefocus", "tv_transmitall",
        "spec_autodirector")


class ExistingGame:
    """A read-only process handle. Never grant termination rights for an existing game."""

    def __init__(self, pid, executable):
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.OpenProcess.restype = wintypes.HANDLE
        kernel.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        kernel.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD,
                                                      wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]
        self.pid = pid
        self.kernel = kernel
        self.handle = kernel.OpenProcess(0x100000 | 0x1000, False, pid)  # synchronize, query limited
        if not self.handle:
            raise ValueError("无法访问已打开的 TF2。请用相同权限运行游戏和剪辑台。")
        weakref.finalize(self, kernel.CloseHandle, self.handle)
        name = ctypes.create_unicode_buffer(32768)
        size = wintypes.DWORD(len(name))
        if (not kernel.QueryFullProcessImageNameW(self.handle, 0, name, ctypes.byref(size))
                or Path(name.value).resolve() != executable.resolve()):
            raise ValueError("当前 TF2 与检测到的安装目录不一致，请检查 TF2_GAME_DIR。")

    def poll(self):
        return None if self.kernel.WaitForSingleObject(self.handle, 0) == 258 else 0


def find(tf):
    if os.name != "nt" or not tf:
        return None
    result = subprocess.run(["tasklist.exe", "/FI", "IMAGENAME eq tf_win64.exe", "/NH", "/FO", "CSV"],
                            capture_output=True, creationflags=HIDDEN, timeout=10, check=True)
    pids = re.findall(rb'^"tf_win64\.exe","(\d+)"', result.stdout, re.I | re.M)
    if not pids:
        if b"tf_win64.exe" in result.stdout.lower():
            raise ValueError("无法确认 TF2 进程，请稍后重试。")
        return None
    if len(pids) != 1:
        raise ValueError("检测到多个 TF2 进程，请等待游戏加载完毕或只保留一个窗口。")
    return ExistingGame(int(pids[0]), tf.parent / "tf_win64.exe")


def send_game(game, tf, commands, timeout=10):
    if game.poll() is not None:
        raise ValueError("TF2 已退出，请重新提交。")
    # Only this short-lived forwarding helper belongs to us.
    helper = subprocess.Popen([str(tf.parent / "tf_win64.exe"), "-hijack", "-game", "tf", *commands],
                              cwd=tf.parent, creationflags=HIDDEN)
    try:
        if helper.wait(timeout=timeout):
            raise ValueError("TF2 未接受指令，请等游戏回到主菜单后重试。")
    except subprocess.TimeoutExpired as exc:
        helper.terminate()
        helper.wait()
        raise ValueError("TF2 正在忙，请等地图载入完成后重试。") from exc


def read_status(text):
    # Only accept the two known local states. Never disconnect a live match.
    channels = re.findall(r"NetChannel '([^']+)':", text)
    if channels == ["DEMO"]:
        playing = True
    elif not channels and "No active net channels." in text:
        playing = False
    else:
        raise ValueError("TF2 可能正在对局或连接服务器。请先回到主菜单，剪辑台不会断开对局。")
    values = dict(re.findall(r'^"(\w+)" = "(-?\d+(?:\.\d+)?)"', text, re.M))
    if any(key not in values for key in VARS):
        raise ValueError("无法读取 TF2 的录制设置，请等游戏回到主菜单后重试。")
    if float(values["demo_quitafterplayback"]):
        raise ValueError("游戏已设置播放结束自动退出。请先在 TF2 控制台输入 demo_quitafterplayback 0。")
    return playing, values


def inspect(game, tf):
    key = "cw" + uuid.uuid4().hex[:16]
    script, log = tf / "cfg" / (key + ".cfg"), tf / (key + ".log")
    with contextlib.ExitStack() as cleanup:
        with script.open("x", encoding="ascii") as out:
            cleanup.callback(script.unlink, missing_ok=True)
            out.write("\n".join([f"con_logfile {log.name}", "net_channels", *VARS,
                                 f"echo CW_READY_{key}", 'con_logfile ""', ""]))
        cleanup.callback(log.unlink, missing_ok=True)
        send_game(game, tf, ["+exec", script.name])
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline and game.poll() is None:
            if log.is_file():
                text = log.read_text("utf8", errors="replace")
                if f"CW_READY_{key}" in text:
                    return read_status(text)
            time.sleep(.05)
        raise ValueError("TF2 没有响应，请等主菜单加载完成，确认游戏与剪辑台的运行权限一致。")


def capture_commands(cleanup, tf, token, state, settings, player):
    playing, values = state
    changes = {"host_framerate": settings["fps"], "engine_no_focus_sleep": 0, "snd_mute_losefocus": 0}
    if settings["hideChat"]:
        changes["hud_saytext_time"] = 0
    if player:
        changes["tv_transmitall"] = 1
    restore = [k for k in changes if k != "snd_mute_losefocus"]
    if player:
        restore.append("spec_autodirector")
    if settings["hideHud"]:
        restore.extend(["cl_drawhud", "r_drawvgui"])
    log = tf / (token + ".log")
    stop = tf / "cfg" / (token + "_end.cfg")
    cleanup.callback(log.unlink, missing_ok=True)
    with stop.open("x", encoding="ascii") as out:
        cleanup.callback(stop.unlink, missing_ok=True)
        out.write("\n".join([*(f"{k} {values[k]}" for k in restore), "stopdemo",
                             f"snd_mute_losefocus {values['snd_mute_losefocus']}", f"con_logfile {log.name}", f"echo CW_IDLE_{token}", 'con_logfile ""', ""]))
    commands = ["+stopdemo"] if playing else []
    commands += ["+hideconsole", "+gameui_hide"]
    for k, v in changes.items():
        commands.extend(["+" + k, str(v)])
    commands.extend(["+playdemo", token])
    return commands, stop.name, log
