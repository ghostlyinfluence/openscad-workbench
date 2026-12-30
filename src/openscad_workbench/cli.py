"""The `wb` command.

  wb init [DIR] --printer bambu-x1c   make DIR a workspace (printer.scad, projects/, editor setup)
  wb new NAME                         projects/NAME/ with a model and README
  wb build [paths] [--force]          export STL + PNG into each project's exports/ (changed files only)
  wb views [paths]                    iso/front/right/top PNGs into .cache/views/ (for inspection)
  wb check [paths]                    strict: warnings, errors or parts too big for the bed fail
  wb watch FILE                       rebuild on every save
  wb view [PATH|GIT_URL ...]          3D viewer in the browser for this workspace and the linked ones
  wb video FILE                       the viewer's demo tour as an MP4 to share
  wb link PATH|GIT_URL                add a folder or git repo to the viewer (and to -C NAME)
  wb unlink NAME / wb links           remove one / list them
  wb sync [NAME]                      download the latest version of linked git workspaces
  wb gui FILE                         open in the OpenSCAD app with the libraries on its path
  wb bambu FILE                       open the print layout in Bambu Studio (one 3MF)
  wb save -m MESSAGE                  build, commit everything, push
  wb index                            refresh the project gallery in README.md
  wb vscode                           point the VS Code OpenSCAD extension at the libraries
  wb printers                         list the printer profiles `wb init` knows
  wb doctor                           check this computer's setup

Paths can be .scad files or project folders; none means every project.
Run inside a workspace (a folder with workbench.toml, or below it), or pass -C PATH
(or -C NAME of a linked workspace).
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

from . import __version__, apps, build, scaffold, sources
from .build import C_DIM, C_GRN, C_OFF, C_RED, C_YEL
from .sources import Source
from .workspace import KIT_SCAD, WorkspaceError, find_workspace, has_assembly, parts_of, read_deps


def _ws(args, files=()):
    """The workspace for this command: -C (a path or a linked workspace's name), else
    where we are, else where the first file is."""
    try:
        return find_workspace(explicit=args.workspace)
    except WorkspaceError:
        if args.workspace and not Path(args.workspace).expanduser().exists():
            linked = sources.find_named(args.workspace)
            if linked:
                if linked.git and not (linked.clone_dir() / ".git").exists():
                    _sync_one(linked)
                return linked.workspace()
        if not args.workspace and files:
            return find_workspace(start=Path(files[0]).resolve())
        raise


def _sync_one(src: Source) -> bool:
    print(f"{C_DIM}pulling {src.name} from {src.location}{C_OFF}", flush=True)
    changed = src.sync()
    if src.error:
        raise WorkspaceError(f"{src.name}: {src.error}")
    return changed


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


def view_sources(args) -> list[Source]:
    """What `wb view` shows: --config's list, or this workspace plus the linked ones;
    then anything named on the command line."""
    if args.config:
        srcs = sources.load(Path(args.config))
    else:
        srcs = []
        try:
            cur = _ws(args)
        except WorkspaceError:
            cur = None
        if cur is not None:
            srcs.append(Source(name=cur.name, path=str(cur.root)))
        if not args.only or cur is None:
            for s in sources.load():
                if s.path and cur is not None and Path(s.path).expanduser().resolve() == cur.root:
                    continue
                if s.git and cur is not None and s.root().resolve() == cur.root:
                    continue
                srcs.append(s)
    for target in args.targets:
        srcs.append(sources.make_source(target))
    return sources.unique_names(srcs)


def cmd_view(args):
    from .viewer import MIN_PASSWORD, serve
    local = args.host in ("127.0.0.1", "localhost", "::1")
    server = not local or args.read_only
    # taken out of the environment, so git and OpenSCAD never see it
    password = os.environ.pop("WB_EDIT_PASSWORD", "").strip()
    srcs = view_sources(args)
    # "+ Add workspace" on the page saves to the list this viewer reads; a server's --config
    # file is left alone and the repos added from its page are kept next to it
    if server and args.config:
        registry = sources.added_file()
        srcs = _with_added(srcs, registry)
    else:
        registry = Path(args.config) if args.config else sources.registry_file()
    if server and password and len(password) < MIN_PASSWORD:
        print(f"warning: WB_EDIT_PASSWORD needs at least {MIN_PASSWORD} characters: adding workspaces from "
              "the page stays off", file=sys.stderr)
        password = ""
    return serve(srcs, port=args.port, host=args.host, open_browser=not args.no_open,
                 read_only=args.read_only, refresh_minutes=args.refresh, exact_port=not local,
                 registry=registry, password=password if server else None)


def cmd_video(args):
    from . import video
    ws = _ws(args, [args.file])
    src = Path(args.file).resolve()
    if not ws.is_model(src) or not src.exists():
        raise ValueError(f"not a model in this workspace: {args.file}")
    view = args.view or ("assembly" if has_assembly(src) else "all")
    known = ["all", *(["assembly"] if has_assembly(src) else []), *(f"part:{p}" for p in parts_of(src))]
    if view not in known:
        raise ValueError(f"no view {view!r} here; pick from: {', '.join(known)}")
    if not 1 <= args.fps <= 60:
        raise ValueError("--fps goes from 1 to 60")
    out = Path(args.output) if args.output else ws.cache / "videos" / f"{src.stem}-{view.replace('part:', '')}.mp4"
    if out.suffix.lower() != ".mp4":
        raise ValueError("the output is an MP4: give -o a name that ends in .mp4")
    live = sys.stdout.isatty()

    def progress(n, total):
        if live and total:
            print(f"\r{C_DIM}frame {n} of {total}{C_OFF}", end="", flush=True)

    print(f"drawing {ws.rel(src)} ({view}); this can take a while", flush=True)
    try:
        frames, seconds = video.make(ws, src, view, out.resolve(), video.parse_size(args.size), args.fps, progress)
    finally:
        if live:
            print("\r" + " " * 40 + "\r", end="")
    print(f"{C_GRN}ok{C_OFF}   {out}  ({seconds:.0f} s, {frames} frames, {out.stat().st_size / 1e6:.1f} MB)")
    return 0


def _with_added(srcs: list[Source], registry: Path) -> list[Source]:
    """A server's config list plus the repos added from its page."""
    try:
        added = sources.load(registry)
    except (WorkspaceError, OSError) as e:
        print(f"warning: skipping the repos added from the page: {e}", file=sys.stderr)
        return srcs
    return sources.unique_names(srcs + [a for a in added if not any(sources.same_place(a, s) for s in srcs)])


def cmd_link(args):
    linked = sources.load()
    src = sources.make_source(args.target, name=args.name, branch=args.branch, subdir=args.subdir,
                              token_env=args.token_env)
    clash = next((s for s in linked if s.id == src.id), None)
    if clash:
        raise ValueError(f"a workspace called {clash.name!r} is already linked ({clash.location}); "
                         "pick another with --name")
    if src.git:
        _sync_one(src)
    ws = src.workspace()
    path = sources.save(linked + [src])
    n = len(ws.model_files())
    print(f"{C_GRN}linked{C_OFF} {src.name}: {src.location}  ({ws.printer_name()}, {n} model file{'s' if n != 1 else ''})")
    print(f"{C_DIM}saved in {path}{C_OFF}")
    return 0


def cmd_unlink(args):
    linked = sources.load()
    src = sources.find_named(args.name)
    if not src:
        raise ValueError(f"no linked workspace called {args.name!r} (see `wb links`)")
    sources.save([s for s in linked if s.id != src.id])
    print(f"unlinked {src.name}")
    if src.git and sources.remove_clone(src):
        print(f"{C_DIM}removed its downloaded copy{C_OFF}")
    return 0


def cmd_links(args):
    linked = sources.load()
    if not linked:
        print("no linked workspaces yet: `wb link PATH` or `wb link GIT_URL`")
        print(f"{C_DIM}(list lives in {sources.registry_file()}){C_OFF}")
        return 0
    for s in linked:
        try:
            ws = s.workspace()
            n = len(ws.model_files())
            state = f"{ws.printer_name()}, {n} model file{'s' if n != 1 else ''}"
        except WorkspaceError as e:
            state = f"{C_YEL}{e}{C_OFF}"
        print(f"{s.name:<20} {s.kind:<6} {s.location}\n{'':<27} {state}")
    print(f"{C_DIM}(list lives in {sources.registry_file()}){C_OFF}")
    return 0


def cmd_sync(args):
    linked = [s for s in sources.load() if s.git]
    if args.names:
        wanted = {sources.slug(n) for n in args.names}
        linked = [s for s in linked if s.id in wanted]
    if not linked:
        print("no linked git workspaces to pull")
        return 0
    failed = 0
    for s in linked:
        try:
            changed = _sync_one(s)
            print(f"{C_GRN}ok{C_OFF}   {s.name}  {s.head}" + ("  (updated)" if changed else ""))
        except WorkspaceError as e:
            failed += 1
            print(f"{C_RED}FAIL{C_OFF} {e}")
    return 1 if failed else 0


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
    linked = sources.load()
    line("linked", f"{len(linked)} workspace{'s' if len(linked) != 1 else ''}  ({sources.registry_file()})", True)
    git_ok = bool(__import__("shutil").which("git"))
    line("git", "found" if git_ok else "not found (needed for git workspaces and `wb save`)", True if git_ok else None)
    try:
        ws = _ws(args)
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
    vw.add_argument("targets", nargs="*", metavar="PATH|GIT_URL", help="extra workspaces to show this time")
    vw.add_argument("--only", action="store_true", help="just this workspace, not the linked ones")
    vw.add_argument("--config", metavar="FILE", help="show the workspaces listed in FILE instead (for servers)")
    vw.add_argument("--refresh", type=float, default=5.0, metavar="MIN",
                    help="minutes between pulls of git workspaces (default 5)")
    vw.add_argument("--port", type=int, default=8765)
    vw.add_argument("--host", default="127.0.0.1",
                    help="address to listen on; 0.0.0.0 shares it on your network (opening apps is then off)")
    vw.add_argument("--no-open", action="store_true", help="don't open a browser tab")
    vw.add_argument("--read-only", action="store_true", help="no buttons that open OpenSCAD or Bambu Studio, and no adding workspaces "
                         "from the page without WB_EDIT_PASSWORD")

    vd = sub.add_parser("video", help="the viewer's demo tour as an MP4")
    vd.add_argument("file")
    vd.add_argument("--view", help="all, assembly or part:NAME (default: the assembly if there is one)")
    vd.add_argument("-o", "--output", metavar="FILE", help="where to save it (default: .cache/videos/)")
    vd.add_argument("--size", default="1920x1080", metavar="WxH")
    vd.add_argument("--fps", type=int, default=30, help="frames per second (default 30)")

    g = sub.add_parser("gui", help="open in OpenSCAD with the libraries on its path")
    g.add_argument("file")

    bb = sub.add_parser("bambu", help="open the print layout in Bambu Studio")
    bb.add_argument("file")

    s = sub.add_parser("save", help="build, commit everything, push")
    s.add_argument("-m", "--message", required=True)
    s.add_argument("--no-push", action="store_true")

    lk = sub.add_parser("link", help="add a folder or git repo to the viewer and to -C NAME")
    lk.add_argument("target", metavar="PATH|GIT_URL")
    lk.add_argument("--name", help="short name (default: the folder or repo name)")
    lk.add_argument("--branch", help="git branch (default: the repo's default branch)")
    lk.add_argument("--subdir", help="the workspace is this folder inside the repo")
    lk.add_argument("--token-env", metavar="VAR",
                    help="environment variable that holds a token for a private repo (servers)")
    ul = sub.add_parser("unlink", help="remove a linked workspace")
    ul.add_argument("name")
    sub.add_parser("links", help="list linked workspaces")
    sy = sub.add_parser("sync", help="download the latest version of linked git workspaces")
    sy.add_argument("names", nargs="*")

    sub.add_parser("vscode", help="point the VS Code OpenSCAD extension at the libraries")
    sub.add_parser("doctor", help="check this computer's setup")
    return ap


HANDLERS = {
    "init": cmd_init, "printers": cmd_printers, "new": cmd_new, "build": cmd_build, "views": cmd_views,
    "check": cmd_check, "index": cmd_index, "watch": cmd_watch, "view": cmd_view, "video": cmd_video, "gui": cmd_gui,
    "bambu": cmd_bambu, "save": cmd_save, "vscode": cmd_vscode, "doctor": cmd_doctor,
    "link": cmd_link, "unlink": cmd_unlink, "links": cmd_links, "sync": cmd_sync,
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
