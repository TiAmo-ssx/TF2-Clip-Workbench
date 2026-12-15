"""Resolve Team Fortress 2 death-event identifiers to localized weapon names."""

import json
from pathlib import Path
from urllib.parse import quote

from .i18n import translate

_CATALOG = json.loads(Path(__file__).with_name("weapon_catalog.json").read_text(encoding="utf-8"))
_NAMES = _CATALOG["names"]
_ALIASES = _CATALOG["aliases"]
_ITEMS = _CATALOG["items"]
_REFINEMENTS = _CATALOG["refinements"]
_WIKI = "https://wiki.teamfortress.com/wiki/"


def lookup_weapon(raw_weapon: str, log_weapon: str = "", item_id: int | None = None) -> dict:
    """Return Chinese and English display names, a Wiki link, and a stable key."""
    raw = (raw_weapon or "").casefold().strip()
    logged = (log_weapon or "").casefold().strip()
    raw_key = _ALIASES.get(raw)
    log_key = _ALIASES.get(logged)
    item_key = _ITEMS.get(str(item_id))
    key = raw_key or log_key
    if raw in _REFINEMENTS:
        family = _REFINEMENTS[raw]
        # Third-party kills may report the item the attacker is currently holding.
        if log_key in family:
            key = log_key
        if item_key in family and (log_key == raw_key or log_key not in family):
            key = item_key
    elif not raw and not logged:
        key = item_key

    if key:
        zh, en, page = _NAMES[key]
        wiki = _WIKI + quote(page, safe="/()") if page else None
        return {"zh": zh, "en": en, "wiki": wiki, "key": key}
    identifier = (log_weapon or raw_weapon or "").strip() or "未知武器"
    return {"zh": identifier, "en": "", "wiki": None, "key": identifier.casefold()}


def display_name(names, locale):
    key = names["key"]
    if key not in _NAMES:
        return translate(names["zh"], locale=locale) if key == "未知武器" else names["zh"]
    if locale == "zh-CN":
        return names["zh"]
    if locale == "en":
        return names["en"]
    index = _CATALOG["localized_languages"].index(locale)
    return _CATALOG["localized"][key][index]


def localized_wiki(url, locale):
    if not url or locale == "zh-CN":
        return url
    return url.removesuffix("/zh-hans") + ("" if locale == "en" else "/" + locale)


def weapon_option(names, locale):
    label = display_name(names, locale)
    result = {"label": label, "en": names["en"]}
    if names["key"] in _NAMES:
        aliases = [names["zh"], *_CATALOG["localized"][names["key"]]]
        result["aliases"] = [alias for alias in aliases if alias != label]
    return result
