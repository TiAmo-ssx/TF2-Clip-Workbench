import hashlib
import json
import os
import re
import sqlite3
import stat
import subprocess
from contextlib import contextmanager, closing
from pathlib import Path

PROJECT = Path(__file__).resolve().parents[1]
DEMO_DIR = Path(os.environ.get("CLIP_WORKBENCH_DATA", PROJECT / "data"))
CURRENT_FORMAT = 3
STEAM_ID = re.compile(r"(?:\[U:1:(\d+)\]|STEAM_[01]:([01]):(\d+)|(\d{17}))", re.I)

SCHEMA = """
CREATE TABLE IF NOT EXISTS demos (
    id INTEGER PRIMARY KEY,
    hash TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    map TEXT NOT NULL,
    recorder TEXT NOT NULL,
    interval REAL,
    ticks INTEGER NOT NULL,
    source TEXT,
    format INTEGER NOT NULL,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS players (
    demo_id INTEGER NOT NULL REFERENCES demos(id) ON DELETE CASCADE,
    user_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    steam TEXT,
    PRIMARY KEY (demo_id, user_id)
);
CREATE INDEX IF NOT EXISTS player_steam ON players(steam);
CREATE TABLE IF NOT EXISTS clips (
    id TEXT PRIMARY KEY,
    payload TEXT NOT NULL,
    saved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS presets (
    name TEXT PRIMARY KEY COLLATE NOCASE,
    payload TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS demo_sequence (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    last_id INTEGER NOT NULL
);
INSERT OR IGNORE INTO demo_sequence (singleton, last_id)
SELECT 1, MAX(
    COALESCE((SELECT MAX(id) FROM demos), 0),
    COALESCE((SELECT MAX(CAST(json_extract(payload, '$.demo_id') AS INTEGER)) FROM clips), 0)
);
"""


@contextmanager
def connect(path):
    with closing(sqlite3.connect(path, timeout=30)) as db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        with db:
            yield db


def init(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with connect(path) as db:
        db.execute("PRAGMA journal_mode = WAL")
        db.executescript(SCHEMA)


def file_hash(path):
    # The same streamed SHA-256 identity as TF2 Demo Analyzer.
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def library_identity(path):
    return "tf2-clip-workbench-" + hashlib.sha256(os.fsencode(path.resolve())).hexdigest()


def list_demos(db):
    demos = []
    for row in db.execute(
        """WITH clip_counts AS (
               SELECT CAST(json_extract(payload, '$.demo_id') AS INTEGER) AS demo_id, COUNT(*) AS clips
               FROM clips GROUP BY demo_id
           )
           SELECT d.id, d.name, d.map, d.recorder, d.interval, d.ticks, d.source, d.format,
                  (SELECT COUNT(*) FROM players WHERE demo_id = d.id) AS players,
                  COALESCE(json_array_length(d.payload, '$.deaths'), 0) AS events,
                  COALESCE(c.clips, 0) AS clips
           FROM demos d LEFT JOIN clip_counts c ON c.demo_id = d.id
           ORDER BY d.name DESC, d.id DESC"""
    ):
        demo = dict(row, source_path=row["source"], source_status="unlinked", size=None)
        if demo["source_path"]:
            try:
                info = Path(demo["source_path"]).stat()
            except (OSError, ValueError):
                info = None
            if info and stat.S_ISREG(info.st_mode):
                demo.update(source_status="linked", size=info.st_size)
            else:
                demo.update(source_status="missing", source=None)
        demos.append(demo)
    return demos


def remove_demos(db, ids):
    selection = json.dumps(ids)
    db.execute("BEGIN IMMEDIATE")
    blocked = [row[0] for row in db.execute(
        """SELECT DISTINCT CAST(json_extract(payload, '$.demo_id') AS INTEGER) AS demo_id
           FROM clips WHERE demo_id IN (SELECT value FROM json_each(?)) ORDER BY demo_id""",
        (selection,),
    )]
    if blocked:
        return [], blocked
    deleted = db.execute(
        "DELETE FROM demos WHERE id IN (SELECT value FROM json_each(?)) RETURNING id",
        (selection,),
    )
    return sorted(row[0] for row in deleted), []


def steam_account(raw):
    match = STEAM_ID.fullmatch(str(raw).strip())
    if not match:
        return None
    bracket, parity, number, steam64 = match.groups()
    if bracket is not None:
        account = int(bracket)
    elif parity is not None:
        account = 2 * int(number) + int(parity)
    else:
        account = int(steam64) - 76561197960265728
    return str(account) if 0 < account < 2**32 else None


def parse_path(path):
    if path.suffix.lower() != ".dem" or not path.is_file():
        raise ValueError("请选择存在的 .dem 文件。")
    suffix = ".exe" if os.name == "nt" else ""
    parser = Path(os.environ.get("CLIP_WORKBENCH_PARSER", PROJECT / "bin" / f"tf2-clip-parser{suffix}"))
    if not parser.is_file():
        raise ValueError("找不到解析器。请根据 README 构建程序或配置 CLIP_WORKBENCH_PARSER。")
    # Adapted from TF2 Demo Analyzer's subprocess / JSON parser wrapper.
    result = subprocess.run(
        [str(parser.resolve()), str(path)],
        capture_output=True,
        encoding="utf-8",
        errors="replace",
        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        timeout=600,
        check=False,
    )
    if result.returncode:
        raise ValueError(f"{path.name} 解析失败。{result.stderr.strip()[:400]}")
    try:
        return json.loads(result.stdout)
    except json.JSONDecodeError as error:
        raise ValueError(f"{path.name} 的解析输出无效。") from error


def store_demo(db, digest, name, data, source=None, *, expected_id=None):
    header = data.get("header", {})
    interval = float(data.get("intervalPerTick") or 0)
    ticks = int(header.get("ticks") or 0)
    duration = float(header.get("duration") or 0)
    interval = round(interval, 8) if 0 < interval < 1 else None
    if interval is None and ticks > 0 and 0 < duration / ticks < 1:
        interval = duration / ticks
    extent = max([ticks, *(int(death["tick"]) for death in data.get("deaths", []))])
    fmt = int(data.get("format", 1))
    payload = {field: data[field] for field in ("deaths", "boundaries") if field in data}
    db.execute("BEGIN IMMEDIATE")
    current = db.execute("SELECT id, format FROM demos WHERE hash=?", (digest,)).fetchone()
    if expected_id is not None and (current is None or current["id"] != expected_id):
        raise ValueError("这份录像的索引已变化，请刷新管理页。")
    if current and current["format"] > fmt:
        if source:
            db.execute("UPDATE demos SET source=? WHERE id=?", (str(source), current["id"]))
        return current["id"]
    values = (
        str(header.get("map") or "未知地图"), str(header.get("nick") or ""),
        interval, extent, str(source) if source else None, fmt, json.dumps(payload, ensure_ascii=False),
    )
    if current:
        demo_id = current["id"]
        db.execute(
            """UPDATE demos SET map=?, recorder=?, interval=?, ticks=?,
               source=COALESCE(?, source), format=?, payload=? WHERE id=?""",
            (*values, demo_id),
        )
        db.execute("DELETE FROM players WHERE demo_id=?", (demo_id,))
    else:
        # Keep old clip references and direct links unique after deletion from existing databases.
        demo_id = db.execute(
            "UPDATE demo_sequence SET last_id = last_id + 1 WHERE singleton=1 RETURNING last_id"
        ).fetchone()[0]
        db.execute(
            """INSERT INTO demos(id,hash,name,map,recorder,interval,ticks,source,format,payload)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (demo_id, digest, name, *values),
        )
    db.executemany(
        "INSERT INTO players(demo_id,user_id,name,steam) VALUES (?,?,?,?)",
        (
            (demo_id, int(user_id), str(info.get("name") or f"#{user_id}"), steam_account(info.get("steamId")))
            for user_id, info in data.get("users", {}).items()
        ),
    )
    return demo_id


def import_demo(db_path, path, *, expected_id=None, reparse=False):
    if path.suffix.lower() != ".dem" or not path.is_file():
        raise ValueError("请选择存在的 .dem 文件。")
    path = path.resolve(strict=True)
    digest = file_hash(path)
    with connect(db_path) as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute("SELECT id,format FROM demos WHERE hash=?", (digest,)).fetchone()
        if expected_id is not None and (existing is None or existing["id"] != expected_id):
            raise ValueError("这个文件的内容与所选 Demo 的索引不一致。")
        if existing and existing["format"] >= CURRENT_FORMAT and not reparse:
            db.execute("UPDATE demos SET source=? WHERE id=?", (str(path), existing["id"]))
            return existing["id"]
    data = parse_path(path)
    with connect(db_path) as db:
        return store_demo(db, digest, path.name, data, None if reparse else path, expected_id=expected_id)


def import_legacy(db_path, old_path):
    old_uri = old_path.resolve(strict=True).as_uri() + "?mode=ro"
    with closing(sqlite3.connect(old_uri, uri=True)) as old:
        rows = old.execute(
            """SELECT m.demo_hash, m.demo_name, r.json_data
               FROM matches m JOIN raw_data r ON r.match_id=m.id
               ORDER BY m.id"""
        )
        count = 0
        for digest, name, payload in rows:
            with connect(db_path) as db:
                store_demo(db, digest, name, json.loads(payload))
            count += 1
    return count


def people(db, demo_id=None):
    if demo_id is not None:
        return [
            {"id": f"u:{row['user_id']}", "name": row["name"], "steam": row["steam"]}
            for row in db.execute(
                "SELECT user_id,name,steam FROM players WHERE demo_id=? ORDER BY name COLLATE NOCASE",
                (demo_id,),
            )
        ]
    return [
        {"id": f"s:{row['steam']}", "name": row["name"], "steam": row["steam"], "demos": row["demos"],
         "aliases": [name for name in json.loads(row["names"]) if name != row["name"]]}
        for row in db.execute(
            """WITH ranked AS (
                   SELECT steam,name,demo_id,
                          ROW_NUMBER() OVER (PARTITION BY steam ORDER BY demo_id DESC, user_id DESC) AS position
                   FROM players WHERE steam IS NOT NULL
               )
               SELECT steam,MAX(CASE WHEN position=1 THEN name END) AS name, COUNT(DISTINCT demo_id) AS demos,
                      json_group_array(DISTINCT name) AS names
               FROM ranked GROUP BY steam ORDER BY name COLLATE NOCASE"""
        )
    ]
