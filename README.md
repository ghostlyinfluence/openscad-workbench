# openscad-workbench

Build, check and look at OpenSCAD models for FDM printing, on macOS, Windows and Linux.

- **`wb` command**: exports STL + preview PNGs for every changed model, strict checks
  (warnings, errors and parts too big for the bed fail), watch-on-save, new-project templates,
  and one-step hand-off to the OpenSCAD app or Bambu Studio.
- **Printer profiles**: each models folder says which printer it is for (`printer.scad`):
  bed size, line width, layer height, and the fit gaps you measured with the calibration print.
  Profiles for the Bambu Lab P1S, X1 Carbon, P1P, A1 and A1 mini, plus a generic one.
- **`print.scad` helpers**: `walls(n)`, `layers(n)`, `fit("slide")`, `SOLID_WALL`, and metric
  screw / heat-set insert / nut cutters, all sized from your printer.
- **BOSL2 bundled**: no submodules or separate downloads.
- **3D viewer** in the browser: spin, slice, measure, show and hide parts, assembled views,
  a demo tour that can be recorded to video, live updates when you save.
- **Several workspaces in one viewer**: your folders and other people's git repos side by side,
  each rendered with its own printer settings; git repos pull themselves every few minutes.
- **Server image** for a home server: the viewer in a container, pulling your repos.

Your models live in their own folder or git repo (a *workspace*); the workbench is installed once
per computer and works with any number of them.

## Install

You need three things: [uv](https://docs.astral.sh/uv/) (installs the `wb` command), a
**development snapshot** of OpenSCAD (the 2021 release is too old: no Manifold, no `--summary`),
and git.

**macOS**

```bash
brew install uv git
brew install --cask openscad@snapshot
```

**Windows** (PowerShell)

```powershell
winget install --id=astral-sh.uv -e
winget install --id=Git.Git -e
```

then run the Windows development snapshot installer from
<https://openscad.org/downloads.html#snapshots>.

**Linux**

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

then install OpenSCAD's development snapshot from <https://openscad.org/downloads.html#snapshots>:
either the `openscad-nightly` package (Debian, Ubuntu, Fedora and others have repositories there)
or the AppImage, saved into `~/Applications/` and made executable with `chmod +x`.
Install git with your package manager.

**Then, on every system**

```bash
uv tool install git+https://github.com/ghostlyinfluence/openscad-workbench
uv tool update-shell   # once, so new terminals find `wb`
wb doctor              # shows which OpenSCAD and Bambu Studio it found
```

Update later with `uv tool upgrade openscad-workbench`.
If OpenSCAD or Bambu Studio live somewhere unusual, set `OPENSCAD` or `BAMBU_STUDIO` to the full path.

## Start a workspace

```bash
wb printers                                   # list printer profiles
wb init my-models --printer bambu-x1c         # new folder, or an existing one
cd my-models
wb build                                      # builds the calibration starter project
```

`wb init` creates:

```
workbench.toml            marks the folder as a workspace (name, projects folder)
printer.scad              your printer: edit CLEAR / PRESS after the calibration print
projects/calibration-fit/ peg + plate to measure your fit gaps
README.md                 with a project gallery that `wb build` keeps current
CLAUDE.md                 conventions for Claude Code
.vscode/, .claude/        editor tasks and the viewer launcher
```

Print `projects/calibration-fit`, push the peg into each hole, and put the gaps you find into
`printer.scad` (`CLEAR` = slides freely, `PRESS` = presses in and holds). Every model sized with
`fit()` then matches your printer and filament.

Make it a git repo to share it: `git init`, commit, push to GitHub. Someone else with the workbench
installed can clone it and run `wb build` or `wb view` straight away; models render with the
workspace's own `printer.scad`.

## Commands

Run them anywhere inside a workspace (or pass `-C PATH`). `FILE` is a `.scad` file or a project
folder; leaving it out means every project.

| Command | What it does |
|---|---|
| `wb build [FILE]` | export STL + PNG of changed models into `projects/*/exports/`; `--force` rebuilds, `--format 3mf` |
| `wb check [FILE]` | strict: warnings, errors or parts too big for the bed fail |
| `wb view` | 3D viewer at <http://localhost:8765>: this workspace plus the linked ones |
| `wb link PATH\|GIT_URL` | add a folder or git repo to the viewer (see [Several workspaces](#several-workspaces)) |
| `wb links` / `wb unlink NAME` | list / remove linked workspaces |
| `wb sync [NAME]` | download the latest version of linked git workspaces now |
| `wb new "wall hook"` | `projects/wall-hook/` from a template |
| `wb watch FILE` | rebuild on every save |
| `wb views FILE` | iso / front / right / top PNGs into `.cache/views/` |
| `wb video FILE` | the viewer's demo tour as an MP4 to share (see [3D viewer](#3d-viewer)) |
| `wb gui FILE` | open in the OpenSCAD app with the libraries on its path |
| `wb bambu FILE` | open the print layout in Bambu Studio, each part its own object |
| `wb save -m "message"` | build, commit everything, push |
| `wb index` | refresh the README gallery |
| `wb vscode` | point the VS Code OpenSCAD extension at the libraries (per computer) |
| `wb doctor` | check this computer's setup |

`-C NAME` also takes a linked workspace's name, so `wb -C friend bambu projects/stand/stand.scad`
sends a friend's model to your Bambu Studio.

## Several workspaces

Link folders and git repos once per computer; `wb view` then shows them all, grouped in the
left column, each with its own printer and bed.

The easy way is in the viewer: **+ Add workspace** (bottom left) picks a folder on this
computer (workspaces show in green) or takes a git URL, and the **✕** on a workspace's name
takes it off the list. A removed folder stays where it is; a removed repo only loses its
downloaded copy. Or from the command line:

```bash
wb link ~/Documents/other-models                               # a folder on this computer
wb link https://github.com/friend/x1c-models                   # someone else's repo
wb link git@github.com:me/private-models.git --name private    # private repos use your git login
wb links
```

- Git workspaces are downloaded into a cache folder and pulled again every 5 minutes while the
  viewer runs (`wb view --refresh MIN`), or right away with the **Sync** button or `wb sync`.
  Those copies are read-only mirrors: change the models in the repo, not there.
- Options: `--branch`, `--subdir` (the workspace is a folder inside the repo), `--name`.
- `wb view --only` shows just the workspace you are in; `wb view PATH_OR_URL` adds one for this
  run without linking it.
- Either way the list is saved on this computer only, never in a repo: it lives in
  `workspaces.toml` in your config folder (`~/.config/openscad-workbench/`, or `%APPDATA%\openscad-workbench\` on Windows), and the downloads in `~/.cache/openscad-workbench/`
  (`%LOCALAPPDATA%\openscad-workbench\cache\`). `WB_CONFIG_DIR` and `WB_CACHE_DIR` move them.

## Server (container)

`ghcr.io/ghostlyinfluence/openscad-workbench` runs the viewer on a home server: it pulls the
git repos you list, renders with a bundled OpenSCAD development snapshot, and serves port 8765
read-only (no buttons that open apps). There is no login for looking: keep it on your own
network or VPN.

```toml
# workspaces.toml
[[workspace]]
name = "my-models"
git = "https://github.com/me/my-models.git"
token_env = "GITHUB_TOKEN"      # private repo: read the token from this environment variable

[[workspace]]
name = "friend"
git = "https://github.com/friend/x1c-models.git"
```

```bash
podman run -d --name openscad-workbench -p 8765:8765 \
  -v ./workspaces.toml:/config/workspaces.toml:ro,Z \
  -v wb-data:/data:Z \
  -e GITHUB_TOKEN=github_pat_... \
  -e WB_EDIT_PASSWORD=... \
  ghcr.io/ghostlyinfluence/openscad-workbench:latest
```

For a private repo, make a fine-grained GitHub token with read-only *Contents* access to just
that repo. Folders can be mounted too (`-v /srv/models:/models:ro` and `path = "/models"`).
`/api/health` answers 200 when OpenSCAD works. A new image is published on every push to `main`.

**Adding repos from the page.** Set `WB_EDIT_PASSWORD` (8 characters or more) and the page gets
**+ Add workspace** there too: it asks for the password once per browser, then takes git
addresses (`https://` only, no folders). Without the variable, the list can't be changed from
the page. What you add is kept in the data volume (`/data/added-workspaces.toml`), apart from
your `workspaces.toml`, and only those get a **✕**. A private repo can use a token from your
`workspaces.toml`, for the same host only. Over plain `http://` the password crosses your
network unencrypted, so don't reuse one that matters.

`wb view --host 0.0.0.0` does the same without a container: the viewer is reachable from other
devices, with the app buttons turned off, and `WB_EDIT_PASSWORD` works the same way.

```openscad
include <BOSL2/std.scad>
include <print.scad>

part = "all"; // [all, body, lid]
show_assembly = false;

if (part == "all" || part == "body") body();
if (part == "all" || part == "lid")  right(part == "all" ? 70 : 0) lid();
```

- `part = "all"; // [all, body, lid]` makes `wb build` export one STL per part, and the viewer
  list each part. "all" is the print layout.
- `show_assembly = false;` adds an **Assembly** view to the viewer: when true, draw the parts in
  place with `color()`.
- From `print.scad`: `walls(n)`, `layers(n)`, `to_layer(h)`, `SOLID_WALL`, `MIN_WALL`,
  `fit("press" | "slide" | "loose")`, `screw_hole(size, depth, head)`, `insert_hole(size)`,
  `nut_trap(size)`, `hw("M3")`, `EPS`. Cutters drill down from z = 0.
- BOSL2 docs: <https://github.com/BelfrySCAD/BOSL2/wiki>

The library path is, first match wins: the workspace's `lib/` (your own shared files; a
`lib/print.scad` or `lib/BOSL2/` there replaces the workbench's copy), the workspace folder
(`printer.scad`), then the workbench. Plain `openscad` doesn't know this path: use `wb gui`, or
`wb-openscad` in place of `openscad`.

## 3D viewer

`wb view` opens <http://localhost:8765> (keep the terminal open; Ctrl-C stops it).
Pick a project on the left, then a view: **Assembly** (if the model has `show_assembly`),
**Print layout**, or one part.

- Drag to rotate, right-drag to pan, scroll to zoom. Fit / Iso / Front / Top / Right, or keys F and 1–4.
- **Slice X / Y / Z** cuts the model away along an axis; drag the slider to move the cut. Cut faces show darker.
- **Measure**: click two points; it snaps to corners and shows the distance and ΔX / ΔY / ΔZ.
- **Parts** panel: click to hide or show, double-click to show only that part.
- **Bed** shows your printer's plate under print views; the status line says whether it fits.
- Save the `.scad` file in any editor and the view updates in about a second, keeping your camera.
- OpenSCAD errors and warnings appear at the bottom; the last good version stays on screen.
- **Open in** sends the model to the OpenSCAD app or Bambu Studio.
- **Demo** (or key P) plays a guided tour: an assembly put together piece by piece, a full spin, front / side / top, a cut through the
  middle, layer by layer (print views), then each part in turn. Click the model or press Space to
  pause and look around; Esc stops. Speed, Loop and Hide panels are in the right panel.
- **Record video** plays the tour once and saves it with titles to your Downloads folder
  (MP4 in Safari and recent Chrome, WebM otherwise). Keep the tab in front while it records.
- `wb video FILE` makes the same video from the terminal, as an MP4 in `.cache/videos/`. It draws one frame at
  a time in a hidden browser, so it stays smooth on a slow computer (without a graphics card a
  one-minute video can take half an hour; `--fps 15` or a smaller `--size` is quicker). `--view`, `--size 1080x1920`, `--fps` and `-o FILE` change what it makes. It needs
  Chrome, Chromium, Edge or Firefox (`WB_BROWSER` picks one) and [ffmpeg](https://ffmpeg.org) (`FFMPEG`).

With several workspaces, the left column groups projects by workspace (click a name to fold it)
and shows its printer, or when a git workspace was last pulled. **Sync** pulls them now.

`wb view --host 0.0.0.0` makes it reachable from other devices on your network; the buttons that
open apps on the computer are then turned off (`--read-only` turns them off anywhere). There is no
login, so keep it on networks you trust.

The page loads three.js from jsDelivr, so it needs an internet connection.

## Editors

- **VS Code**: install the recommended OpenSCAD extension, run `wb vscode` once per computer.
  Cmd/Ctrl+Shift+B builds the current file; *Terminal > Run Task* has the viewer, watch,
  Bambu Studio, GUI and check. Errors land in the Problems panel.
- **Claude Code**: the workspace's `CLAUDE.md` describes the workflow, and `.claude/launch.json`
  lets Claude start the viewer to check models.

## Developing the workbench

```bash
git clone https://github.com/ghostlyinfluence/openscad-workbench
cd openscad-workbench
python -m unittest discover -s tests -v                       # tests (some need OpenSCAD)
PYTHONPATH=src python -m openscad_workbench -C ../my-models build   # run without installing
uv tool install --force --editable .                          # `wb` runs this checkout
```

Bundled BOSL2 is the commit in `src/openscad_workbench/scad/BOSL2/COMMIT` (its `.scad` files and
license only). CI installs an OpenSCAD development snapshot on macOS, Windows and Linux and runs the
tests and a real build on each, then builds the container, checks it renders a folder and a git
workspace, and (on `main`) publishes it to ghcr.io.

## License

MIT for the workbench. BOSL2 is BSD 2-Clause; see `src/openscad_workbench/scad/BOSL2/LICENSE`.
