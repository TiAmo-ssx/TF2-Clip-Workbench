"""Build TF2-Clip-Workbench.exe using a clean Windows x64 Python environment."""
import hashlib
import os
import shutil
import struct
import subprocess
import sys
from importlib.metadata import distribution
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build" / "windows"
DIST = ROOT / "dist"


def notices():
    sections = [(ROOT / name).read_text("utf-8") for name in ("LICENSE", "THIRD_PARTY_NOTICES.txt")]
    sections.append("Python " + sys.version + "\n" + (Path(sys.base_prefix) / "LICENSE.txt").read_text("utf-8"))
    for path in (Path(sys.base_prefix) / "tcl").glob("*/license.terms"):
        sections.append("Tcl/Tk\n" + path.read_text("utf-8"))
    for package in ("flask", "blinker", "click", "itsdangerous", "jinja2", "markupsafe", "werkzeug",
                    "imageio-ffmpeg", "pyinstaller"):
        dist = distribution(package)
        sections.append(f"{package} {dist.version}")
        for file in dist.files or []:
            if ".dist-info" in str(file) and file.name.lower().startswith(("license", "copying")):
                sections.append(file.locate().read_text("utf-8", errors="replace"))
    sections.extend([(ROOT / "assets/components.txt").read_text("utf-8"),
                     (ROOT / "assets/GPL-3.0.txt").read_text("utf-8")])
    (BUILD / "NOTICES.txt").write_text("\n\n".join(sections), encoding="utf-8-sig")


def main():
    if os.name != "nt" or struct.calcsize("P") != 8:
        raise SystemExit("Build on Windows with 64-bit Python.")
    os.chdir(ROOT)
    for key, directory in (("TCL_LIBRARY", "tcl8.6"), ("TK_LIBRARY", "tk8.6")):
        path = Path(sys.base_prefix) / "tcl" / directory
        if path.is_dir():
            os.environ[key] = str(path)
    import tkinter
    tkinter.Tcl()
    BUILD.mkdir(parents=True, exist_ok=True)
    env = os.environ.copy()
    env["RUSTFLAGS"] = (f"--remap-path-prefix={Path.home()}=/build "
                        f"--remap-path-prefix={ROOT}=/source -C strip=symbols")
    subprocess.run(["cargo", "build", "--release", "--locked", "--bins", "--manifest-path",
                    "parser/Cargo.toml"], env=env, check=True)
    bins = BUILD / "bin"
    bins.mkdir(exist_ok=True)
    for name in ("tf2-clip-parser.exe", "tf2-position-replay.exe"):
        shutil.copyfile(ROOT / "parser/target/release" / name, bins / name)
    ffmpeg, = [f for f in distribution("imageio-ffmpeg").files
               if f.name.startswith("ffmpeg-win-x86_64") and f.name.endswith(".exe")]
    shutil.copyfile(ffmpeg.locate(), bins / "ffmpeg.exe")
    notices()
    helpers = [arg for name in ("tf2-clip-parser.exe", "tf2-position-replay.exe", "ffmpeg.exe")
               for arg in ("--add-data", f"{bins / name}:bin")]
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile",
                    "--windowed", "--noupx", "--name", "TF2-Clip-Workbench",
                    "--icon", str(ROOT / "assets/workbench.ico"), "--specpath", str(BUILD),
                    "--workpath", str(BUILD / "work"), "--distpath", str(DIST),
                    "--add-data", f"{ROOT / 'clipworkbench/locales'}:clipworkbench/locales",
                    "--add-data", f"{ROOT / 'clipworkbench/static'}:clipworkbench/static",
                    "--add-data", f"{ROOT / 'clipworkbench/templates'}:clipworkbench/templates",
                    "--add-data", f"{ROOT / 'clipworkbench/weapon_catalog.json'}:clipworkbench",
                    "--add-data", f"{ROOT / 'assets/workbench.ico'}:assets",
                    "--add-data", f"{BUILD / 'NOTICES.txt'}:.",
                    *helpers, "--exclude-module", "imageio_ffmpeg", "--exclude-module", "PIL",
                    str(ROOT / "desktop.py")], check=True)
    exe = DIST / "TF2-Clip-Workbench.exe"
    with exe.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    (DIST / "SHA256SUMS.txt").write_text(f"{digest}  {exe.name}\n", encoding="ascii")
    print(f"{exe}  SHA256 {digest}")


if __name__ == "__main__":
    main()
