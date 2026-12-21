"""Browser 3D viewer (`wb view`) for one or more workspaces.

Serves viewer.html. Models are rendered with OpenSCAD into 3MF (cached per workspace,
rebuilt only when the model or anything it includes changes), converted to JSON meshes,
and pushed to the page again whenever a .scad file changes: on save for folders, after
each pull for git repos.

Views per model file:
  all          the print layout (part = "all"), or the whole model if it has no parts
  part:<name>  one part from `part = "all"; // [all, a, b]`
  assembly     `show_assembly = true` when the file declares that variable
"""
from __future__ import annotations

import hashlib
import hmac
import http.server
import io
import json
import os
import socket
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

from . import __version__, apps, build, sources
from .sources import load as sources_load
from .sources import Source, same_place
from .workspace import CONFIG, Workspace, WorkspaceError, has_assembly, parts_of, up_to_date

HTML = Path(__file__).resolve().parent / "viewer.html"
# OpenSCAD's own render colours (Cornfield scheme: faces, cut faces). Geometry with
# no color() comes out in these, so treat them as "no colour".
RENDER_COLORS = {"#F9D72C", "#9DCB51"}
CORE = "{http://schemas.microsoft.com/3dmanufacturing/core/2015/02}"


LOCAL_HOSTS = {"localhost", "127.0.0.1", "::1"}
MIN_PASSWORD = 8


class PasswordNeeded(Exception):
    pass


def edit_key(password: str) -> str:
    """What a browser keeps instead of the password itself. It stays valid across restarts
    and stops working when the password changes."""
    return hashlib.pbkdf2_hmac("sha256", password.encode(), b"openscad-workbench edit key", 200_000).hex()


def url_host(url: str | None) -> str | None:
    """The host of an https:// URL, else None."""
    try:
        u = urllib.parse.urlsplit(url or "")
        return u.netloc.rpartition("@")[2].lower() if u.scheme.lower() == "https" else None
    except ValueError:
        return None


class Viewer:
    def __init__(self, sources: list[Source], actions=True, refresh_minutes=5.0, registry: Path | None = None,
                 password: str | None = None):
        # self.sources is only ever replaced, never changed in place, so other threads can
        # keep iterating the list they have
        self.sources = list(sources)
        self.actions = actions  # may this page open OpenSCAD / Bambu Studio on this computer?
        # Where "+ Add workspace" saves; None: the page can't edit the list. The local viewer
        # edits freely; a server only with a password, and then only git repos.
        self.key = edit_key(password) if password and not actions else None
        self.registry = Path(registry) if registry and (actions or self.key) else None
        self.login_lock = threading.Lock()
        self.registry_error = None
        self.saved: list[Source] = []
        if self.registry:
            try:
                self.saved = sources_load(self.registry)
            except WorkspaceError as e:
                self.registry_error, self.registry = str(e), None
        # Tokens a repo added from a server's page may use, each only for the host the
        # server's own config uses it with (so the page can't send one anywhere else).
        self.tokens = sorted({(s.token_env, url_host(s.git)) for s in self.sources
                              if s.token_env and url_host(s.git)
                              and not any(same_place(s, r) for r in self.saved)})
        self.edit_lock = threading.Lock()
        self.refresh = max(0.5, refresh_minutes) * 60
        self.workspaces: dict[str, Workspace] = {}
        self.errors: dict[str, str] = {}
        self.lock = threading.RLock()       # guards workspaces / errors
        self.build_lock = threading.Lock()  # one OpenSCAD render at a time
        self.sync_lock = threading.Lock()
        self.mesh_cache = {}  # 3mf path -> (mtime, parsed entries)
        self.watcher = Watcher(self)
        self.load_workspaces()

    # ---- workspaces
    def load_workspaces(self, only: Source | None = None):
        with self.lock:
            for s in self.sources:
                if only is not None and s is not only:
                    continue
                try:
                    self.workspaces[s.id] = s.workspace()
                    self.errors.pop(s.id, None)
                except WorkspaceError as e:
                    self.workspaces.pop(s.id, None)
                    # a failed download says more than "not downloaded yet"
                    self.errors[s.id] = s.error or str(e)

    def git_sources(self):
        return [s for s in self.sources if s.git]

    def sync(self, sources=None) -> list[str]:
        """Pull git workspaces; returns the ids that changed."""
        changed = []
        with self.sync_lock:
            for s in sources if sources is not None else self.git_sources():
                if s.sync() or s.id not in self.workspaces:
                    self.load_workspaces(only=s)
                    changed.append(s.id)
                elif s.error:
                    with self.lock:
                        self.errors[s.id] = s.error
        if changed:
            self.watcher.notify([f"{i}:*" for i in changed])
        return changed

    # ---- editing the list (freely in the local viewer, with a password on a server)
    @property
    def editable(self) -> bool:
        return self.registry is not None

    def may_edit(self, key: str | None) -> bool:
        if not self.editable:
            return False
        return self.key is None or hmac.compare_digest((key or "").encode(), self.key.encode())

    def login(self, password: str) -> str | None:
        """The key for a correct password. One try at a time, and a wrong one costs a second."""
        if not self.editable or self.key is None:
            raise PermissionError("this viewer has no password")
        with self.login_lock:
            if self.may_edit(edit_key(password)):
                return self.key
            time.sleep(1)
        return None

    def _check_server_repo(self, target: str, token_env: str | None):
        """What may be added from a server's page: git repos over http(s), and the server's
        tokens only for the host they belong to."""
        if any(c.isspace() or ord(c) < 32 or c == "\\" for c in target):
            raise ValueError("that isn't a web address")
        u = urllib.parse.urlsplit(target)
        if u.scheme.lower() not in ("https", "http") or not u.hostname:
            raise ValueError("give the repo's https:// address")
        if "@" in u.netloc:
            raise ValueError("leave the login out of the address (a private repo can use the server's token)")
        if token_env and (token_env, url_host(target)) not in self.tokens:
            raise ValueError(f"the server has no token called {token_env} for {u.hostname}")

    def removable(self, s: Source) -> bool:
        return self.editable and any(sources.same_place(s, r) for r in self.saved)

    def _need_editable(self):
        if not self.editable:
            raise PermissionError(self.registry_error or "this viewer can't change its list of workspaces")

    def add_source(self, target: str, name=None, branch=None, subdir=None, token_env=None) -> Source:
        """Add a folder or git repo to the page and to this computer's saved list. A git repo
        is downloaded first; nothing is saved unless it turns out to be a workspace."""
        self._need_editable()
        target = (target or "").strip()
        if not target:
            raise ValueError("give a folder or a git URL")
        clean = lambda v: (v or "").strip() or None  # noqa: E731
        if not self.actions:
            self._check_server_repo(target, clean(token_env))
        src = sources.make_source(target, name=clean(name), branch=clean(branch), subdir=clean(subdir),
                                  token_env=clean(token_env))
        with self.edit_lock:
            for s in self.sources:
                if sources.same_place(s, src):
                    raise ValueError(f"already in the list as {s.name!r}")
                if s.id == src.id:
                    raise ValueError(f"there is already a workspace called {s.name!r}: give this one another name")
            saved = sources_load(self.registry)
            clash = next((s for s in saved if s.id == src.id or sources.same_place(s, src)), None)
            if clash:
                raise ValueError(f"{clash.name!r} in {self.registry} already has that name or place")
            if src.git:
                sources.remove_clone(src)  # a leftover copy under the same name
                if not src.sync():
                    sources.remove_clone(src)
                    if "could not read Username" in (src.error or ""):
                        raise ValueError("that repo is private or doesn't exist (check the address; "
                                         "a private one needs a token)")
                    raise ValueError(src.error or "the download failed")
            try:
                ws = src.workspace()
            except WorkspaceError as e:
                sources.remove_clone(src)
                hint = " (is the workspace in a folder inside the repo? say which under More options)" if src.git else ""
                raise ValueError(f"{e}{hint}") from None
            try:
                sources.save(saved + [src], self.registry)
            except OSError as e:
                sources.remove_clone(src)
                raise ValueError(f"can't save the list in {self.registry} ({e.strerror or e})") from None
            with self.lock:
                self.saved = saved + [src]
                self.sources = self.sources + [src]
                self.workspaces[src.id] = ws
                self.errors.pop(src.id, None)
        self.watcher.notify([f"{src.id}:*"])
        return src

    def remove_source(self, ws_id: str) -> Source:
        """Take a workspace off the page and out of the saved list. Folders are left alone;
        a git workspace's downloaded copy is deleted."""
        self._need_editable()
        with self.edit_lock:
            src = next((s for s in self.sources if s.id == ws_id), None)
            if src is None:
                raise ValueError(f"unknown workspace: {ws_id}")
            if not self.removable(src):
                raise ValueError(f"{src.name} isn't in the saved list (it's " +
                                 ("the folder `wb view` runs in, or named on its command line)" if self.actions
                                  else "in the server's own config file)"))
            saved = [s for s in sources_load(self.registry) if not sources.same_place(s, src)]
            sources.save(saved, self.registry)
            with self.lock:
                self.saved = saved
                self.sources = [s for s in self.sources if s is not src]
                self.workspaces.pop(src.id, None)
                self.errors.pop(src.id, None)
            if src.git:
                sources.remove_clone(src)
        self.watcher.notify([f"{src.id}:*"])
        return src

    def browse(self, path: str | None) -> dict:
        """The folders inside one folder of this computer, marking workspaces, for the
        folder picker of "+ Add workspace"."""
        self._need_editable()
        if not self.actions:
            raise PermissionError("a server's folders can't be browsed")
        here = Path(path).expanduser() if path else self._start_folder()
        try:
            here = here.resolve()
        except OSError:
            pass
        if not here.is_dir():
            raise ValueError(f"not a folder: {here}")
        dirs, error = [], None
        try:
            with os.scandir(here) as it:
                for e in it:
                    if e.name.startswith((".", "$")) or e.name == "__pycache__":
                        continue
                    try:
                        if e.is_dir():
                            dirs.append(e)
                    except OSError:
                        continue
        except OSError as e:
            error = f"can't look inside this folder ({e.strerror or e})"
        dirs.sort(key=lambda e: e.name.lower())
        items = []
        for e in dirs[:2000]:
            item = {"name": e.name, "path": e.path, "workspace": False}
            try:
                if os.path.exists(os.path.join(e.path, CONFIG)):
                    item.update(workspace=True, printer=Workspace(Path(e.path)).printer_name())
            except (OSError, WorkspaceError, ValueError):
                pass
            items.append(item)
        parent = here.parent if here.parent != here else None
        is_ws = (here / CONFIG).exists()
        return {"path": str(here), "parent": str(parent) if parent else None, "workspace": is_ws,
                "name": here.name or str(here), "dirs": items, "error": error, "places": self._places()}

    def _start_folder(self) -> Path:
        # next to the first folder workspace on the page (likely where the others are), else home
        for s in self.sources:
            if s.path:
                parent = Path(s.path).expanduser().parent
                if parent.is_dir():
                    return parent
        return Path.home()

    def _places(self) -> list[dict]:
        out, seen = [], set()

        def add(label, p):
            p = Path(p)
            if str(p) not in seen and p.is_dir():
                seen.add(str(p))
                out.append({"label": label, "path": str(p)})

        add("Home", Path.home())
        for s in self.sources:
            if s.path:
                parent = Path(s.path).expanduser().parent
                add(parent.name or str(parent), parent)
        if sys.platform == "win32":
            for letter in "CDEFGHIJKLMNOPQRSTUVWXYZ":
                add(f"{letter}:", f"{letter}:\\")
        else:
            add("/", "/")
        return out

    def get(self, ws_id: str) -> Workspace:
        with self.lock:
            if ws_id not in self.workspaces:
                raise ValueError(f"unknown or unavailable workspace: {ws_id}")
            return self.workspaces[ws_id]

    # ---- models
    def list_models(self, ws: Workspace):
        models = []
        for src in ws.model_files():
            parts = parts_of(src)
            views = [{"id": "all", "label": "Print layout" if parts else "Model"}]
            views += [{"id": f"part:{p}", "label": p} for p in parts]
            if has_assembly(src):
                views.insert(0, {"id": "assembly", "label": "Assembly"})
            models.append({"file": ws.rel(src), "project": src.parent.name, "name": src.stem, "views": views})
        return models

    def info(self, key: str | None = None):
        """Everything the page shows. `key`: the browser's edit key, if it has one."""
        may_edit = self.may_edit(key)
        out = []
        for s in self.sources:
            with self.lock:
                ws = self.workspaces.get(s.id)
                error = self.errors.get(s.id) or s.error
            item = {"id": s.id, "name": s.name, "kind": s.kind, "location": s.location,
                    "synced": s.synced_at, "head": s.head, "error": error,
                    "printer": None, "bed": None, "models": []}
            if ws is not None:
                try:
                    item.update(printer=ws.printer_name(), bed=ws.bed_size(), models=self.list_models(ws))
                except OSError as e:
                    item["error"] = str(e)
            item["removable"] = may_edit and self.removable(s)
            out.append(item)
        return {"workspaces": out, "actions": self.actions, "version": __version__,
                "refreshMinutes": self.refresh / 60, "hasGit": bool(self.git_sources()),
                "editable": may_edit, "registry": str(self.registry) if may_edit else None,
                "locked": self.editable and not may_edit,  # the password unlocks editing
                "folders": may_edit and self.actions,      # folders can be added, not just repos
                "tokens": [{"env": e, "host": h} for e, h in self.tokens] if may_edit and not self.actions else []}

    def resolve_model(self, ws_id: str, rel_file: str):
        ws = self.get(ws_id)
        src = (ws.root / rel_file).resolve()
        if not src.is_relative_to(ws.projects) or not ws.is_model(src) or not src.exists():
            raise ValueError(f"not a model: {rel_file}")
        return ws, src

    def build(self, ws: Workspace, src: Path, view: str):
        """Render one view to 3MF. Returns (path or None, ok, messages, seconds, cached)."""
        cache = ws.cache / "viewer"
        key = ws.rel(src).replace("/", "__") + "__" + view.replace(":", "-")
        out = cache / f"{key}.3mf"
        deps = cache / f"{key}.d"
        cache.mkdir(parents=True, exist_ok=True)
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
            ok, msgs, _ = build.run_openscad(ws, src, tmp, extra=extra, part=part, deps=deps)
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
    def open_in(self, what: str, ws: Workspace, src: Path):
        out = io.StringIO()
        try:
            with redirect_stdout(out):
                if what == "gui":
                    apps.open_in_openscad(src, ws.scad_env())
                else:
                    ok, path = build.export_print_layout_3mf(ws, src)
                    if not ok:
                        return False, out.getvalue()
                    apps.open_in_bambu(path)
        except (OSError, RuntimeError, ValueError) as e:
            return False, (out.getvalue() + str(e))[-2000:]
        return True, out.getvalue()[-2000:]


class Watcher(threading.Thread):
    """Bumps `version` whenever a .scad file in a folder workspace changes, and pulls git
    workspaces every few minutes. `changed` holds "workspace-id:path" entries
    ("workspace-id:*" when a whole workspace changed)."""

    def __init__(self, viewer: Viewer):
        super().__init__(daemon=True)
        self.viewer = viewer
        self.version = 0
        self.changed = []
        self.cond = threading.Condition()

    def notify(self, changed):
        with self.cond:
            self.version += 1
            self.changed = list(changed)
            self.cond.notify_all()

    def snapshot(self):
        snap = {}
        with self.viewer.lock:
            items = [(s.id, self.viewer.workspaces.get(s.id)) for s in self.viewer.sources if not s.git]
        for ws_id, ws in items:
            if ws is None:
                continue
            files = []
            for base in (ws.projects, ws.lib):
                if base.is_dir():
                    files += base.rglob("*.scad")
            files.append(ws.printer_file)
            for p in files:
                try:
                    snap[(ws_id, p)] = p.stat().st_mtime
                except OSError:
                    pass
        return snap

    def run(self):
        last = self.snapshot()
        next_sync = time.time() + self.viewer.refresh
        while True:
            time.sleep(0.5)
            snap = self.snapshot()
            if snap != last:
                ws_of = {k[0]: self.viewer.workspaces.get(k[0]) for k in set(snap) | set(last)}
                changed = sorted({f"{k[0]}:{ws_of[k[0]].rel(k[1]) if ws_of[k[0]] else k[1]}"
                                  for k in set(snap) | set(last) if snap.get(k) != last.get(k)})
                last = snap
                self.notify(changed)
            if self.viewer.git_sources() and time.time() >= next_sync:
                next_sync = time.time() + self.viewer.refresh
                threading.Thread(target=self.viewer.sync, daemon=True).start()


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

    def _host_ok(self) -> bool:
        """The local viewer only answers requests addressed to this computer, so a website
        that points its own name at 127.0.0.1 (DNS rebinding) can't use it."""
        if not self.viewer.actions:
            return True
        host = self.headers.get("Host")
        if not host:
            return True
        try:
            return (urllib.parse.urlsplit("//" + host).hostname or "") in LOCAL_HOSTS
        except ValueError:
            return False

    @property
    def _key(self) -> str | None:
        return self.headers.get("X-Viewer-Key")

    def _json_body(self) -> dict:
        n = int(self.headers.get("Content-Length") or 0)
        if n > 64_000:
            raise ValueError("request too large")
        try:
            data = json.loads(self.rfile.read(n) or b"{}")
        except ValueError:
            raise ValueError("bad request") from None
        if not isinstance(data, dict):
            raise ValueError("bad request")
        return data

    def _ws_id(self, q):
        if q.get("ws"):
            return q["ws"]
        with self.viewer.lock:
            if not self.viewer.workspaces:
                raise ValueError("no workspaces available")
            return next(iter(self.viewer.workspaces))

    def do_GET(self):
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        if not self._host_ok():
            return self.send_json({"error": "forbidden"}, 403)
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
                self.send_json(self.viewer.info(self._key))
            elif url.path == "/api/health":
                info = self.viewer.info()
                ready = [w["id"] for w in info["workspaces"] if not w["error"]]
                problem = apps.openscad_problem()
                self.send_json({"ok": not problem, "openscad": apps.openscad_version(), "problem": problem,
                                "workspaces": ready, "errors": {w["id"]: w["error"] for w in info["workspaces"]
                                                                if w["error"]}},
                               200 if not problem else 503)
            elif url.path == "/api/mesh":
                ws, src = self.viewer.resolve_model(self._ws_id(q), q.get("file", ""))
                view = q.get("view", "all")
                path, ok, msgs, dt, cached = self.viewer.build(ws, src, view)
                entries = self.viewer.parse_3mf(path) if path else []
                self.send_json({"ok": ok, "messages": msgs, "seconds": round(dt, 2),
                                "cached": cached, "stale": bool(path) and not ok,
                                "entries": entries})
            elif url.path == "/api/events":
                self.events()
            elif url.path == "/api/browse":
                self.send_json(self.viewer.browse(q.get("path")))
            else:
                self.send_json({"error": "not found"}, 404)
        except PermissionError as e:
            self.send_json({"error": str(e)}, 403)
        except build.OpenSCADMissing as e:
            self.send_json({"error": str(e)}, 500)
        except ValueError as e:
            self.send_json({"error": str(e)}, 400)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass

    def do_POST(self):
        # The custom header forces a CORS preflight, which this server never approves,
        # so other websites cannot trigger these.
        if self.headers.get("X-Viewer") != "1" or not self._host_ok():
            return self.send_json({"error": "forbidden"}, 403)
        url = urllib.parse.urlparse(self.path)
        q = dict(urllib.parse.parse_qsl(url.query))
        if url.path == "/api/login":
            try:
                key = self.viewer.login(str(self._json_body().get("password") or ""))
            except PermissionError as e:
                return self.send_json({"error": str(e)}, 403)
            except ValueError as e:
                return self.send_json({"error": str(e)}, 400)
            if not key:
                return self.send_json({"error": "wrong password"}, 401)
            return self.send_json({"ok": True, "key": key})
        if url.path in ("/api/workspaces/add", "/api/workspaces/remove"):
            try:
                if self.viewer.editable and not self.viewer.may_edit(self._key):
                    raise PasswordNeeded("this needs the server's password")
                if url.path.endswith("/add"):
                    b = self._json_body()
                    src = self.viewer.add_source(b.get("target"), name=b.get("name"), branch=b.get("branch"),
                                                 subdir=b.get("subdir"), token_env=b.get("token_env"))
                else:
                    src = self.viewer.remove_source(q.get("ws", ""))
            except PasswordNeeded as e:
                return self.send_json({"error": str(e)}, 401)
            except PermissionError as e:
                return self.send_json({"error": str(e)}, 403)
            except (ValueError, WorkspaceError, OSError) as e:
                return self.send_json({"error": str(e)}, 400)
            return self.send_json({"ok": True, "id": src.id, "name": src.name, **self.viewer.info(self._key)})
        if url.path == "/api/sync":
            changed = self.viewer.sync()
            return self.send_json({"ok": True, "changed": changed, **self.viewer.info(self._key)})
        what = {"/api/open-gui": "gui", "/api/open-bambu": "bambu"}.get(url.path)
        if not what:
            return self.send_json({"error": "not found"}, 404)
        if not self.viewer.actions:
            return self.send_json({"error": "forbidden"}, 403)
        try:
            ws, src = self.viewer.resolve_model(self._ws_id(q), q.get("file", ""))
        except ValueError as e:
            return self.send_json({"error": str(e)}, 400)
        ok, output = self.viewer.open_in(what, ws, src)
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


class DualStackServer(Server):
    """Listens on IPv6 and IPv4 at once (for --host 0.0.0.0 or ::)."""
    address_family = socket.AF_INET6

    def server_bind(self):
        try:
            self.socket.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 0)
        except (OSError, AttributeError):
            pass
        super().server_bind()


def open_server(host: str, port: int) -> Server:
    """A server on host:port. "Every address" means IPv6 and IPv4 together when the
    machine has IPv6 (otherwise a client reaching localhost as ::1 gets cut off)."""
    if host in ("0.0.0.0", "::") and socket.has_ipv6:
        try:
            return DualStackServer(("::", port), Handler)
        except OSError:
            if host == "::":
                raise
    return Server((host, port), Handler)


def serve(sources: list[Source], port=8765, host="127.0.0.1", open_browser=True, read_only=False,
          refresh_minutes=5.0, exact_port=False, registry: Path | None = None,
          password: str | None = None) -> int:
    problem = apps.openscad_problem()
    if problem:
        print(f"warning: {problem}", file=sys.stderr)
    local = host in ("127.0.0.1", "localhost", "::1")
    viewer = Viewer(sources, actions=local and not read_only, refresh_minutes=refresh_minutes, registry=registry,
                    password=password)
    if viewer.git_sources():
        print(f"downloading {len(viewer.git_sources())} git workspace(s)…", flush=True)
        viewer.sync()
    server = None
    for p in ([port] if exact_port else range(port, port + 20)):
        try:
            server = open_server(host, p)
            break
        except OSError:
            continue
    if server is None:
        print(f"port {port} is busy" if exact_port else f"no free port from {port}", file=sys.stderr)
        return 1
    server.viewer = viewer
    viewer.watcher.start()
    shown = "localhost" if local or host in ("0.0.0.0", "::") else host
    url = f"http://{shown}:{server.server_port}/"
    print(f"3D viewer at {url}  (Ctrl-C to stop)", flush=True)
    for s in sources:
        err = viewer.errors.get(s.id) or s.error
        state = f"  !! {err}" if err else ""
        print(f"  {s.name:<20} {s.kind:<6} {s.location}{state}", flush=True)
    if not sources:
        print("  no workspaces yet: run it inside one, `wb link PATH_OR_GIT_URL`, or pass --config", flush=True)
    if not local:
        print("  listening beyond this computer: opening OpenSCAD / Bambu Studio from the page is off", flush=True)
    if viewer.editable:
        how = "asks for the password and" if viewer.key else "on the page"
        print(f"  \"+ Add workspace\" {how} saves to {viewer.registry}", flush=True)
    elif viewer.registry_error:
        print(f"  can't add workspaces from the page: {viewer.registry_error}", flush=True)
    if open_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print()
    return 0
