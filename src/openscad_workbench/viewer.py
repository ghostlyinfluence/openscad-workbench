"""Browser 3D viewer for a workspace (`wb view`).

Serves viewer.html. Models are rendered with OpenSCAD into 3MF (cached in
.cache/viewer/, rebuilt only when the model or anything it includes changes),
converted to JSON meshes, and pushed to the page again whenever a .scad file is saved.

Views per model file:
  all          the print layout (part = "all"), or the whole model if it has no parts
  part:<name>  one part from `part = "all"; // [all, a, b]`
  assembly     `show_assembly = true` when the file declares that variable
"""
from __future__ import annotations

import http.server
import io
import json
import os
import socketserver
import sys
import threading
import time
import urllib.parse
import webbrowser
import xml.etree.ElementTree as ET
import zipfile
from contextlib import redirect_stdout
from pathlib import Path

from . import apps, build
from .workspace import KIT_SCAD, Workspace, has_assembly, parts_of, up_to_date

HTML = Path(__file__).resolve().parent / "viewer.html"
# OpenSCAD's own render colours (Cornfield scheme: faces, cut faces). Geometry with
# no color() comes out in these, so treat them as "no colour".
RENDER_COLORS = {"#F9D72C", "#9DCB51"}
CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"


class Viewer:
    def __init__(self, ws: Workspace, actions=True):
        self.ws = ws
        self.actions = actions  # may this page open OpenSCAD / Bambu Studio on this computer?
        self.cache = ws.cache / "viewer"
        self.build_lock = threading.Lock()
        self.mesh_cache = {}  # 3mf path -> (mtime, parsed entries)
        self.watcher = Watcher(ws)

    # ---- models
    def list_models(self):
        models = []
        for src in self.ws.model_files():
            parts = parts_of(src)
            views = [{"id": "all", "label": "Print layout" if parts else "Model"}]
            views += [{"id": f"part:{p}", "label": p} for p in parts]
            if has_assembly(src):
                views.insert(0, {"id": "assembly", "label": "Assembly"})
            models.append({"file": self.ws.rel(src), "project": src.parent.name,
                           "name": src.stem, "views": views})
        return models

    def info(self):
        return {"models": self.list_models(), "bed": self.ws.bed_size(),
                "printer": self.ws.printer_name(), "workspace": self.ws.name,
                "actions": self.actions}

    def resolve_model(self, rel_file: str) -> Path:
        src = (self.ws.root / rel_file).resolve()
        if not src.is_relative_to(self.ws.projects) or not self.ws.is_model(src) or not src.exists():
            raise ValueError(f"not a model: {rel_file}")
        return src

    def build(self, src: Path, view: str):
        """Render one view to 3MF. Returns (path or None, ok, messages, seconds, cached)."""
        key = self.ws.rel(src).replace("/", "__") + "__" + view.replace(":", "-")
        out = self.cache / f"{key}.3mf"
        deps = self.cache / f"{key}.d"
        self.cache.mkdir(parents=True, exist_ok=True)
        with self.build_lock:
            if up_to_date(src, [out], deps):
                return out, True, [], 0.0, True
            extra, part = ["--enable=lazy-union"], None
            if view == "assembly":
                extra += ["-D", "show_assembly=true"]
            elif view.startswith("part:"):
                part = view[5:]
            elif view != "all":
                raise ValueError(f"unknown view {view}")
            tmp = out.with_suffix(".tmp.3mf")
            t0 = time.time()
            ok, msgs, _ = build.run_openscad(self.ws, src, tmp, extra=extra, part=part, deps=deps)
            dt = time.time() - t0
            msgs = [m for m in msgs if not m.startswith("ECHO")]
            if ok and tmp.exists():
                os.replace(tmp, out)
                return out, True, msgs, dt, False
            tmp.unlink(missing_ok=True)
            return (out if out.exists() else None), False, msgs, dt, False

    def parse_3mf(self, path: Path):
        """3MF -> list of {object, objectName, material, color, vertices, indices};
        one entry per (object, material) so colours and parts can be toggled."""
        mtime = path.stat().st_mtime
        hit = self.mesh_cache.get(path)
        if hit and hit[0] == mtime:
            return hit[1]
        with zipfile.ZipFile(path) as z:
            root = ET.fromstring(z.read("3D/3dmodel.model"))
        mats = {}
        for bm in root.iter(CORE + "basematerials"):
            for i, b in enumerate(bm.findall(CORE + "base")):
                mats[(bm.get("id"), i)] = (b.get("name", ""), (b.get("displaycolor") or "")[:7] or None)
        entries = []
        for oi, obj in enumerate(root.iter(CORE + "object")):
            mesh = obj.find(CORE + "mesh")
            if mesh is None:
                continue
            verts = [(float(v.get("x")), float(v.get("y")), float(v.get("z")))
                     for v in mesh.find(CORE + "vertices")]
            dpid, didx = obj.get("pid"), int(obj.get("pindex") or 0)
            groups = {}  # (material name, colour) -> triangles; render colours merge into one group
            for t in mesh.find(CORE + "triangles"):
                name, color = mats.get((t.get("pid") or dpid, int(t.get("p1") or didx)), ("Default", None))
                if name == "Default" or (color or "").upper() in RENDER_COLORS:
                    name, color = "Default", None
                groups.setdefault((name, color), []).append((int(t.get("v1")), int(t.get("v2")), int(t.get("v3"))))
            for (name, color), tris in groups.items():
                remap, vflat, iflat = {}, [], []
                for tri in tris:
                    for vi in tri:
                        if vi not in remap:
                            remap[vi] = len(remap)
                            vflat.extend(round(c, 4) for c in verts[vi])
                        iflat.append(remap[vi])
                entries.append({"object": oi, "objectName": obj.get("name"), "material": name,
                                "color": color, "vertices": vflat, "indices": iflat})
        self.mesh_cache[path] = (mtime, entries)
        return entries

    # ---- actions on this computer
    def open_in(self, what: str, src: Path):
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                if what == "gui":
                    apps.open_in_openscad(src, self.ws.scad_env())
                else:
                    ok, path = build.export_print_layout_3mf(self.ws, src)
                    if not ok:
                        return False, out.getvalue()
                    apps.open_in_bambu(path)
        except (OSError, RuntimeError, ValueError) as e:
            return False, (out.getvalue() + str(e))[-2000:]
        return True, out.getvalue()[-2000:]


class Watcher(threading.Thread):
    """Bumps `version` whenever a .scad file in the workspace changes."""

    def __init__(self, ws: Workspace):
        super().__init__(daemon=True)
        self.ws = ws
        self.version = 0
        self.changed = []
        self.cond = threading.Condition()

    def snapshot(self):
        files = []
        for base in (self.ws.projects, self.ws.lib):
            if base.is_dir():
                files += base.rglob("*.scad")
        files += [self.ws.printer_file]
        snap = {}
        for p in files:
            try:
                snap[p] = p.stat().st_mtime
            except OSError:
                pass
        return snap

    def run(self):
        last = self.snapshot()
        while True:
            time.sleep(0.5)
            snap = self.snapshot()
            if snap != last:
                changed = sorted({self.ws.rel(p) for p in set(snap) | set(last)
                                  if snap.get(p) != last.get(p)})
                last = snap
                with self.cond:
                    self.version += 1
                    self.changed = changed
                    self.cond.notify_all()


class Handler(http.server.BaseHTTPRequestHandler):
    server: "Server"

    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    @property
    def viewer(self) -> Viewer:
        return self.server.viewer

    def send_json(self, obj, status=200):
        body = json.dumps(obj, separators=(",", ":")).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        try:
            if url.path in ("/", "/index.html"):
                body = HTML.read_bytes()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
            elif url.path == "/api/models":
                self.send_json(self.viewer.info())
            elif url.path == "/api/mesh":
                src = self.viewer.resolve_model(q.get("file", ""))
                view = q.get("view", "all")
                path, ok, msgs, dt, cached = self.viewer.build(src, view)
                entries = self.viewer.parse_3mf(path) if path else []
                self.send_json({"ok": ok, "messages": msgs, "seconds": round(dt, 2),
                                "cached": cached, "stale": bool(path) and not ok,
                                "entries": entries})
            elif url.path == "/api/events":
                self.events()
            else:
                self.send_json({"error": "not found"}, 404)
        except build.OpenSCADMissing as e:
            self.send_json({"error": str(e)}, 500)
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_POST(self):
        # Local actions. The custom header forces a CORS preflight, which this server
        # never approves, so other websites cannot trigger these.
        if self.headers.get("X-Viewer") != "1" or not self.viewer.actions:
            return self.send_json({"error": "forbidden"}, 403)
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        what = {"/api/open-gui": "gui", "/api/open-bambu": "bambu"}.get(url.path)
        if not what:
            return self.send_json({"error": "not found"}, 404)
        try:
            src = self.viewer.resolve_model(q.get("file", ""))
        except ValueError as e:
            return self.send_json({"error": str(e)}, 400)
        ok, output = self.viewer.open_in(what, src)
        self.send_json({"ok": ok, "output": output})

    def events(self):
        w = self.viewer.watcher
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        seen = w.version
        self.wfile.write(b": connected\n\n")
        self.wfile.flush()
        while True:
            with w.cond:
                w.cond.wait_for(lambda: w.version != seen, timeout=15)
                version, changed = w.version, w.changed
            if version != seen:
                seen = version
                msg = json.dumps({"changed": changed})
                self.wfile.write(f"data: {msg}\n\n".encode())
            else:
                self.wfile.write(b": ping\n\n")
            self.wfile.flush()


class Server(socketserver.ThreadingMixIn, http.server.HTTPServer):
    daemon_threads = True
    # On Windows SO_REUSEADDR lets two servers share a port, which hides "port in use".
    allow_reuse_address = sys.platform != "win32"
    viewer: Viewer


def serve(ws: Workspace, port=8765, host="127.0.0.1", open_browser=True, read_only=False) -> int:
    problem = apps.openscad_problem()
    if problem:
        print(f"warning: {problem}", file=sys.stderr)
    local = host in ("127.0.0.1", "localhost", "::1")
    server = None
    for p in range(port, port + 20):
        try:
            server = Server((host, p), Handler)
            break
        except OSError:
            continue
    if server is None:
        print(f"no free port from {port}", file=sys.stderr)
        return 1
    server.viewer = Viewer(ws, actions=local and not read_only)
    server.viewer.watcher.start()
    shown = "localhost" if local else host
    url = f"http://{shown}:{server.server_port}/"
    print(f"3D viewer for {ws.name} at {url}  (Ctrl-C to stop)", flush=True)
    if not local:
        print("  listening beyond this computer: opening OpenSCAD / Bambu Studio from the page is off", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0


__all__ = ["serve", "Viewer", "KIT_SCAD"]
