import argparse
import sys
import threading
import webbrowser
from pathlib import Path
from subprocess import TimeoutExpired
from urllib.error import URLError
from urllib.request import urlopen

from werkzeug.serving import make_server

from clipworkbench import i18n, library, storage
from clipworkbench.web import create_app


def main():
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument("--db", type=Path, default=library.DEMO_DIR / "workbench.sqlite3")
    options.add_argument("--lang", choices=i18n.LANGUAGES)
    settings, _ = options.parse_known_args()
    preference = i18n.Preference(settings.db)
    language = settings.lang or preference.value

    def t(key, *values):
        return i18n.translate(key, *values, locale=language)

    parser = argparse.ArgumentParser(description=t("TF2 剪辑台"), parents=[options])
    commands = parser.add_subparsers(dest="command")
    serve = commands.add_parser("serve")
    serve.add_argument("--port", type=int, default=8767)
    serve.add_argument("--no-browser", action="store_true")
    migrate = commands.add_parser("migrate", help=t("只读迁移 TF2 Demo Analyzer 历史库"))
    migrate.add_argument("database", type=Path)
    ingest = commands.add_parser("import", help=t("索引 DEM 文件或目录"))
    ingest.add_argument("paths", type=Path, nargs="+")
    args = parser.parse_args()
    if args.lang:
        preference.set(args.lang)
    if args.command in ("migrate", "import"):
        args.db = storage.Storage(args.db).db
    if args.command == "migrate":
        print(t("已迁移 {0} 份录像。", library.import_legacy(args.db, args.database)))
        return
    if args.command == "import":
        failed = 0
        for path in args.paths:
            files = sorted(file for file in path.iterdir() if file.suffix.lower() == ".dem") if path.is_dir() else [path]
            for demo in files:
                try:
                    number = library.import_demo(args.db, demo)
                    print(f"#{number} {demo.name}", flush=True)
                except (OSError, ValueError, TimeoutExpired) as error:
                    failed += 1
                    print(i18n.message(str(error), language), file=sys.stderr)
        sys.exit(int(failed > 0))
    port = getattr(args, "port", 8767)
    if port and not getattr(args, "no_browser", False):
        url = f"http://127.0.0.1:{port}/"
        try:
            with urlopen(url + "api/health", timeout=0.5) as response:
                already_running = response.read(128) == library.library_identity(args.db).encode()
        except (URLError, OSError):
            already_running = False
        if already_running:
            print(t("TF2 剪辑台"), "·", url, flush=True)
            webbrowser.open(url)
            return
    with make_server("127.0.0.1", port, create_app(args.db), threaded=True) as server:
        url = f"http://127.0.0.1:{server.server_port}/"
        print(t("TF2 剪辑台"), "·", url, flush=True)
        if not getattr(args, "no_browser", False):
            threading.Timer(0.25, webbrowser.open, (url,)).start()
        server.serve_forever()


if __name__ == "__main__":
    main()
