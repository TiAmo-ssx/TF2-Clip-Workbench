import mmap
import os
import re
import struct
from pathlib import Path

from .library import file_hash

STEAM_LIBRARY_PATH = re.compile(r'^\s*"path"\s+"([^"]+)"', re.MULTILINE | re.IGNORECASE)
UNSAFE_CONSOLE_PATH = re.compile(r'[";\x00-\x1f\x7f-\x9f]')


def suppress_recorded_notifications(copy):
    """Ignore recorded notification key presses on a private TF2 recording copy."""
    # A demo can trigger the current account's first notification during a seek,
    # leaving a modal over every subsequent startmovie. Only touch dem_consolecmd.
    with copy.open("r+b", buffering=0) as stream:
        header = stream.read(1072)
        if (len(header) != 1072 or header[:12] != struct.pack("<8sI", b"HL2DEMO", 3)
                or header[796:799] != b"tf\0"):
            return 0
        with mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_WRITE) as data:
            offset = len(header)
            count = 0
            while offset < len(data):
                kind = data[offset]
                if kind == 7:  # dem_stop can have a short final tick
                    break
                offset += 5  # command byte and tick, no split-screen slot in protocol 3
                if kind == 3:  # dem_synctick
                    continue
                if kind in (1, 2):  # signon/packet: view info plus two sequence numbers
                    offset += 84
                elif kind == 5:  # dem_usercmd command number
                    offset += 4
                elif kind not in (4, 6, 8):  # console command, data tables, string tables
                    break
                if offset + 4 > len(data):
                    break
                length, = struct.unpack_from("<I", data, offset)
                offset += 4
                end = offset + length
                if end > len(data):
                    break
                if kind == 4 and 0 < length <= 1024 and data[end - 1] == 0:
                    command = data[offset:end - 1].strip(b" \t;\r\n").lower()
                    if command in (b"cl_trigger_first_notification", b"cl_decline_first_notification"):
                        # Preserve the NUL terminator, packet lengths and all tick offsets.
                        data[offset:end - 1] = b" " * (length - 1)
                        count += 1
                offset = end
            return count


def tf2_dirs():
    override = os.environ.get("TF2_GAME_DIR")
    if override:
        return [Path(override).expanduser().resolve()]

    steam_roots = []
    if os.name == "nt":
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as key:
                root, _ = winreg.QueryValueEx(key, "SteamPath")
            steam_roots.append(Path(root))
        except OSError:
            pass
        if program_files := os.environ.get("ProgramFiles(x86)"):
            steam_roots.append(Path(program_files) / "Steam")

    libraries = list(steam_roots)
    for steam_root in steam_roots:
        try:
            folders = (steam_root / "steamapps" / "libraryfolders.vdf").read_text(
                encoding="utf-8-sig", errors="replace"
            )
        except OSError:
            continue
        libraries.extend(Path(path.replace("\\\\", "\\")) for path in STEAM_LIBRARY_PATH.findall(folders))

    installed = (library / "steamapps" / "common" / "Team Fortress 2" / "tf" for library in libraries)
    return list(dict.fromkeys(directory.resolve() for directory in installed if directory.is_dir()))


def existing_demo(value):
    if not value:
        return None
    try:
        path = Path(value).resolve(strict=True)
        if path.suffix.casefold() == ".dem" and path.is_file():
            return path
    except (OSError, RuntimeError, ValueError):
        pass
    return None


def matches_demo(path, expected_hash):
    try:
        return file_hash(path) == expected_hash
    except OSError:
        return False


def replay_source(demo):
    source = existing_demo(demo["source"])
    names = {Path(demo["name"].replace("\\", "/")).name}
    if source:
        names.add(source.name)
    for directory in tf2_dirs():
        candidates = [source] if source and source.is_relative_to(directory) else []
        candidates.extend(
            parent / name for parent in (directory / "demos", directory) for name in sorted(names)
        )
        for candidate in dict.fromkeys(candidates):
            path = existing_demo(candidate)
            if not path or not path.is_relative_to(directory):
                continue
            relative = path.relative_to(directory).as_posix()
            if not UNSAFE_CONSOLE_PATH.search(relative) and matches_demo(path, demo["hash"]):
                return {"source": str(path), "command": f'playdemo "{relative}"'}
    fallback = str(source) if source and matches_demo(source, demo["hash"]) else None
    return {"source": fallback, "command": None}
