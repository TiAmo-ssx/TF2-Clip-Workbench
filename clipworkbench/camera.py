"""Select the local Source spectator camera on a verified, private replay copy."""
import functools
import json
import struct
import subprocess

from . import library


@functools.lru_cache(maxsize=12)
def coverage(source, digest, ticks):
    # The caller verifies the file hash before consulting this cache.
    try:
        result = subprocess.run([library.PROJECT / "bin/tf2-position-replay.exe", source,
                                 "0", str(ticks), "--views"], capture_output=True,
                                timeout=120, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(result.stdout)
        return data["spans"]
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as exc:
        raise ValueError("无法核对玩家视角，请确认位置解析器已更新，或选用原始视角。") from exc


def enable_spectator(copy):
    # Protocol 24 svc_ServerInfo has a 6-bit message ID, 16-bit protocol,
    # 32-bit server count, then the SourceTV flag. Only touch this flag.
    with copy.open("r+b") as stream:
        header = stream.read(1072)
        if len(header) != 1072 or header[:16] != struct.pack("<8sII", b"HL2DEMO", 3, 24):
            raise ValueError("该 DEM 版本不支持重建观战视角。")
        map_name = header[536:796].split(b"\0", 1)[0]
        if not map_name or header[796:799] != b"tf\0":
            raise ValueError("无法识别 TF2 录像头。")
        prefix = stream.read(93)
        if len(prefix) != 93 or prefix[0] != 1:
            raise ValueError("无法读取录像初始化数据。")
        block = stream.read(min(65536, struct.unpack_from("<I", prefix, 89)[0]))
        marker = b"tf\0" + map_name + b"\0"
        matches = []
        for shift in range(8):
            pattern = (int.from_bytes(marker, "little") << shift).to_bytes(len(marker)+1, "little")
            offset = block.find(pattern[1:-1]) - 37
            if offset < 0:
                continue
            value = int.from_bytes(block[offset:offset+36], "little") >> shift
            if (value & 0x3fffff) != ((24 << 6) | 8):
                continue
            if (value >> 232 & 255) >= (value >> 240 & 255):
                continue
            matches.append(divmod(offset * 8 + shift + 54, 8))
        if len(matches) != 1:
            raise ValueError("无法可靠识别观战信息，已停止以避免录错视角。")
        offset, bit = matches[0]
        stream.seek(1072 + 93 + offset)
        stream.write(bytes([block[offset] | (1 << bit)]))


def target(db, demo, user):
    if user is None:
        return None
    if type(user) is not int or not 1 <= user <= 65535:
        raise ValueError("无效的玩家编号。")
    row = db.execute("SELECT name FROM players WHERE demo_id=? AND user_id=?", (demo["id"], user)).fetchone()
    if not row:
        raise ValueError("该玩家不在录像中，请重新选择。")
    if row["name"] == demo["recorder"] and db.execute(
            "SELECT count(*) FROM players WHERE demo_id=? AND name=?", (demo["id"], row["name"])).fetchone()[0] == 1:
        return None
    return dict(user=user, name=row["name"])


def commands(player):
    return f"spec_autodirector 0; spec_mode 4; spec_player #{player['user']}"


def visible_range(spans, player, start, end, first, last):
    for left, right in spans.get(str(player["user"]), []):
        if left <= first + 2 and right >= last - 2:
            return max(start, left + 4), min(end, right + 1)
    raise ValueError(f"录像没有连续记录 {player['name']} 在 Tick {first}–{last} 的视角。"
                     "请缩短片段、换用该玩家的个人 DEM 或完整 SourceTV 录像。")
