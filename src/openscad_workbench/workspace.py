"""Workspaces: a folder of OpenSCAD projects that openscad-workbench builds.

A workspace is any folder with a `workbench.toml` file. Inside it:

    workbench.toml        marks the folder; optional settings (name, projects folder)
    printer.scad          this workspace's printer: bed, line width, fit gaps
    projects/<name>/      one folder per project: <file>.scad, README.md, exports/
    lib/                  optional: your own shared .scad files (on the library path)
    .cache/               build cache (git-ignored)

Models include the workbench's library with
    include <BOSL2/std.scad>
    include <print.scad>
and print.scad reads printer.scad from the workspace.
"""
from __future__ import annotations

import os
import re
import tomllib
from pathlib import Path

CONFIG = "workbench.toml"
PRINTER_FILE = "printer.scad"
EXPORTS = "exports"
KIT_SCAD = Path(__file__).resolve().parent / "scad"  # print.scad, printers/, BOSL2/

PART_RE = re.compile(r'^\s*part\s*=\s*"[^"]*"\s*;\s*//\s*\[([^\]]*)\]', re.M)
ASM_RE = re.compile(r"^\s*show_assembly\s*=", re.M)
BED_RE = re.compile(r"^\s*BED\s*=\s*\[([^\]]*)\]", re.M)
PRINTER_RE = re.compile(r'^\s*PRINTER\s*=\s*"([^"]*)"', re.M)


class WorkspaceError(Exception):
    pass


def read_text(p: Path) -> str:
    return Path(p).read_text(encoding="utf-8", errors="replace")


class Workspace:
    def __init__(self, root):
        self.root = Path(root).resolve()
        cfg = self.root / CONFIG
        try:
            self.config = tomllib.loads(read_text(cfg)) if cfg.exists() else {}
        except tomllib.TOMLDecodeError as e:
            raise WorkspaceError(f"{cfg}: {e}") from None
        self.name = str(self.config.get("name") or self.root.name)
        self.projects = self.root / str(self.config.get("projects", "projects"))
        self.lib = self.root / "lib"
        self.cache = self.root / ".cache"
        self.readme = self.root / "README.md"
        self.printer_file = self.root / PRINTER_FILE

    def __repr__(self):
        return f"Workspace({self.root})"

    # ---- paths
    def rel(self, p) -> str:
        """Path relative to the workspace root, with forward slashes (absolute if outside)."""
        p = Path(p).resolve()
        try:
            return p.relative_to(self.root).as_posix()
        except ValueError:
            return str(p)

    def search_path(self) -> list[Path]:
        """OpenSCAD library path, first match wins: your lib/ (so a workspace can bring its
        own print.scad or BOSL2), the workspace root (printer.scad), then the workbench."""
        paths = [self.lib] if self.lib.is_dir() else []
        return paths + [self.root, KIT_SCAD]

    def scad_env(self, base=None) -> dict:
        env = dict(base if base is not None else os.environ)
        extra = env.get("OPENSCADPATH")
        env["OPENSCADPATH"] = os.pathsep.join([str(p) for p in self.search_path()] + ([extra] if extra else []))
        return env

    # ---- printer
    def printer_text(self) -> str:
        for f in (self.printer_file, self.lib / "print.scad"):
            if f.exists():
                return read_text(f)
        return ""

    def bed_size(self):
        m = BED_RE.search(self.printer_text())
        if not m:
            return None
        try:
            return [float(v) for v in m.group(1).split(",")]
        except ValueError:
            return None

    def printer_name(self) -> str:
        m = PRINTER_RE.search(self.printer_text())
        return m.group(1) if m else "printer"

    # ---- models
    def is_model(self, p: Path) -> bool:
        p = Path(p)
        return (p.suffix == ".scad" and not p.name.startswith("_")
                and EXPORTS not in p.parts and ".cache" not in p.parts)

    def model_files(self, paths=()) -> list[Path]:
        if not paths:
            if not self.projects.is_dir():
                return []
            return sorted(p for p in self.projects.rglob("*.scad") if self.is_model(p))
        files = []
        for raw in paths:
            p = Path(raw).resolve()
            if p.is_dir():
                files += sorted(f for f in p.rglob("*.scad") if self.is_model(f))
            elif p.exists():
                files.append(p)
            else:
                raise WorkspaceError(f"no such file or folder: {raw}")
        return files

    def deps_file(self, src: Path) -> Path:
        d = self.cache / "deps"
        d.mkdir(parents=True, exist_ok=True)
        return d / (self.rel(src).replace("/", "__").replace(":", "_") + ".d")


def parts_of(src: Path) -> list[str]:
    m = PART_RE.search(read_text(src))
    if not m:
        return []
    names = [p.split(":")[0].strip() for p in m.group(1).split(",")]
    return [n for n in names if n and n != "all"]


def has_assembly(src: Path) -> bool:
    return bool(ASM_RE.search(read_text(src)))


def find_workspace(start=None, explicit=None) -> Workspace:
    """The workspace named by -C / WB_WORKSPACE, else the nearest folder at or above
    `start` (default: the current folder) that has a workbench.toml."""
    explicit = explicit or os.environ.get("WB_WORKSPACE")
    if explicit:
        root = Path(explicit).expanduser().resolve()
        if not (root / CONFIG).exists():
            raise WorkspaceError(f"{root} is not a workspace (no {CONFIG}). Run `wb init {root}` first.")
        return Workspace(root)
    here = Path(start or Path.cwd()).resolve()
    if here.is_file():
        here = here.parent
    for d in [here, *here.parents]:
        if (d / CONFIG).exists():
            return Workspace(d)
    raise WorkspaceError(
        f"no {CONFIG} in {here} or any folder above it.\n"
        "  cd into a workspace, pass -C PATH, or make one with `wb init`.")


# ---------------------------------------------------------------- dependency tracking

def read_deps(path: Path):
    """Parse a make-style deps file written by `openscad -d`. Returns a list of Paths,
    or None if there is no usable file."""
    path = Path(path)
    if not path.exists():
        return None
    text = read_text(path).replace("\\\r\n", " ").replace("\\\n", " ")
    # The target ("out.stl:") comes first; its spaces are not always escaped and on
    # Windows it contains a drive colon, so cut at the first colon followed by whitespace.
    m = re.search(r":\s", text)
    if not m:
        return None
    tokens = [t.replace("\\ ", " ") for t in re.split(r"(?<!\\)\s+", text[m.end():]) if t]
    return [Path(t) for t in tokens]


def up_to_date(src: Path, outputs, deps_path: Path) -> bool:
    deps = read_deps(deps_path)
    if not deps or not all(Path(o).exists() for o in outputs):
        return False
    oldest_out = min(Path(o).stat().st_mtime for o in outputs)
    for d in deps + [Path(src)]:
        if not d.exists() or d.stat().st_mtime > oldest_out:
            return False
    return True
