import hashlib
import json
import math
import re
from collections import defaultdict
from pathlib import Path

from .i18n import translate
from .weapons import display_name, localized_wiki, lookup_weapon, weapon_option

CLASSES = {
    1: "侦察兵", 2: "狙击手", 3: "士兵", 4: "爆破手", 5: "医生",
    6: "机枪手", 7: "火焰兵", 8: "间谍", 9: "工程师",
}
METHODS = {
    "normal": "常规击杀",
    "headshot": "爆头", "backstab": "背刺", "critical": "暴击", "minicrit": "迷你暴击",
    "reflect": "反弹", "taunt": "嘲讽击杀", "sentry": "步哨击杀",
    "telefrag": "传送击杀", "afterburn": "余焰", "environment": "环境击杀",
    "other": "其他方式", "unknown": "方式未识别",
}
# Valve source-sdk-2013, tf_shareddefs.h: ETFDmgCustom / IsTauntDmg.
# TF_DMG_WRENCH_FIX also occupies a slot, despite its different prefix.
TAUNTS = {7, 9, 10, 13, 15, 21, 24, 29, 33, 38, 52, 62, 82, 86}
DEATH_FEIGN = 0x20
DMG_CRITICAL = 1 << 20
MODES = {"single", "fast", "same", "life", "switch"}
HIGHLIGHTS = {
    "soldier_air_rocket": "士兵火箭空中击杀",
    "sniper_airshot": "狙击手空中击杀",
    "pyro_reflect_rocket": "火焰兵反弹火箭",
    "bow": "弓箭击杀",
    "bow_headshot": "弓箭爆头",
    "sticky": "黏弹击杀",
}
AIR_HIGHLIGHTS = {"soldier_air_rocket", "sniper_airshot"}
SOLDIER_ROCKETS = {
    "rocket_projectile", "Rocket_Launcher", "Original", "Direct_Hit", "Black_Box",
    "Liberty_Launcher", "Cow_Mangler_5000", "Beggar's_Bazooka", "Air_Strike",
}
SNIPER_BOWS = {"Huntsman", "Fortified_Compound"}
STICKY_LAUNCHERS = {"sticky_projectile", "Stickybomb_Launcher", "Scottish_Resistance", "Quickiebomb_Launcher"}
TIME = re.compile(r"\d+(?::[0-5]?\d){0,2}(?:\.\d{1,6})?")


def parse_time(value, unit):
    value = str(value).strip()
    if not value:
        return None
    pattern = r"\d{1,10}" if unit == "tick" else TIME
    if not re.fullmatch(pattern, value) or len(value) > 24:
        raise ValueError("请输入有效的录像时间（例如 06:30.250）或非负整数 tick。")
    if unit == "tick":
        return int(value)
    parts = value.split(":")
    return sum(float(part) * 60**i for i, part in enumerate(reversed(parts)))


def options(params):
    unit = params.get("unit", "time")
    highlight = params.get("highlight", "")
    # Older shared streak searches specified a threshold without an explicit mode.
    legacy_fast = not highlight and ("k" in params or "seconds" in params)
    mode = params.get("mode", "fast" if legacy_fast else "single")
    method = params.get("method", "")
    sort = params.get("sort", "time")
    if unit not in {"time", "tick"} or mode not in MODES or sort not in {"time", "kills", "span"}:
        raise ValueError("无效的查询选项。")
    if method and method not in METHODS:
        raise ValueError("无效的击杀方式。")
    if highlight and highlight != "any" and highlight not in HIGHLIGHTS:
        raise ValueError("无效的精彩一击类型。")
    start = parse_time(params.get("start", ""), unit)
    end = parse_time(params.get("end", ""), unit)
    if start is not None and end is not None and end < start:
        raise ValueError("结束时间需要大于或等于起始时间。")
    limit = int(params.get("k", "3"))
    seconds = float(params.get("seconds", "8"))
    before = float(params.get("before", "5"))
    after = float(params.get("after", "3"))
    klass = int(params.get("class", "") or 0)
    if not (2 <= limit <= 500 and 0.1 <= seconds <= 600 and 0 <= before <= 120 and 0 <= after <= 120):
        raise ValueError("连杀数需为 2–500，速杀窗口需为 0.1–600 秒，片头片尾各为 0–120 秒。")
    if klass and klass not in CLASSES:
        raise ValueError("无效的兵种。")
    return dict(unit=unit, mode=mode, start=start, end=end, method=method, klass=klass, highlight=highlight,
                k=limit, seconds=seconds, before=before, after=after,
                sort=sort, weapon=params.get("weapon", ""))


def translate_kill(kill, locale="zh-CN"):
    names = lookup_weapon(kill["weapon"], kill.get("log_weapon") or "", kill.get("weapon_def"))
    kill.update(label=display_name(names, locale), weapon_en=names["en"],
                weapon_wiki=localized_wiki(names["wiki"], locale), weapon_key=names["key"])


def airshot_types(kill):
    if kill.get("klass") == 3 and kill["weapon_key"] in SOLDIER_ROCKETS:
        return ["soldier_air_rocket"]
    if kill.get("klass") == 2:
        return ["sniper_airshot"]
    return []


def tag_highlights(kill):
    key = kill["weapon_key"]
    tags = airshot_types(kill) if kill.get("victim_airborne") is True else []
    if key == "reflected_rocket" and kill.get("klass") in {None, 7}:
        tags.append("pyro_reflect_rocket")
    if key in SNIPER_BOWS or (key == "arrow_projectile" and kill.get("klass") == 2):
        if "headshot" in kill["methods"]:
            tags.append("bow_headshot")
        tags.append("bow")
    if key in STICKY_LAUNCHERS:
        tags.append("sticky")
    kill["highlights"] = tags


def weapon_variants(kill, locale="zh-CN"):
    for token in dict.fromkeys(filter(None, (kill["weapon"], kill["log_weapon"]))):
        names = lookup_weapon(token)
        yield token, weapon_option(names, locale)
    if kill["weapon_def"]:
        item = kill["weapon_def"]
        names = lookup_weapon("", "", item)
        yield f"item:{item}", (weapon_option(names, locale) if names["wiki"] else
                               {"label": translate("物品", locale=locale), "en": names["en"]})
    if kill["weapon_wiki"]:
        names = lookup_weapon(kill["weapon"], kill["log_weapon"], kill["weapon_def"])
        yield f"weapon:{kill['weapon_key']}", weapon_option(names, locale)


def kill_methods(event, weapon):
    tags = []
    custom = event.get("custom")
    if custom in {1, 51}:
        tags.append("headshot")
    if custom == 2:
        tags.append("backstab")
    if event.get("crit") == 2 or (event.get("crit") is None and (event.get("damage") or 0) & DMG_CRITICAL):
        tags.append("critical")
    if event.get("crit") == 1:
        tags.append("minicrit")
    if weapon.startswith("deflect_"):
        tags.append("reflect")
    if custom in TAUNTS or weapon.startswith("taunt_"):
        tags.append("taunt")
    if custom == 30 or weapon.startswith(("obj_sentrygun", "tf_projectile_sentryrocket")):
        tags.append("sentry")
    if custom == 16 or weapon == "telefrag":
        tags.append("telefrag")
    if custom == 3:
        tags.append("afterburn")
    if weapon == "world" or custom == 40:
        tags.append("environment")
    if not tags:
        if custom == 0 and event.get("crit") == 0:
            tags.append("normal")
        else:
            tags.append("other" if custom else "unknown")
    return tags


def player_events(demo, users, who, locale="zh-CN"):
    payload = json.loads(demo["payload"])
    player = users[who] if who in users else f"#{who}"
    events = [
        (int(event["tick"]), event.get("order", i), i, event, False)
        for i, event in enumerate(payload.get("deaths", []))
        if who in (event.get("killer"), event.get("victim"))
        and not (event.get("death_flags") or 0) & DEATH_FEIGN
    ]
    events.extend(
        (int(event["tick"]), event["order"], -1, event, True)
        for event in payload.get("boundaries", []) if event["user"] == who
    )
    kills, deaths = [], []
    streak, life, started = 0, 0, False
    for tick, _, ordinal, event, boundary in sorted(events, key=lambda event: event[:3]):
        if boundary or event["victim"] == who:
            if not boundary:
                attacker = event.get("killer")
                deaths.append(dict(tick=tick, name=users.get(attacker, f"#{attacker}") if attacker else translate("环境", locale=locale),
                                   self=attacker == who))
            streak, life, started = 0, life + 1, True
            continue
        if not event.get("victim"):
            continue
        streak += 1
        victim, assister = event["victim"], event.get("assister")
        weapon = event.get("weapon") or "未知武器"
        log_weapon = event.get("weapon_log") or ""
        item = event.get("weapon_def")
        item = item if item and 0 < item < 65535 else None
        kill = dict(
            ordinal=ordinal, tick=tick, player=player, victim=users.get(victim, f"#{victim}"),
            assister=users.get(assister, f"#{assister}") if assister else "",
            weapon=weapon, log_weapon=log_weapon,
            weapon_def=item, methods=kill_methods(event, weapon),
            klass=event.get("killer_class"), victim_class=event.get("victim_class"),
            victim_airborne=event.get("victim_airborne"), airborne_source=event.get("airborne_source"),
            life=life, streak=streak, partial=not started, game_streak=event.get("game_streak"),
        )
        translate_kill(kill, locale)
        tag_highlights(kill)
        kills.append(kill)
    return kills, deaths


def time_bounds(demo, settings):
    start, end = settings["start"], settings["end"]
    if settings["unit"] == "tick":
        return start or 0, min(demo["ticks"], end) if end is not None else demo["ticks"]
    interval = demo["interval"]
    if not interval and (start is not None or end is not None):
        return None
    if not interval:
        return 0, demo["ticks"]
    return (math.ceil(start / interval - 1e-8) if start is not None else 0,
            min(demo["ticks"], math.floor(end / interval + 1e-8)) if end is not None else demo["ticks"])


def best_runs(kills, settings, interval):
    mode, threshold = settings["mode"], settings["k"]
    if mode == "single":
        return [[kill] for kill in kills]
    grouped = defaultdict(list)
    for kill in kills:
        key = kill["tick"] if mode == "same" else kill["life"]
        grouped[key].append(kill)
    if mode == "life":
        return [run for run in grouped.values() if run[-1]["streak"] >= threshold]
    if mode == "same":
        return [run for run in grouped.values() if len(run) >= threshold]
    if not interval:
        return []
    max_ticks = math.floor(settings["seconds"] / interval + 1e-8)
    results = []
    for run in grouped.values():
        right, previous_right = 0, -1
        weapon_counts = defaultdict(int)
        for left in range(len(run)):
            while right < len(run) and run[right]["tick"] - run[left]["tick"] <= max_ticks:
                weapon_counts[run[right]["weapon_key"]] += 1
                right += 1
            if right > previous_right and right - left >= threshold and (mode != "switch" or len(weapon_counts) > 1):
                results.append(run[left:right])
                previous_right = right
            weapon = run[left]["weapon_key"]
            weapon_counts[weapon] -= 1
            if not weapon_counts[weapon]:
                del weapon_counts[weapon]
    return results


def make_clip(demo, who, kills, before=5, after=3):
    first, last = kills[0]["tick"], kills[-1]["tick"]
    interval = demo["interval"]
    # Ordinals distinguish multiple deaths in the same tick.
    identity = f"{demo['hash']}:{who}:" + ",".join(str(kill["ordinal"]) for kill in kills)
    source = demo["source"]
    return dict(
        id=hashlib.sha256(identity.encode()).hexdigest()[:32],
        demo_id=demo["id"], demo=demo["name"], map=demo["map"], extent=demo["ticks"],
        player=kills[0]["player"], user=who, interval=interval, first=first, last=last,
        start=max(0, first - round(before / interval)) if interval else first,
        end=min(demo["ticks"], last + round(after / interval)) if interval else last,
        source=source if source and Path(source).is_file() else None,
        kills=kills,
    )


def locate_tick(db, params, locale="zh-CN"):
    """A demo tick is local to a recording. Return all plausible recordings."""
    settings = options(dict(unit="tick", start=params.get("tick", ""), before=params.get("before", "5")))
    tick, before = settings["start"], settings["before"]
    if tick is None:
        raise ValueError("请输入要反查的 Tick。")
    matches = []
    for demo in db.execute("SELECT * FROM demos WHERE ticks >= ? ORDER BY name DESC, id DESC", (tick,)):
        offset = round(before / demo["interval"]) if demo["interval"] else 0

        def at_position(t):
            return t == tick or max(0, t - offset) == tick

        # Only reconstruct player histories for possible matches. player_events
        # keeps fake deaths, self kills and life boundaries consistent with search.
        candidates = {event.get("killer") for event in json.loads(demo["payload"]).get("deaths", [])
                      if at_position(int(event["tick"]))}
        if not candidates:
            continue
        names = dict(db.execute("SELECT user_id,name FROM players WHERE demo_id=?", (demo["id"],)))
        for who in sorted(candidates.intersection(names)):
            kills, _ = player_events(demo, names, who, locale)
            grouped = defaultdict(list)
            for kill in kills:
                if at_position(kill["tick"]):
                    grouped[kill["tick"]].append(kill)
            for first, hits in grouped.items():
                matches.append(dict(demo_id=demo["id"], demo=demo["name"], player=names[who], user=who,
                                    first=first, exact=first == tick, interval=demo["interval"],
                                    weapons=list(dict.fromkeys(hit["label"] for hit in hits)), count=len(hits)))
    return sorted(matches, key=lambda match: not match["exact"])


def find_clips(db, params, locale="zh-CN"):
    settings = options(params)
    selected_demo = params.get("demo", "")
    player = params.get("player", "")
    if not re.fullmatch(r"[us]:\d{1,10}", player):
        raise ValueError("请选择要查询的玩家。")
    if selected_demo and not re.fullmatch(r"\d{1,10}", selected_demo):
        raise ValueError("请选择有效的录像。")
    field = "user_id" if player.startswith("u:") else "steam"
    if field == "user_id" and not selected_demo:
        raise ValueError("跨录像查询需要选择带 Steam ID 的玩家。")
    conditions, values = [f"p.{field}=?"], [player[2:]]
    if selected_demo:
        conditions.append("d.id=?")
        values.append(selected_demo)
    if params.get("map"):
        conditions.append("d.map=?")
        values.append(params["map"])
    roles = db.execute(
        f"SELECT d.*,p.user_id FROM demos d JOIN players p ON p.demo_id=d.id WHERE {' AND '.join(conditions)}",
        values,
    ).fetchall()
    results, timelines, weapons = [], {}, {}
    untimed = set()
    unknown_airborne = 0
    older_indexes = set()
    highlight = settings["highlight"]
    summary = {"kills": 0, "highlights": 0, "fast": 0}
    quick_run = dict(settings, mode="fast", k=3, seconds=8)
    for demo in roles:
        demo_id = demo["id"]
        names = dict(db.execute("SELECT user_id,name FROM players WHERE demo_id=?", (demo_id,)))
        who = demo["user_id"]
        kills, deaths = player_events(demo, names, who, locale)
        matching_weapon_ordinals = set()
        for kill in kills:
            variants = dict(weapon_variants(kill, locale))
            weapons.update(variants)
            if not settings["weapon"] or settings["weapon"] in variants:
                matching_weapon_ordinals.add(kill["ordinal"])
        bounds = time_bounds(demo, settings)
        if not bounds or (not demo["interval"] and settings["mode"] in {"fast", "switch"}):
            untimed.add(demo_id)
        if not bounds:
            continue
        start, end = bounds
        if start > end:
            continue
        timelines.setdefault(demo_id, dict(
            id=demo_id, name=demo["name"], map=demo["map"], start=start, end=end,
            interval=demo["interval"], kills=[], deaths=[], total_kills=0,
        ))
        timelines[demo_id]["deaths"].extend(death for death in deaths if start <= death["tick"] <= end)
        in_range = [kill for kill in kills if start <= kill["tick"] <= end]
        timelines[demo_id]["total_kills"] += len(in_range)
        filtered = [
            kill for kill in in_range if kill["ordinal"] in matching_weapon_ordinals
            and (not settings["method"] or settings["method"] in kill["methods"])
            and (not settings["klass"] or kill["klass"] == settings["klass"])
        ]
        # Quick views share the user's scope and filters, and only change mode/highlight.
        # Count a bow headshot once, even though it matches two highlight types.
        summary["kills"] += len(filtered)
        summary["highlights"] += sum(bool(kill["highlights"]) for kill in filtered)
        quick_runs = best_runs(filtered, quick_run, demo["interval"])
        summary["fast"] += len(quick_runs)
        if highlight:
            if demo["format"] < 3 and (highlight == "any" or highlight in AIR_HIGHLIGHTS):
                older_indexes.add(demo_id)
            if highlight == "any" or highlight in AIR_HIGHLIGHTS:
                air_types = AIR_HIGHLIGHTS if highlight == "any" else {highlight}
                unknown_airborne += sum(
                    kill["victim_airborne"] is None and bool(air_types.intersection(airshot_types(kill)))
                    for kill in filtered
                )
            filtered = [
                kill for kill in filtered
                if (bool(kill["highlights"]) if highlight == "any" else highlight in kill["highlights"])
            ]
        timelines[demo_id]["kills"].extend(filtered)
        runs = quick_runs if settings == quick_run and not highlight else best_runs(filtered, settings, demo["interval"])
        results.extend(
            make_clip(demo, who, run, settings["before"], settings["after"])
            for run in runs
        )
    if settings["sort"] == "kills":
        results.sort(key=lambda result: (-len(result["kills"]), result["demo"], result["first"]))
    elif settings["sort"] == "span":
        results.sort(key=lambda result: (
            (result["last"] - result["first"]) * (result["interval"] or math.inf)
            if result["last"] > result["first"] else 0, result["demo"], result["first"],
        ))
    else:
        results.sort(key=lambda result: (result["demo"], result["first"]))
    return dict(
        results=results, timelines=list(timelines.values()), untimed=len(untimed), summary=summary,
        unknown_airborne=unknown_airborne, older_indexes=len(older_indexes),
        weapons=[{"id": weapon, **names} for weapon, names in
                 sorted(weapons.items(), key=lambda entry: (
                     0 if entry[0].startswith("weapon:") else 2 if entry[0].startswith("item:") else 1,
                     entry[1]["label"], entry[0],
                 ))],
    )
