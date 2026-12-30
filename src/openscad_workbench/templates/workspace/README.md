# $name

OpenSCAD models for a $printer, built with
[openscad-workbench](https://github.com/ghostlyinfluence/openscad-workbench).

<!-- projects:start -->
<!-- projects:end -->

## Everyday use

Run these anywhere inside this folder. `FILE` is a `.scad` file or a project folder;
leaving it out means every project.

| Command | What it does |
|---|---|
| `wb build` | export STL + preview PNG of changed models into `projects/*/exports/` |
| `wb build --force FILE` | rebuild even if nothing changed |
| `wb view` | 3D viewer in the browser: spin, slice, measure, demo tour; updates when you save |
| `wb video FILE` | the viewer's demo tour as an MP4 to share (needs ffmpeg) |
| `wb link GIT_URL` | also show a friend's models repo (or another folder) in the viewer |
| `wb check` | strict: warnings, errors or parts too big for the bed fail |
| `wb new "wall hook"` | new project folder from the template |
| `wb watch FILE` | rebuild on every save |
| `wb gui FILE` | open in the OpenSCAD app with the libraries on its path |
| `wb bambu FILE` | open the print layout in Bambu Studio |
| `wb save -m "what changed"` | build, commit everything, push |
| `wb doctor` | check this computer's setup |

## Printer

`printer.scad` describes the $printer these models are made for: bed size, line width,
and the fit gaps (`CLEAR`, `PRESS`) measured with `projects/calibration-fit`.
Models get it through `include <print.scad>`.

## New computer

1. Install [uv](https://docs.astral.sh/uv/), a development snapshot of OpenSCAD, and git.
2. `uv tool install git+https://github.com/ghostlyinfluence/openscad-workbench`
3. Clone this repo, `cd` into it, then `wb doctor` and `wb vscode`.
