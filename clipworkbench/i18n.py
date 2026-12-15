"""Local language preference and display-only translation for the UI."""
import json
import os
import re
import threading
from pathlib import Path
from tempfile import NamedTemporaryFile

from flask import g, has_request_context, jsonify, request

DEFAULT = "zh-CN"
LANGUAGES = {DEFAULT: "简体中文", "en": "English", "ko": "한국어", "ja": "日本語"}
MESSAGES = {
    code: json.loads((Path(__file__).parent / "locales" / f"{code}.json").read_text("utf-8"))
    for code in LANGUAGES if code != DEFAULT
}
MESSAGES[DEFAULT] = {}


def current():
    return getattr(g, "locale", DEFAULT) if has_request_context() else DEFAULT


def translate(text, *args, locale=None):
    template = MESSAGES[locale or current()].get(text, text)
    return template.format(*args) if args else template


# The worker and older history files use Chinese status strings. Match only
# known formats in message fields, never filenames, titles, notes or payloads.
_DYNAMIC = {
    key: re.compile("(.*?)".join(re.escape(part) for part in re.split(r"\{\d\}", key)), re.S)
    for key in MESSAGES["en"]
    if ("{0}" in key and "。" in key) or key in {
        "正在检查 {0} 的可见区间", "按时间顺序拼接 {0} 段", "定位 Tick {0}",
    }
}


def message(text, locale=None):
    lang = locale or current()
    if not text or lang == DEFAULT:
        return text
    if text in MESSAGES[lang]:
        return translate(text, locale=lang)
    prefix = "FFmpeg 编码失败。 "
    if text.startswith(prefix):
        return translate(prefix, locale=lang) + text[len(prefix):]
    part = re.fullmatch(r"第 (\d+)/(\d+) 段 · (复用 TF2 · )?(.+)", text)
    if part:
        number, count, reused, stage = part.groups()
        return (translate("第 {0}/{1} 段 · ", number, count, locale=lang)
                + translate(reused or "", locale=lang) + message(stage, lang))
    for key, pattern in _DYNAMIC.items():
        match = pattern.fullmatch(text)
        if match:
            return translate(key, *match.groups(), locale=lang)
    return text


class Preference:
    """Keep one preference per installation, independent of the active library."""

    def __init__(self, anchor):
        self.path = anchor.with_name(anchor.name + ".language")
        self.lock = threading.Lock()
        try:
            value = self.path.read_text("ascii").strip()
        except (OSError, UnicodeError):
            value = DEFAULT
        self.value = value if value in LANGUAGES else DEFAULT

    def set(self, code):
        if not isinstance(code, str) or code not in LANGUAGES:
            raise ValueError("无效的语言。")
        with self.lock:
            temp = None
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                with NamedTemporaryFile("w", dir=self.path.parent, encoding="ascii", delete=False) as stream:
                    temp = Path(stream.name)
                    stream.write(code)
                os.replace(temp, self.path)
                self.value = code
            except OSError as exc:
                if temp:
                    temp.unlink(missing_ok=True)
                raise ValueError("无法保存语言设置。") from exc


def register(app, anchor):
    pref = app.extensions["language"] = Preference(anchor)

    @app.before_request
    def select_language():
        # A tab can retain its language until refreshed after a launcher change.
        language = request.headers.get("X-Clip-Language")
        if request.endpoint == "export_clips":
            language = request.args.get("lang")
        g.locale = language if language in LANGUAGES else pref.value

    @app.route("/api/language", methods=["GET", "POST"])
    def language():
        if request.method == "POST":
            data = request.get_json(silent=True)
            pref.set(data.get("language") if isinstance(data, dict) else None)
        return jsonify(language=pref.value, languages=LANGUAGES)

    @app.after_request
    def translate_error(response):
        if response.status_code >= 400 and response.is_json and current() != DEFAULT:
            data = response.get_json()
            if isinstance(data, dict) and isinstance(data.get("error"), str):
                data["error"] = message(data["error"])
                response.set_data(app.json.dumps(data))
        return response
