"""Finding and launching the outside programs: OpenSCAD and Bambu Studio, on macOS,
Windows and Linux. Set OPENSCAD or BAMBU_STUDIO to a full path to override the search."""
from __future__ import annotations

import glob
import os
import re
import shutil
import subprocess
import sys
from functools import lru_cache
from pathlib import Path

IS_WIN = sys.platform == "win32"
IS_MAC = sys.platform == "darwin"
MIN_OPENSCAD_YEAR = 2024  # Manifold, --summary and lazy-union arrived in the development snapshots

SNAPSHOT_HINT = {
    "darwin": "brew install --cask openscad@snapshot",
    "win32": "run the Windows development snapshot installer from https://openscad.org/downloads.html#snapshots",
    "linux": "install the openscad-nightly package or the development snapshot AppImage (into ~/Applications, chmod +x)\n"
             "    from https://openscad.org/downloads.html#snapshots",
}


def _home(*parts) -> str:
    return str(Path.home().joinpath(*parts))


def _program_dirs() -> list[str]:
    keys = ("ProgramFiles", "ProgramW6432", "ProgramFiles(x86)")
    dirs = [os.environ[k] for k in keys if os.environ.get(k)]
    if os.environ.get("LOCALAPPDATA"):
        dirs.append(os.path.join(os.environ["LOCALAPPDATA"], "Programs"))
    return list(dict.fromkeys(dirs))


def _newest(pattern: str) -> list[str]:
    return sorted(glob.glob(pattern), key=os.path.getmtime, reverse=True)


# ---------------------------------------------------------------- OpenSCAD

def _openscad_candidates():
    if os.environ.get("OPENSCAD"):
        yield os.environ["OPENSCAD"]
    for name in ("openscad", "openscad-nightly"):  # the Linux nightly packages install "openscad-nightly"
        found = shutil.which(name)
        if found:
            yield found
    if IS_MAC:
        for base in ("/Applications", _home("Applications")):
            for app in ("OpenSCAD.app", "OpenSCAD-Nightly.app", "OpenSCAD (Nightly).app"):
                yield f"{base}/{app}/Contents/MacOS/OpenSCAD"
    elif IS_WIN:
        for base in _program_dirs():
            for d in ("OpenSCAD (Nightly)", "OpenSCAD"):
                yield os.path.join(base, d, "openscad.com")
                yield os.path.join(base, d, "openscad.exe")
    else:
        for pattern in (_home("Applications", "OpenSCAD*.AppImage"), _home(".local", "bin", "OpenSCAD*.AppImage"),
                        _home("Downloads", "OpenSCAD*.AppImage")):
            yield from _newest(pattern)
        yield from ("/usr/bin/openscad-nightly", "/usr/local/bin/openscad", "/usr/bin/openscad", "/snap/bin/openscad")


@lru_cache(maxsize=1)
def openscad_path() -> str | None:
    """The OpenSCAD executable for command-line use (openscad.com on Windows)."""
    for c in _openscad_candidates():
        if c and os.path.isfile(c):
            if IS_WIN and c.lower().endswith(".exe"):
                com = c[:-4] + ".com"  # the .exe has no console; .com prints messages
                if os.path.isfile(com):
                    return com
            return c
    return None


def openscad_gui_path() -> str | None:
    """The OpenSCAD executable for the editor window (openscad.exe on Windows)."""
    p = openscad_path()
    if p and IS_WIN and p.lower().endswith(".com") and os.path.isfile(p[:-4] + ".exe"):
        return p[:-4] + ".exe"
    return p


def mac_app_of(binary: str | None) -> str | None:
    if binary and IS_MAC:
        m = re.match(r"(.+?\.app)/Contents/MacOS/", os.path.realpath(binary))
        if m:
            return m.group(1)
    return None


@lru_cache(maxsize=1)
def openscad_version() -> str | None:
    exe = openscad_path()
    if not exe:
        return None
    try:
        proc = subprocess.run([exe, "--version"], capture_output=True, text=True,
                              encoding="utf-8", errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"version\s+(\S+)", proc.stdout + proc.stderr)
    return m.group(1) if m else None


def openscad_problem() -> str | None:
    """None when OpenSCAD is usable, else what is wrong and how to fix it."""
    hint = SNAPSHOT_HINT.get(sys.platform if sys.platform in SNAPSHOT_HINT else "linux")
    if not openscad_path():
        return f"OpenSCAD not found. Install a development snapshot:\n    {hint}\n  or set OPENSCAD to its full path."
    v = openscad_version()
    m = re.match(r"(\d{4})", v or "")
    if not m:
        return f"could not read the OpenSCAD version of {openscad_path()}"
    if int(m.group(1)) < MIN_OPENSCAD_YEAR:
        return (f"OpenSCAD {v} at {openscad_path()} is too old (no Manifold, --summary or lazy-union).\n"
                f"  Install a development snapshot:\n    {hint}")
    return None


# ---------------------------------------------------------------- Bambu Studio

@lru_cache(maxsize=1)
def bambu_command() -> list[str] | None:
    """Command prefix that opens files in Bambu Studio, or None if it isn't installed."""
    env = os.environ.get("BAMBU_STUDIO")
    if env:
        return ["open", "-a", env] if IS_MAC and env.endswith(".app") else [env]
    if IS_MAC:
        for app in ("/Applications/BambuStudio.app", _home("Applications", "BambuStudio.app")):
            if os.path.isdir(app):
                return ["open", "-a", app]
        return None
    if IS_WIN:
        for base in _program_dirs():
            exe = os.path.join(base, "Bambu Studio", "bambu-studio.exe")
            if os.path.isfile(exe):
                return [exe]
        return None
    for name in ("bambu-studio", "BambuStudio"):
        if shutil.which(name):
            return [shutil.which(name)]
    for pattern in (_home("Applications", "Bambu_Studio*.AppImage"), _home(".local", "bin", "Bambu_Studio*.AppImage"),
                    _home("Downloads", "Bambu_Studio*.AppImage")):
        hits = _newest(pattern)
        if hits:
            return [hits[0]]
    if shutil.which("flatpak"):
        ok = subprocess.run(["flatpak", "info", "com.bambulab.BambuStudio"], capture_output=True).returncode == 0
        if ok:
            return ["flatpak", "run", "com.bambulab.BambuStudio"]
    return None


# ---------------------------------------------------------------- browser (for `wb video`)

def _browser_candidates():
    if os.environ.get("WB_BROWSER"):
        yield os.environ["WB_BROWSER"]
        return
    if IS_MAC:
        for name in ("Google Chrome", "Chromium", "Microsoft Edge"):
            for base in ("/Applications", _home("Applications")):
                yield f"{base}/{name}.app/Contents/MacOS/{name}"
        yield "/Applications/Firefox.app/Contents/MacOS/firefox"
    elif IS_WIN:
        dirs = _program_dirs() + ([os.environ["LOCALAPPDATA"]] if os.environ.get("LOCALAPPDATA") else [])
        for tail in (("Google", "Chrome", "Application", "chrome.exe"), ("Microsoft", "Edge", "Application", "msedge.exe"),
                     ("Mozilla Firefox", "firefox.exe")):
            for base in dirs:
                yield os.path.join(base, *tail)
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "microsoft-edge", "firefox"):
        found = shutil.which(name)
        if found:
            yield found


def browser_path() -> str | None:
    """A browser that can draw the viewer page without a window. WB_BROWSER overrides the search."""
    return next((c for c in _browser_candidates() if os.path.isfile(c)), None)


# ---------------------------------------------------------------- launching

def launch(cmd: list[str], env=None) -> None:
    """Start a desktop program without waiting for it or tying it to this terminal."""
    if IS_MAC and cmd[0] == "open":
        subprocess.run(cmd, check=True, env=env)
        return
    kwargs = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL, "env": env}
    if IS_WIN:
        kwargs["creationflags"] = subprocess.DETACHED_PROCESS | subprocess.CREATE_NEW_PROCESS_GROUP
    else:
        kwargs["start_new_session"] = True
    subprocess.Popen(cmd, **kwargs)


def open_in_bambu(path: Path) -> None:
    cmd = bambu_command()
    if not cmd:
        raise FileNotFoundError("Bambu Studio not found. Install it from bambulab.com, "
                                "or set BAMBU_STUDIO to its full path.")
    if cmd[:2] == ["flatpak", "run"]:
        cmd = cmd[:2] + [f"--filesystem={Path(path).parent}"] + cmd[2:]
    launch(cmd + [str(path)])


def open_in_openscad(path: Path, env: dict) -> None:
    exe = openscad_gui_path()
    if not exe:
        raise FileNotFoundError(openscad_problem())
    app = mac_app_of(exe)
    if app:  # a new instance that sees OPENSCADPATH (apps started by `open` don't inherit it)
        subprocess.run(["open", "-n", "-a", app, "--env", f"OPENSCADPATH={env['OPENSCADPATH']}", str(path)],
                       check=True)
    else:
        launch([exe, str(path)], env=env)
