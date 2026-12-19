"""Making things: new workspaces (`wb init`), new projects (`wb new`) and per-machine
editor settings (`wb vscode`)."""
from __future__ import annotations

import json
import os
import re
import shutil
import string
from pathlib import Path

from .workspace import CONFIG, KIT_SCAD, PRINTER_FILE, PRINTER_RE, Workspace, read_text

TEMPLATES = Path(__file__).resolve().parent / "templates"
PRINTERS = KIT_SCAD / "printers"

# template file -> where it goes in the workspace; True = fill in $name / $printer
WORKSPACE_FILES = {
    "workbench.toml": (CONFIG, True),
    "README.md": ("README.md", True),
    "CLAUDE.md": ("CLAUDE.md", True),
    "gitignore": (".gitignore", False),
    "gitattributes": (".gitattributes", False),
    "vscode-tasks.json": (".vscode/tasks.json", False),
    "vscode-extensions.json": (".vscode/extensions.json", False),
    "claude-launch.json": (".claude/launch.json", False),
}

MODEL_TEMPLATE = """\
// {name}.scad
include <BOSL2/std.scad>
include <print.scad>

/* [Size] */
size = [40, 30, 10];

// More than one part? Add a selector and gate each part on it:
//   part = "all"; // [all, body, lid]
//   if (part == "all" || part == "body") body();
// and a `show_assembly = false;` switch that draws the parts assembled, for the viewer.

cuboid(size, rounding = 2, edges = "Z", anchor = BOT);
"""

README_TEMPLATE = """\
# {title}

One line on what this is and what it fits.

- Filament:
- Printed:
- Notes:
"""


def printer_profiles() -> dict[str, str]:
    """profile id -> printer name, e.g. {"bambu-x1c": "Bambu Lab X1 Carbon"}."""
    out = {}
    for f in sorted(PRINTERS.glob("*.scad")):
        m = PRINTER_RE.search(read_text(f))
        out[f.stem] = m.group(1) if m else f.stem
    return out


def _write(path: Path, text: str, created: list, kept: list, root: Path):
    rel = path.relative_to(root).as_posix()
    if path.exists():
        kept.append(rel)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    created.append(rel)


def init_workspace(target: Path, printer: str, name: str | None = None, starter: bool = True):
    """Create the workspace files that don't exist yet. Returns (created, kept)."""
    root = Path(target).resolve()
    profiles = printer_profiles()
    if printer not in profiles:
        raise ValueError(f"unknown printer {printer!r}; choose one of: {', '.join(profiles)}")
    root.mkdir(parents=True, exist_ok=True)
    values = {"name": name or root.name, "printer": profiles[printer]}
    created, kept = [], []
    for tmpl, (dest, fill) in WORKSPACE_FILES.items():
        text = read_text(TEMPLATES / "workspace" / tmpl)
        if fill:
            text = string.Template(text).safe_substitute(values)
        _write(root / dest, text, created, kept, root)
    _write(root / PRINTER_FILE, read_text(PRINTERS / f"{printer}.scad"), created, kept, root)
    (root / "projects").mkdir(exist_ok=True)
    if starter:
        for proj in (TEMPLATES / "starter").iterdir():
            if proj.is_dir():
                for f in proj.iterdir():
                    _write(root / "projects" / proj.name / f.name, read_text(f), created, kept, root)
    return created, kept


def new_project(ws: Workspace, name: str) -> Path:
    slug = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")
    if not slug:
        raise ValueError("give the project a name with letters or digits")
    proj = ws.projects / slug
    if proj.exists():
        raise FileExistsError(f"{ws.rel(proj)} already exists")
    proj.mkdir(parents=True)
    stem = slug.replace("-", "_")
    src = proj / f"{stem}.scad"
    src.write_text(MODEL_TEMPLATE.format(name=stem), encoding="utf-8", newline="\n")
    (proj / "README.md").write_text(README_TEMPLATE.format(title=name), encoding="utf-8", newline="\n")
    return src


def write_vscode_settings(ws: Workspace) -> Path:
    """Point the VS Code OpenSCAD extension at the library path and at `wb-openscad`
    (OpenSCAD with that path set). The paths are per machine, so the file is git-ignored."""
    path = ws.root / ".vscode" / "settings.json"
    path.parent.mkdir(exist_ok=True)
    try:
        settings = json.loads(read_text(path)) if path.exists() else {}
    except json.JSONDecodeError:
        settings = {}
    launcher = shutil.which("wb-openscad")
    settings["scad-lsp.searchPaths"] = os.pathsep.join(str(p) for p in ws.search_path())
    if launcher:
        settings["scad-lsp.launchPath"] = launcher
    path.write_text(json.dumps(settings, indent=2) + "\n", encoding="utf-8", newline="\n")
    return path
