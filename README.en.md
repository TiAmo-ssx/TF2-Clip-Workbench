[简体中文](README.md) · [English](README.en.md) · [한국어](README.ko.md) · [日本語](README.ja.md)

# TF2 Clip Workbench

Find a moment in a Team Fortress 2 demo by player, time, class or kill type. Check it on the timeline, trim the clip and queue multiple MP4 recordings.

**[Download the Windows x64 EXE](https://github.com/TiAmo-ssx/TF2-Clip-Workbench/releases/latest/download/TF2-Clip-Workbench.exe)** · [Release notes and checksums](https://github.com/TiAmo-ssx/TF2-Clip-Workbench/releases/latest) · [Seek benchmarks in Chinese](docs/tick-seeking.md)

![English interface with sample data, two selected clips and editable in and out points](docs/workbench.en.png)

## Switch languages

Open the **简体中文** menu at the top right and choose **English**. You can also choose 한국어 or 日本語. Changing language on the page keeps the current filters, selections and edits to in and out points. If you use the launcher menu, refresh any open tabs. Your choice is saved locally in `workbench.sqlite3.language` and applies across libraries and restarts.

The interface, weapon names, classes, render status and CSV exports follow this setting. Player names, notes, presets, filenames and raw event IDs stay as entered. The browser and Windows control the language of native file pickers.

## First recording

1. Run `TF2-Clip-Workbench.exe` on Windows 10 or 11 x64. Keep the launcher open while using the browser interface. The EXE includes the parsers and FFmpeg. You can search, save clips and export CSV with TF2 closed.
2. Click **Import**. Choose a trusted `.dem` from `tf/demos` or paste the full path to a file or folder. Uploading from the browser keeps a copy. A path import indexes the original in place.
3. Open **Find clips**. Pick a player by nickname, in-demo number like `#202` or Steam ID. **All demos** uses Steam ID across recordings and supports aliases. Enter a time like `06:30.250`, seconds or a tick range. Try **Highlights** or **3 kills in 8s**.
4. Click a timeline marker and adjust the in and out ticks. **Save clip** adds it to **Saved clips**, where you can edit notes, mark recordings and export a filtered CSV.
5. For gameplay video, sign in to Steam and install TF2 and the matching map. Select results across pages, click **Batch render MP4** and check the camera. Start with 1080p at 60 FPS. Open **Renders** to track progress, preview or download.

To upgrade, close the previous launcher and replace the EXE. The local library is reused. The EXE is unsigned. Compare `Get-FileHash .\TF2-Clip-Workbench.exe -Algorithm SHA256` with `SHA256SUMS.txt` for the same release. The source archive contains no EXE.

## Search and replay

- **Highlights** covers Soldier rocket airshots, Sniper airshots, Pyro rocket deflections, bow kills, bow headshots and stickybomb kills. A bow headshot counts once. Reparse older indexes in **Demos** to add airborne data where available. Missing evidence stays unknown.
- Search weapons by Chinese, English, Korean or Japanese name, item number or event ID. Details link to the [TF2 Wiki](https://wiki.teamfortress.com/wiki/Weapons). A rapid streak uses matching kills within one life. The one-life count uses the full recorded life, even when time filters hide some kills. A partial life gives a lower bound.
- In **Demos** you can check paths, relink originals, reparse selected demos or find a demo from a kill tick or an estimated in point. Removing an index keeps the original file. Remove related saved clips first. To migrate TF2 Demo Analyzer, select its `tf_demo.db` in the import dialog. Identical demos are deduplicated by SHA-256.
- **TF2 replay** opens at the in point or a tick you enter. Forward jumps are faster with the same demo and camera. To seek manually press `Shift+F2`, choose **Load**, wait for playback, then paste the tick into **Goto**. If paused, press **Resume** or run `demo_resume`. After `Completed demo`, load the file again.

## Rendering and video management

- A running TF2 window is reused from the main menu or a local replay. The current replay is replaced. Stay out of matches and leave the window visible at its current resolution. The output keeps its aspect ratio with bars if needed. Run both apps with the same privileges.
- If closed, TF2 starts with `-noip -insecure` for local playback. Background capture and the 90-second standby option apply only to instances launched by Workbench. Disable background capture if the driver gives a blank image. Workbench uses the current Steam session and stores no password. Set offline mode in Steam if needed.
- Each batch accepts up to 100 clips. Overlapping intervals from the same demo and camera are recorded once and joined chronologically. You can also request a compilation across groups. A failed or cancelled group skips the compilation and leaves finished videos available. Separate submissions are independent.
- Kill clips follow the killer by default. Personal demos may lack other players’ hands, distant objects or camera data. Workbench shortens padding to visible frames and stops if a kill cannot be shown. Try the original camera, the player’s own demo or a complete SourceTV recording. Hiding the HUD also hides the kill feed.
- Choose 720p, 1080p or 1440p at 30, 60 or 120 FPS. Source Recorder and FFmpeg generate H.264 MP4 with optional AAC. Leave free space on the game and output drives. Experimental fast seeking applies to jumps of at least five seconds. Disable it if audio or video is affected.
- Search **Renders** by title, source, notes or tick. The queue shows estimated frame progress and timing. Rename updates the local MP4 and may require relinking in an editor. Deletion permanently removes that MP4 and its record. Original demos, saved clips and downloaded copies remain. Finished records survive a restart. Resubmit unfinished jobs.

## Local storage

The web app runs on the loopback address. **Storage** sets the library and video folders separately. The EXE defaults to `%LOCALAPPDATA%\TF2-Clip-Workbench` and the source version to `data`. The default video subfolder is `renders\workbench`. Override the base with `CLIP_WORKBENCH_DATA`. Path settings stay in `workbench.sqlite3.paths.json` in the base folder.

Copying the library keeps the old one and includes indexes, saved clips, presets and uploaded demos. Uncheck copy to open an existing folder containing `workbench.sqlite3`. An empty folder starts a new library. Save edits before switching and refresh other tabs. Wait for the queue to finish first. A video folder change affects future output. Older videos stay manageable in place. Keep matching JSON records with any MP4s you move.

## Build and test

Use Python 3.11+ and Rust 1.91+ from the repository root. `--lang` accepts `zh-CN`, `en`, `ko` or `ja`. Set `TF2_GAME_DIR` to the `tf` folder if detection fails. `CLIP_WORKBENCH_PARSER` and `TF2_FFMPEG` override the bundled tools.

```powershell
New-Item -ItemType Directory -Force -Path bin
cargo build --locked --release --bins --manifest-path parser/Cargo.toml
Copy-Item parser/target/release/tf2-clip-parser.exe bin/
Copy-Item parser/target/release/tf2-position-replay.exe bin/
python -m pip install -r requirements.txt
python -m unittest discover -s tests
python run.py --lang en serve
```

For a Windows x64 single-file build, install Python 3.13 with Tcl/Tk, Rust MSVC and Visual Studio C++ Build Tools. Output goes to `dist`. The build excludes local data.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-build.txt
.\.venv\Scripts\python.exe build_windows.py
```

## Credits

[MIT license](LICENSE) · [Third-party notices](THIRD_PARTY_NOTICES.txt) · [Bundled components and FFmpeg GPLv3 sources](assets/components.txt). Independent of Valve. Thanks to [TF2 Demo Analyzer](https://github.com/TiAmo-ssx/TF2-Demo-Analyzer), [tf-demo-parser](https://crates.io/crates/tf-demo-parser) and [Official TF2 Wiki contributors](https://wiki.teamfortress.com/wiki/Help:Recording_demos).
