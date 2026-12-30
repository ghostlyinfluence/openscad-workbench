# openscad-workbench (development)

The `wb` command and its library: build / check / view OpenSCAD models for FDM printing.
Python 3.11+, standard library only (no runtime dependencies). Must work on macOS, Windows and Linux:
use pathlib, `encoding="utf-8"` on every text read/write and subprocess, `newline="\n"` when writing,
forward-slash paths (`Workspace.rel`) in anything shown or linked. User is new to git: explain plainly.

## Layout
- `src/openscad_workbench/workspace.py`: Workspace (workbench.toml root, printer.scad, projects/, search path), deps parsing.
- `apps.py`: finding / launching OpenSCAD and Bambu Studio per OS (env OPENSCAD, BAMBU_STUDIO override).
- `build.py`: run OpenSCAD, exports, PNG views, strict check, README gallery.
- `sources.py`: linked workspaces (workspaces.toml in the config dir), git mirrors in the cache dir.
- `viewer.py` + `viewer.html`: `wb view` server (many workspaces, ws= in every API call) and the three.js page.
  The local viewer (127.0.0.1, not --read-only) can edit this computer's workspaces.toml from the page
  (`/api/browse`, POST `/api/workspaces/add|remove`); it refuses requests whose Host isn't localhost
  (DNS rebinding). Servers (--host 0.0.0.0, --read-only) only view, unless WB_EDIT_PASSWORD is set:
  then POST `/api/login` trades it for a key (X-Viewer-Key) and the page can add https git repos only, kept in
  `sources.added_file()`. A server's tokens may only go to the host its own config pairs them with.
- `video.py`: `wb video`. A private server (VideoHandler, one-time key) opens viewer.html with `video=` in the hash in a
  headless browser; the page steps the demo tour at a fixed 1/fps and posts JPEG frames; ffmpeg (or GStreamer) joins them.
- `Containerfile` + `.github/workflows/ci.yml`: server image (OpenSCAD nightly from OBS), smoke-tested in CI, published to ghcr.io from main.
- `scaffold.py` + `templates/`: `wb init`, `wb new`, `wb vscode`. `templates/workspace/README.md`, `CLAUDE.md`
  and `workbench.toml` are string.Template files ($name, $printer).
- `scad/print.scad` (helpers; includes the workspace's printer.scad), `scad/printers/*.scad` (profiles copied
  by `wb init`), `scad/BOSL2/` (vendored .scad files + LICENSE; commit in COMMIT; never edit by hand).

## Checks before committing
1. `python3 -m unittest discover -s tests -v` (the OpenSCAD test runs when a snapshot is installed).
2. A real workspace still builds byte-identical exports: `PYTHONPATH=src python3 -m openscad_workbench -C <ws> build --force`
   then `git -C <ws> status` shows no changed exports.
3. Viewer changes: run `PYTHONPATH=src python3 -m openscad_workbench -C <ws> view --no-open --port 8791` and look.
Push only when the user asks. Commits here are public: author is the GitHub noreply address set in this repo's git config.
