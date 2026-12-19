"""The `wb` command.

  wb init [DIR] --printer bambu-x1c   make DIR a workspace (printer.scad, projects/, editor setup)
  wb new NAME                         projects/NAME/ with a model and README
  wb build [paths] [--force]          export STL + PNG into each project's exports/ (changed files only)
  wb views [paths]                    iso/front/right/top PNGs into .cache/views/ (for inspection)
  wb check [paths]                    strict: warnings, errors or parts too big for the bed fail
  wb watch FILE                       rebuild on every save
  wb view                             3D viewer in the browser, live on save
  wb gui FILE                         open in the OpenSCAD app with the libraries on its path
  wb bambu FILE                       open the print layout in Bambu Studio (one 3MF)
  wb save -m MESSAGE                  build, commit everything, push
  wb index                            refresh the project gallery in README.md
  wb vscode                           point the VS Code OpenSCAD extension at the libraries
  wb printers                         list the printer profiles `wb init` knows
  wb doctor                           check this computer's setup

Paths can be .scad files or project folders; none means every project.
Run inside a workspace (a folder with workbench.toml, or below it), or pass -C PATH.
"""
from __future__ import annotations

import argparse
import os
import platform
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import __version__, apps, build, scaffold
from .build import C_DIM, C_GRN, C_OFF, C_RED, C_YEL
from .workspace import KIT_SCAD, WorkspaceError, find_workspace, read_deps


def _ws(args, files=()):
    """The workspace for this command: -C, else where we are, else where the first file is."""
    try:
        return find_workspace(explicit=args.workspace)
    except WorkspaceError:
        if not args.workspace and files:
            return find_workspace(start=Path(files[0]).resolve())
        raise


# ---------------------------------------------------------------- commands

def cmd_init(args):
    created, kept = scaffold.init_workspace(Path(args.dir), args.printer, args.name, starter=not args.no_starter)
    root = Path(args.dir).resolve()
    for f in created:
        print(f"{C_GRN}created{C_OFF} {f}")
    for f in kept:
        print(f"{C_DIM}kept    {f} (already there){C_OFF}")
    ws = find_workspace(explicit=str(root))
    scaffold.write_vscode_settings(ws)
    print(f"\nWorkspace ready in {root}")
    print("Next: print projects/calibration-fit, put the measured gaps in printer.scad, then `wb build`.")
    problem = apps.openscad_problem()
    if problem:
        print(f"\n{C_YEL}{problem}{C_OFF}")
    return 0


def cmd_printers(args):
    for pid, name in scaffold.printer_profiles().items():
        print(f"{pid:<16} {name}")
    return 0


def cmd_new(args):
    ws = _ws(args)
    src = scaffold.new_project(ws, args.name)
    print(f"created {ws.rel(src)} and README.md")
    return 0


def cmd_build(args):
    ws = _ws(args, args.files)
    failed = sum(build.build_file(ws, f, args.format, args.force) for f in ws.model_files(args.files))
    if not args.files:
        build.update_index(ws, quiet=True)
    return 1 if failed else 0


def cmd_views(args):
    ws = _ws(args, args.files)
    return 1 if build.views(ws, ws.model_files(args.files), args.size, args.axes) else 0


def cmd_check(args):
    ws = _ws(args, args.files)
    return 1 if build.check(ws, ws.model_files(args.files)) else 0


def cmd_index(args):
    build.update_index(_ws(args))
    return 0


def cmd_watch(args):
    ws = _ws(args, [args.file])
    src = Path(args.file).resolve()
    deps = ws.deps_file(src)

    def snapshot():
        files = set((read_deps(deps) or []) + [src])
        return {p: p.stat().st_mtime for p in files if p.exists()}

    print(f"watching {ws.rel(src)} and everything it includes  (Ctrl-C to stop)")
    last = None
    while True:
        snap = snapshot()
        if snap != last:
            if last is not None:
                print(f"\n{C_DIM}{time.strftime('%H:%M:%S')} change detected{C_OFF}")
            build.build_file(ws, src, args.format, force=True)
            last = snapshot()  # deps may have changed with the rebuild
        time.sleep(0.5)


def cmd_view(args):
    from .viewer import serve
    return serve(_ws(args), port=args.port, host=args.host, open_browser=not args.no_open,
                 read_only=args.read_only)


def cmd_gui(args):
    ws = _ws(args, [args.file])
    apps.open_in_openscad(Path(args.file).resolve(), ws.scad_env())
    return 0


def cmd_bambu(args):
    ws = _ws(args, [args.file])
    ok, out = build.export_print_layout_3mf(ws, Path(args.file).resolve())
    if not ok:
        print(f"{C_RED}not opening Bambu Studio{C_OFF}")
        return 1
    apps.open_in_bambu(out)
    print(f"opened {out.name} in Bambu Studio")
    return 0


def cmd_vscode(args):
    ws = _ws(args)
    path = scaffold.write_vscode_settings(ws)
    print(f"wrote {ws.rel(path)}")
    return 0


def cmd_save(args):
    ws = _ws(args)
    failed = sum(build.build_file(ws, f) for f in ws.model_files())
    build.update_index(ws, quiet=True)
    if failed:
        print(f"{C_RED}build failed: not saving{C_OFF}")
        return 1

    def git(*a, **kw):
        return subprocess.run(["git", *a], cwd=ws.root, **kw)

    git("add", "-A", check=True)
    if git("diff", "--cached", "--quiet").returncode == 0:
        print("nothing new to save")
        return 0
    git("commit", "-q", "-m", args.message, check=True)
    if args.no_push:
        print(f"committed: {args.message}")
        return 0
    if git("push", "-q", "-u", "origin", "HEAD").returncode != 0:
        print(f"{C_RED}committed, but the push failed{C_OFF}")
        return 1
    print(f"saved and pushed: {args.message}")
    return 0


def cmd_doctor(args):
    bad = 0

    def line(label, value, ok=True):
        mark = f"{C_GRN}ok{C_OFF}  " if ok is True else (f"{C_YEL}--{C_OFF}  " if ok is None else f"{C_RED}!!{C_OFF}  ")
        print(f"{mark}{label:<13} {value}")

    print(f"openscad-workbench {__version__}  (Python {platform.python_version()}, {platform.system()} {platform.release()})")
    problem = apps.openscad_problem()
    if problem:
        bad += 1
        line("OpenSCAD", problem, False)
    else:
        line("OpenSCAD", f"{apps.openscad_version()}  {apps.openscad_path()}")
    bambu = apps.bambu_command()
    line("Bambu Studio", " ".join(bambu) if bambu else "not found (only needed for `wb bambu`)", True if bambu else None)
    bosl = (KIT_SCAD / "BOSL2" / "COMMIT")
    line("BOSL2", f"bundled {bosl.read_text().strip()[:8] if bosl.exists() else '?'}  {KIT_SCAD / 'BOSL2'}")
    try:
        ws = find_workspace(explicit=args.workspace)
    except WorkspaceError as e:
        line("workspace", str(e).splitlines()[0], None)
        return 1 if bad else 0
    n = len(ws.model_files())
    line("workspace", f"{ws.name}  {ws.root}  ({n} model file{'s' if n != 1 else ''})")
    if ws.printer_file.exists():
        bed = ws.bed_size()
        bed_txt = " x ".join(f"{v:g}" for v in bed) + " mm" if bed else "no BED found"
        line("printer", f"{ws.printer_name()}, bed {bed_txt}  ({ws.rel(ws.printer_file)})", bool(bed))
        bad += not bed
    else:
        line("printer", "no printer.scad: copy one from `wb printers` with `wb init . --printer ...`", False)
        bad += 1
    paths = [ws.rel(p) if p != KIT_SCAD else "(workbench)" for p in ws.search_path()]
    line("library path", "  ".join(paths))
    for override in ("print.scad", "BOSL2"):
        if (ws.lib / override).exists():
            line("override", f"lib/{override} replaces the workbench's copy", None)
    if not problem and ws.printer_file.exists():
        with tempfile.TemporaryDirectory() as tmp:
            probe = Path(tmp) / "probe.scad"
            probe.write_text("include <BOSL2/std.scad>\ninclude <print.scad>\ncuboid([10, 10, walls(2)], anchor = BOT);\n",
                             encoding="utf-8")
            ok, msgs, _ = build.run_openscad(ws, probe, Path(tmp) / "probe.stl", strict=True)
        line("test build", "BOSL2 + print.scad + printer.scad render cleanly" if ok else "; ".join(msgs[:3]), ok)
        bad += not ok
    return 1 if bad else 0


# ---------------------------------------------------------------- entry points

def build_parser():
    ap = argparse.ArgumentParser(prog="wb", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-C", "--workspace", metavar="PATH", help="workspace folder (default: the one you are in)")
    ap.add_argument("--version", action="version", version=f"openscad-workbench {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")

    i = sub.add_parser("init", help="make a folder a workspace")
    i.add_argument("dir", nargs="?", default=".")
    i.add_argument("--printer", required=True, choices=list(scaffold.printer_profiles()),
                   help="printer profile for printer.scad (see `wb printers`)")
    i.add_argument("--name", help="workspace name (default: the folder name)")
    i.add_argument("--no-starter", action="store_true", help="skip the calibration-fit starter project")

    sub.add_parser("printers", help="list printer profiles")

    n = sub.add_parser("new", help="new project folder")
    n.add_argument("name")

    b = sub.add_parser("build", help="export STL + PNG into exports/")
    b.add_argument("files", nargs="*")
    b.add_argument("--format", default="stl", choices=["stl", "3mf"])
    b.add_argument("--force", action="store_true", help="rebuild even if unchanged")

    v = sub.add_parser("views", help="4-angle PNGs into .cache/views/")
    v.add_argument("files", nargs="*")
    v.add_argument("--size", default="1000,750")
    v.add_argument("--axes", action="store_true", help="draw axes with mm scale")

    c = sub.add_parser("check", help="strict check: warnings, errors, off-bed parts fail")
    c.add_argument("files", nargs="*")

    sub.add_parser("index", help="refresh README gallery")

    w = sub.add_parser("watch", help="rebuild on save")
    w.add_argument("file")
    w.add_argument("--format", default="stl", choices=["stl", "3mf"])

    vw = sub.add_parser("view", help="3D viewer in the browser")
    vw.add_argument("--port", type=int, default=8765)
    vw.add_argument("--host", default="127.0.0.1",
                    help="address to listen on; 0.0.0.0 shares it on your network (opening apps is then off)")
    vw.add_argument("--no-open", action="store_true", help="don't open a browser tab")
    vw.add_argument("--read-only", action="store_true", help="no buttons that open OpenSCAD or Bambu Studio")

    g = sub.add_parser("gui", help="open in OpenSCAD with the libraries on its path")
    g.add_argument("file")

    bb = sub.add_parser("bambu", help="open the print layout in Bambu Studio")
    bb.add_argument("file")

    s = sub.add_parser("save", help="build, commit everything, push")
    s.add_argument("-m", "--message", required=True)
    s.add_argument("--no-push", action="store_true")

    sub.add_parser("vscode", help="point the VS Code OpenSCAD extension at the libraries")
    sub.add_parser("doctor", help="check this computer's setup")
    return ap


HANDLERS = {
    "init": cmd_init, "printers": cmd_printers, "new": cmd_new, "build": cmd_build, "views": cmd_views,
    "check": cmd_check, "index": cmd_index, "watch": cmd_watch, "view": cmd_view, "gui": cmd_gui,
    "bambu": cmd_bambu, "save": cmd_save, "vscode": cmd_vscode, "doctor": cmd_doctor,
}


def main(argv=None):
    args = build_parser().parse_args(argv)
    try:
        sys.stdout.reconfigure(line_buffering=True)  # live output when piped (watch, VS Code tasks)
    except AttributeError:
        pass
    try:
        sys.exit(HANDLERS[args.cmd](args))
    except (WorkspaceError, build.OpenSCADMissing, FileNotFoundError, FileExistsError, ValueError) as e:
        print(f"{C_RED}wb {args.cmd}:{C_OFF} {e}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print()
        sys.exit(130)


def openscad_main():
    """`wb-openscad ...`: OpenSCAD with the workspace's library path set. Editors that
    launch OpenSCAD themselves (the VS Code extension's preview button) point at this."""
    args = sys.argv[1:]
    target = next((a for a in reversed(args) if a.lower().endswith(".scad")), None)
    env = dict(os.environ)
    try:
        ws = find_workspace(start=Path(target).resolve() if target else None)
        env = ws.scad_env()
    except WorkspaceError:
        pass  # not in a workspace: plain OpenSCAD
    exe = apps.openscad_gui_path()
    if not exe:
        print(apps.openscad_problem(), file=sys.stderr)
        sys.exit(2)
    sys.exit(subprocess.call([exe, *args], env=env))
