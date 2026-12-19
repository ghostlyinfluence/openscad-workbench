"""Running OpenSCAD: exports, preview images, strict checks and the README gallery."""
from __future__ import annotations

import json
import os
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path

from . import apps
from .workspace import EXPORTS, KIT_SCAD, Workspace, parts_of, read_text, up_to_date

FILE_RE = re.compile(r"in file (.+?), line (\d+)")
VIEWS = {  # rot_x, rot_y, rot_z; --autocenter --viewall pick distance and translation
    "iso": (55, 0, 25),
    "front": (90, 0, 0),
    "right": (90, 0, 90),
    "top": (0, 0, 0),
}


def _colors():
    if not sys.stdout.isatty() or os.environ.get("NO_COLOR"):
        return ("",) * 5
    if apps.IS_WIN:
        os.system("")  # turns on ANSI colour handling in the Windows console
    return ("\033[31m", "\033[33m", "\033[32m", "\033[2m", "\033[0m")


C_RED, C_YEL, C_GRN, C_DIM, C_OFF = _colors()


class OpenSCADMissing(RuntimeError):
    pass


def out_path(src: Path, part, ext, out_dir=None) -> Path:
    d = Path(out_dir) if out_dir else src.parent / EXPORTS
    d.mkdir(parents=True, exist_ok=True)
    return d / (f"{src.stem}-{part}.{ext}" if part else f"{src.stem}.{ext}")


def fix_paths(ws: Workspace, line: str, src: Path) -> str:
    """OpenSCAD often names files by basename only; make them workspace-relative so
    terminals and the VS Code problem matcher can open them."""
    def repl(m):
        name = m.group(1)
        for base in [ws.root, src.parent, *ws.search_path()]:
            cand = base / name
            if cand.exists():
                return f"in file {ws.rel(cand)}, line {m.group(2)}"
        for base in [ws.lib, KIT_SCAD]:
            if base.is_dir():
                hits = list(base.rglob(Path(name).name))
                if len(hits) == 1:
                    return f"in file {ws.rel(hits[0])}, line {m.group(2)}"
        return m.group(0)
    return FILE_RE.sub(repl, line)


def run_openscad(ws: Workspace, src: Path, out: Path, extra=(), part=None, strict=False, deps=None):
    """Run OpenSCAD. Returns (ok, messages, summary dict)."""
    exe = apps.openscad_path()
    if not exe:
        raise OpenSCADMissing(apps.openscad_problem())
    with tempfile.TemporaryDirectory() as tmp:
        summary_file = Path(tmp) / "summary.json"
        cmd = [exe, "-o", str(out), "--summary", "all", "--summary-file", str(summary_file)]
        if out.suffix == ".stl":
            cmd += ["--export-format", "binstl"]  # ~5x smaller than ASCII
        if deps:
            cmd += ["-d", str(deps)]
        if part:
            cmd += ["-D", f'part="{part}"']
        if strict:
            cmd.append("--hardwarnings")
        cmd += list(extra) + [str(src)]
        proc = subprocess.run(cmd, cwd=ws.root, env=ws.scad_env(), capture_output=True,
                              text=True, encoding="utf-8", errors="replace")
        summary = {}
        if summary_file.exists():
            try:
                summary = json.loads(read_text(summary_file)) or {}
            except json.JSONDecodeError:
                pass
    msgs = [fix_paths(ws, ln, src) for ln in (proc.stdout + proc.stderr).splitlines()
            if ln.startswith(("ERROR", "WARNING", "ECHO", "TRACE", "Can't"))]
    # runtime errors (failed assert, etc.) can still exit 0: count them as failures
    ok = proc.returncode == 0 and not any(m.startswith("ERROR") for m in msgs)
    if not ok and not msgs:
        tail = (proc.stdout + proc.stderr).strip().splitlines()[-3:]
        msgs = [f"ERROR: OpenSCAD exited with code {proc.returncode}"] + tail
    return ok, msgs, summary


def show_msgs(msgs, echo=True):
    for m in msgs:
        if not echo and m.startswith("ECHO"):
            continue
        color = (C_RED if m.startswith(("ERROR", "Can't"))
                 else C_YEL if m.startswith("WARNING") else C_DIM)
        print(f"    {color}{m}{C_OFF}")


def fits_bed(size, bed) -> bool:
    if not bed:
        return True
    flat_ok = ((size[0] <= bed[0] and size[1] <= bed[1])
               or (size[1] <= bed[0] and size[0] <= bed[1]))  # may rotate 90° on the bed
    return flat_ok and size[2] <= bed[2]


def size_report(summary, bed):
    """Returns (text, fits_on_bed)."""
    geom = summary.get("geometry") or {}
    bb = geom.get("bounding_box")
    if not bb:
        return "", True
    size = bb["size"]
    text = " x ".join(f"{v:.1f}" for v in size) + " mm"
    fits = fits_bed(size, bed)
    if geom.get("simple") is False:
        text += f"  {C_YEL}(not manifold){C_OFF}"
    if bb["min"][2] < -1e-3:
        text += f"  {C_YEL}(dips below z=0 by {-bb['min'][2]:.2f}){C_OFF}"
    return text, fits


# OpenSCAD's answer when the machine can't draw offscreen (no GPU / OpenGL driver:
# virtual machines, remote desktop, CI runners, a Linux box with no display).
NO_GL_RE = re.compile(r"Framebuffer Objects not supported|OpenGL|GL context|GLX|"
                      r"OffscreenView|offscreen|Can't open display|cannot open display", re.I)


def no_opengl(msgs) -> bool:
    return any(NO_GL_RE.search(m) for m in msgs)


def render_png(ws: Workspace, src: Path, out: Path, view="iso", size="1200,900", axes=False):
    rx, ry, rz = VIEWS[view]
    extra = ["--render", "--autocenter", "--viewall", f"--imgsize={size}",
             f"--camera=0,0,0,{rx},{ry},{rz},0", "--colorscheme=Tomorrow"]
    if axes:
        extra.append("--view=axes,scales")
    return run_openscad(ws, src, out, extra=extra)


def build_file(ws: Workspace, src: Path, fmt="stl", force=False, strict=False, out_dir=None, png=True) -> int:
    """Export every part (+ preview PNG) of one file. Returns the number of failures."""
    bed = ws.bed_size()
    parts = parts_of(src) or [None]
    outs = [out_path(src, p, fmt, out_dir) for p in parts]
    png_out = out_path(src, None, "png", out_dir) if png else None
    deps = ws.deps_file(src)
    if not force and not strict and up_to_date(src, outs + ([png_out] if png_out else []), deps):
        print(f"{C_DIM}--   {ws.rel(src)} unchanged{C_OFF}")
        return 0
    failed = 0
    for i, (part, out) in enumerate(zip(parts, outs)):
        t0 = time.time()
        ok, msgs, summary = run_openscad(ws, src, out, part=part, strict=strict,
                                         deps=deps if i == 0 and not out_dir else None)
        label = ws.rel(out) if not out_dir else out.name
        if ok:
            text, fits = size_report(summary, bed)
            if not fits:
                text += f"  {C_RED}exceeds BED {bed}{C_OFF}"
                failed += strict
            print(f"{C_GRN}ok{C_OFF}   {label:<52} {text}  {C_DIM}{time.time() - t0:.1f}s{C_OFF}")
        else:
            failed += 1
            print(f"{C_RED}FAIL{C_OFF} {ws.rel(src)}" + (f" [part={part}]" if part else ""))
        show_msgs(msgs, echo=not ok)
    if png_out and not failed:
        ok, msgs, _ = render_png(ws, src, png_out)
        if not ok and no_opengl(msgs):
            # the model itself is fine; only the preview picture can't be drawn here
            print(f"{C_YEL}skip{C_OFF} {ws.rel(png_out)}  {C_DIM}(no OpenGL on this machine: "
                  f"preview pictures need a graphics driver){C_OFF}")
            show_msgs([m for m in msgs if m.startswith(("ERROR", "Can't"))][:1], echo=False)
            return failed
        print(f"{C_GRN if ok else C_RED}{'ok' if ok else 'FAIL'}{C_OFF}   {ws.rel(png_out)}")
        show_msgs(msgs, echo=False)
        failed += not ok
    return failed


def views(ws: Workspace, files, size="1000,750", axes=False) -> int:
    failed = 0
    for src in files:
        d = ws.cache / "views" / Path(ws.rel(src)).parent
        for view in VIEWS:
            out = out_path(src, None, f"{view}.png", d)
            ok, msgs, _ = render_png(ws, src, out, view, size, axes)
            print(f"{C_GRN if ok else C_RED}{'ok' if ok else 'FAIL'}{C_OFF}   {ws.rel(out)}")
            show_msgs(msgs, echo=False)
            failed += not ok
    return failed


def check(ws: Workspace, files) -> int:
    failed = 0
    with tempfile.TemporaryDirectory() as tmp:
        for src in files:
            print(f"{C_DIM}{ws.rel(src)}{C_OFF}")
            failed += build_file(ws, src, strict=True, out_dir=tmp, png=False)
    print(f"\n{C_GRN}all models clean{C_OFF}" if not failed else f"\n{C_RED}check failed{C_OFF}")
    return failed


def export_print_layout_3mf(ws: Workspace, src: Path) -> tuple[bool, Path]:
    """The print layout (part = "all") as one 3MF where every top-level object stays a
    separate object, ready for the slicer."""
    out = out_path(src, None, "3mf", ws.cache / "bambu")
    t0 = time.time()
    ok, msgs, _ = run_openscad(ws, src, out, extra=["--enable=lazy-union"])
    show_msgs(msgs, echo=False)
    if ok:
        print(f"{C_GRN}ok{C_OFF}   {ws.rel(out)}  {C_DIM}{time.time() - t0:.1f}s{C_OFF}")
    else:
        print(f"{C_RED}FAIL{C_OFF} {ws.rel(src)}")
    return ok, out


def update_index(ws: Workspace, quiet=False) -> None:
    """Rewrite the gallery between the markers in README.md."""
    start, end = "<!-- projects:start -->", "<!-- projects:end -->"
    if not ws.readme.exists():
        return
    text = read_text(ws.readme)
    if start not in text or end not in text:
        return
    rows = ["| Project | Preview | Files |", "|---|---|---|"]
    projects = sorted(p for p in ws.projects.iterdir() if p.is_dir()) if ws.projects.is_dir() else []
    for proj in projects:
        desc = ""
        readme = proj / "README.md"
        if readme.exists():
            lines = [ln.strip() for ln in read_text(readme).splitlines()]
            desc = next((ln for ln in lines if ln and not ln.startswith("#")), "")
        exp = proj / EXPORTS
        pngs = sorted(exp.glob("*.png")) if exp.exists() else []
        files = (sorted(exp.glob("*.stl")) + sorted(exp.glob("*.3mf"))) if exp.exists() else []
        imgs = " ".join(f'<img src="{ws.rel(p)}" width="220">' for p in pngs)
        links = "<br>".join(f"[{f.name}]({ws.rel(f)})" for f in files)
        title = f"[**{proj.name}**]({ws.rel(proj)})" + (f"<br>{desc}" if desc else "")
        rows.append(f"| {title} | {imgs} | {links} |")
    block = "\n".join(rows)
    new = text[:text.index(start) + len(start)] + "\n" + block + "\n" + text[text.index(end):]
    if new != text:
        ws.readme.write_text(new, encoding="utf-8", newline="\n")
        if not quiet:
            print("updated README.md gallery")
    elif not quiet:
        print("README.md gallery already current")
