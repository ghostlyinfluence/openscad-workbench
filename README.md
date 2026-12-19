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

then download the development snapshot AppImage from
<https://openscad.org/downloads.html#snapshots> into `~/Applications/` and `chmod +x` it.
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
| `wb view` | 3D viewer at <http://localhost:8765> |
| `wb new "wall hook"` | `projects/wall-hook/` from a template |
| `wb watch FILE` | rebuild on every save |
| `wb views FILE` | iso / front / right / top PNGs into `.cache/views/` |
| `wb gui FILE` | open in the OpenSCAD app with the libraries on its path |
| `wb bambu FILE` | open the print layout in Bambu Studio, each part its own object |
| `wb save -m "message"` | build, commit everything, push |
| `wb index` | refresh the README gallery |
| `wb vscode` | point the VS Code OpenSCAD extension at the libraries (per computer) |
| `wb doctor` | check this computer's setup |

## Writing models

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
- **Demo** (or key P) plays a guided tour: a full spin, front / side / top, a cut through the
  middle, layer by layer (print views), then each part in turn. Click the model or press Space to
  pause and look around; Esc stops. Speed, Loop and Hide panels are in the right panel.
- **Record video** plays the tour once and saves it with titles to your Downloads folder
  (MP4 in Safari and recent Chrome, WebM otherwise). Keep the tab in front while it records.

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
license only). OpenSCAD, Bambu Studio and the tests run on macOS, Windows and Linux; CI runs the tests
on all three.

## License

MIT for the workbench. BOSL2 is BSD 2-Clause; see `src/openscad_workbench/scad/BOSL2/LICENSE`.
