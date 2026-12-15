"""Read a Source BSP's world faces for the overhead replay background."""

import lzma
import struct
from dataclasses import dataclass
from pathlib import Path


_HEADER_SIZE = 1036
_LUMP = struct.Struct("<IIII")
_FACE = struct.Struct("<HBBihhhh4sif2i2iiHHI")
_PLANE = struct.Struct("<4fi")
_VERTEX = struct.Struct("<3f")
_EDGE = struct.Struct("<2H")
_INT = struct.Struct("<i")
_TEXINFO = struct.Struct("<16fii")
_TEXDATA = struct.Struct("<3f5i")
_MODEL = struct.Struct("<9f3i")
_SURF_SKY = 0x0006
_SURF_NODRAW = 0x0080
_MAX_LUMP_BYTES = 128 * 1024 * 1024


@dataclass(frozen=True)
class MapFace:
    points: tuple[tuple[float, float], ...]
    height: float
    material: str


def _read_lump(bsp: bytes, index: int) -> bytes:
    offset, length, _, unpacked_size = _LUMP.unpack_from(bsp, 8 + index * _LUMP.size)
    if offset + length > len(bsp):
        raise ValueError(f"BSP lump {index} extends beyond the file")
    data = bsp[offset:offset + length]
    if not unpacked_size:
        return data
    if len(data) < 17 or data[:4] != b"LZMA":
        raise ValueError(f"BSP lump {index} uses an unknown compression format")
    raw_size, packed_size = struct.unpack_from("<II", data, 4)
    if not 0 < raw_size <= _MAX_LUMP_BYTES or raw_size != unpacked_size or packed_size != len(data) - 17:
        raise ValueError(f"BSP lump {index} has an invalid LZMA header")
    # Source stores a five-byte LZMA properties header and an unwrapped payload.
    alone = data[12:17] + struct.pack("<Q", raw_size) + data[17:]
    decoder = lzma.LZMADecompressor(format=lzma.FORMAT_ALONE, memlimit=_MAX_LUMP_BYTES)
    decoded = decoder.decompress(alone, max_length=raw_size)
    if len(decoded) != raw_size:
        raise ValueError(f"BSP lump {index} is incomplete")
    return decoded


def _material_names(bsp: bytes) -> list[str]:
    strings = _read_lump(bsp, 43)
    names = []
    for (offset,) in _INT.iter_unpack(_read_lump(bsp, 44)):
        end = strings.find(b"\0", offset)
        names.append(strings[offset:end].decode("utf-8", errors="replace") if 0 <= offset < end else "")
    return names


def read_bsp_map(path: str | Path) -> list[MapFace]:
    """Return upward-facing world polygons in back-to-front height order."""
    bsp = Path(path).read_bytes()
    if len(bsp) < _HEADER_SIZE or bsp[:4] != b"VBSP":
        raise ValueError("Expected a Source BSP map")

    planes = list(_PLANE.iter_unpack(_read_lump(bsp, 1)))
    textures = list(_TEXDATA.iter_unpack(_read_lump(bsp, 2)))
    vertices = list(_VERTEX.iter_unpack(_read_lump(bsp, 3)))
    texinfo = list(_TEXINFO.iter_unpack(_read_lump(bsp, 6)))
    faces = _read_lump(bsp, 7)
    edges = list(_EDGE.iter_unpack(_read_lump(bsp, 12)))
    surfedges = [index for (index,) in _INT.iter_unpack(_read_lump(bsp, 13))]
    model = _MODEL.unpack_from(_read_lump(bsp, 14))
    world_first, world_count = model[-2:]
    materials = _material_names(bsp)

    polygons = []
    for index in range(world_first, world_first + world_count):
        plane, side, _, first, count, texture = _FACE.unpack_from(faces, index * _FACE.size)[:6]
        if count < 3 or texture < 0:
            continue
        normal_z = planes[plane][2] * (-1 if side else 1)
        if normal_z < 0.13:
            continue
        flags, material = texinfo[texture][-2:]
        if material < 0 or flags & (_SURF_SKY | _SURF_NODRAW):
            continue
        name = materials[textures[material][3]].lower()
        if name.startswith("tools/"):
            continue
        polygon = [vertices[edges[abs(edge)][edge < 0]] for edge in surfedges[first:first + count]]
        if len(polygon) < 3:
            continue
        points = tuple((x, y) for x, y, _ in polygon)
        height = sum(z for _, _, z in polygon) / len(polygon)
        polygons.append(MapFace(points, height, name))
    return sorted(polygons, key=lambda face: face.height)
