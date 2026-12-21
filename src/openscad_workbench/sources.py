"""Linked workspaces: other folders and git repos the viewer (and `-C NAME`) can use.

Each computer keeps its own list in workspaces.toml in the config folder
(`wb link` / `wb unlink` / `wb links` edit it; WB_CONFIG_DIR moves it):

    [[workspace]]
    name = "3d-models"
    path = "/Users/me/Development/3d-models"

    [[workspace]]
    name = "friend"
    git = "https://github.com/friend/x1c-models.git"
    branch = "main"              # optional: default branch otherwise
    subdir = "models"            # optional: the workspace is a folder inside the repo
    token_env = "FRIEND_TOKEN"   # optional: environment variable holding a token for a private repo

A server can use its own list with `wb view --config FILE` (same format).
Git workspaces are cloned (shallow) into the cache folder (WB_CACHE_DIR moves it) and
pulled again every few minutes by the viewer, or now with `wb sync`. Those copies are
read-only mirrors: anything changed in them is overwritten on the next pull.
"""
from __future__ import annotations

import base64
import os
import re
import subprocess
import sys
import time
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from .workspace import CONFIG, Workspace, WorkspaceError, read_text

GIT_RE = re.compile(r"^(https?://|ssh://|git@|file://)|\.git/?$")


def config_dir() -> Path:
    if os.environ.get("WB_CONFIG_DIR"):
        return Path(os.environ["WB_CONFIG_DIR"]).expanduser()
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        return Path(os.environ["APPDATA"]) / "openscad-workbench"
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "openscad-workbench"


def cache_dir() -> Path:
    if os.environ.get("WB_CACHE_DIR"):
        return Path(os.environ["WB_CACHE_DIR"]).expanduser()
    if sys.platform == "win32" and os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "openscad-workbench" / "cache"
    return Path(os.environ.get("XDG_CACHE_HOME") or Path.home() / ".cache") / "openscad-workbench"


def registry_file() -> Path:
    return config_dir() / "workspaces.toml"


def added_file() -> Path:
    """Where a server started with --config keeps the repos added from its page (the
    --config file itself is written by hand, and often mounted read-only)."""
    if os.environ.get("WB_ADDED_FILE"):
        return Path(os.environ["WB_ADDED_FILE"]).expanduser()
    return config_dir() / "added-workspaces.toml"


def slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-") or "workspace"


def is_git_url(text: str) -> bool:
    return bool(GIT_RE.search(text)) and not Path(text).expanduser().exists()


def redact(url: str) -> str:
    """A git URL without any user:password@ part, safe to show."""
    return re.sub(r"//[^/@]+@", "//", url)


@dataclass
class Source:
    name: str
    path: str | None = None        # a local folder
    git: str | None = None         # or a git repo URL
    branch: str | None = None
    subdir: str | None = None
    token_env: str | None = None
    # runtime state (not saved)
    error: str | None = field(default=None, compare=False)
    synced_at: float | None = field(default=None, compare=False)
    head: str | None = field(default=None, compare=False)

    @property
    def id(self) -> str:
        return slug(self.name)

    @property
    def kind(self) -> str:
        return "git" if self.git else "folder"

    @property
    def location(self) -> str:
        return redact(self.git) if self.git else str(self.path)

    def clone_dir(self) -> Path:
        return cache_dir() / "repos" / self.id

    def root(self) -> Path:
        if self.git:
            base = self.clone_dir()
            return base / self.subdir if self.subdir else base
        return Path(self.path).expanduser()

    def workspace(self) -> Workspace:
        root = self.root()
        if not (root / CONFIG).exists():
            if self.git and not (self.clone_dir() / ".git").exists():
                raise WorkspaceError(f"{self.name}: not downloaded yet (run `wb sync {self.name}`)")
            raise WorkspaceError(f"{self.name}: no {CONFIG} in {root}")
        ws = Workspace(root)
        ws.name = self.name
        # git mirrors get overwritten by pulls, and a server may mount folders read-only:
        # keep those build caches in the cache folder instead
        if self.git or not os.access(root, os.W_OK):
            ws.cache = cache_dir() / "builds" / self.id
        return ws

    # ---- git
    def _git_env(self):
        return dict(os.environ, GIT_TERMINAL_PROMPT="0")

    def _auth(self) -> list[str]:
        token = os.environ.get(self.token_env) if self.token_env else None
        if not token:
            return []
        basic = base64.b64encode(f"x-access-token:{token}".encode()).decode()
        return ["-c", f"http.extraHeader=Authorization: Basic {basic}"]

    def _run(self, *args, cwd=None) -> subprocess.CompletedProcess:
        return subprocess.run(["git", *self._auth(), *args], cwd=cwd, env=self._git_env(),
                              capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=300)

    def sync(self) -> bool:
        """Clone or update a git workspace. Returns True when the files changed.
        Records problems in .error instead of raising."""
        if not self.git:
            return False
        repo = self.clone_dir()
        try:
            if not (repo / ".git").exists():
                repo.parent.mkdir(parents=True, exist_ok=True)
                args = ["clone", "--depth", "1", "--no-tags"]
                if self.branch:
                    args += ["--branch", self.branch]
                proc = self._run(*args, "--", self.git, str(repo))
            else:
                ref = self.branch or "HEAD"
                proc = self._run("fetch", "--depth", "1", "--no-tags", "--", "origin", ref, cwd=repo)
                if proc.returncode == 0:
                    proc = self._run("reset", "--hard", "--quiet", "FETCH_HEAD", cwd=repo)
        except (OSError, subprocess.TimeoutExpired) as e:
            self.error = f"git: {e}"
            return False
        if proc.returncode != 0:
            lines = [ln.strip() for ln in (proc.stderr or proc.stdout).splitlines() if ln.strip()]
            # git ends with advice ("...and the repository exists."); the cause is the first fatal: line
            cause = next((ln for ln in lines if ln.startswith(("fatal:", "error:"))), lines[-1] if lines else "")
            self.error = redact(f"git: {cause}" if cause else f"git exited with {proc.returncode}")
            return False
        head = self._run("rev-parse", "--short", "HEAD", cwd=repo).stdout.strip()
        changed = head != self.head
        self.head, self.synced_at, self.error = head, time.time(), None
        return changed

    # ---- saving
    def to_toml(self) -> str:
        def q(s):
            return '"' + str(s).replace("\\", "\\\\").replace('"', '\\"') + '"'
        lines = ["[[workspace]]", f"name = {q(self.name)}"]
        for key in ("path", "git", "branch", "subdir", "token_env"):
            value = getattr(self, key)
            if value:
                lines.append(f"{key} = {q(value)}")
        return "\n".join(lines) + "\n"


def load(path: Path | None = None) -> list[Source]:
    """Sources from a workspaces.toml (default: this computer's list)."""
    path = Path(path) if path else registry_file()
    if not path.exists():
        return []
    try:
        data = tomllib.loads(read_text(path))
    except tomllib.TOMLDecodeError as e:
        raise WorkspaceError(f"{path}: {e}") from None
    out = []
    for i, item in enumerate(data.get("workspace", [])):
        if not (item.get("path") or item.get("git")):
            raise WorkspaceError(f"{path}: workspace #{i + 1} needs path or git")
        name = item.get("name") or _default_name(item.get("path") or item.get("git"), item.get("subdir"))
        out.append(Source(name=name, path=item.get("path"), git=item.get("git"), branch=item.get("branch"),
                          subdir=item.get("subdir"), token_env=item.get("token_env")))
    return out


def save(sources: list[Source], path: Path | None = None) -> Path:
    path = Path(path) if path else registry_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    head = ("# Workspaces the openscad-workbench viewer shows (and `wb -C NAME` finds).\n"
            "# Edit with `wb link`, `wb unlink`, or by hand.\n\n")
    if path == added_file():
        head = "# Repos added from the viewer's page (+ Add workspace); the page rewrites this file.\n\n"
    # write a new file, then swap it in: a crash halfway can't lose the list
    target = path.resolve()
    tmp = target.with_name(target.name + ".tmp")
    tmp.write_text(head + "\n".join(s.to_toml() for s in sources), encoding="utf-8", newline="\n")
    os.replace(tmp, target)
    return path


def _default_name(location: str, subdir: str | None = None) -> str:
    if subdir:
        return Path(subdir.rstrip("/\\")).name
    base = re.sub(r"\.git/?$", "", location.rstrip("/\\"))
    return re.split(r"[/\\:]", base)[-1] or "workspace"


def make_source(target: str, name=None, branch=None, subdir=None, token_env=None) -> Source:
    """A Source for a folder path or a git URL typed by the user."""
    if is_git_url(target):
        # git would read these as options
        if target.startswith("-") or (branch or "").startswith("-"):
            raise ValueError("a git URL or branch can't start with '-'")
        parts = re.split(r"[/\\]", subdir or "")
        if ".." in parts or (subdir and (parts[0] == "" or ":" in parts[0])):
            raise ValueError("the folder inside the repo has to be a path inside it, like models/x1c")
        return Source(name=name or _default_name(target, subdir), git=target, branch=branch,
                      subdir=subdir, token_env=token_env)
    root = Path(target).expanduser().resolve()
    if not (root / CONFIG).exists():
        raise WorkspaceError(f"{root} is not a workspace (no {CONFIG}); `wb init` makes one")
    ws = Workspace(root)
    return Source(name=name or ws.name, path=str(root))


def unique_names(sources: list[Source]) -> list[Source]:
    """Give sources with the same id distinct names (name, name-2, ...)."""
    seen = {}
    for s in sources:
        n = seen.get(s.id, 0)
        seen[s.id] = n + 1
        if n:
            s.name = f"{s.name}-{n + 1}"
    return sources


def _norm_git(url: str) -> str:
    return re.sub(r"(\.git)?/*$", "", redact(url.strip()))


def same_place(a: Source, b: Source) -> bool:
    """Do two sources show the same workspace (whatever they are called)?"""
    if a.git and b.git:
        return (_norm_git(a.git) == _norm_git(b.git) and (a.branch or "") == (b.branch or "")
                and (a.subdir or "").strip("/\\") == (b.subdir or "").strip("/\\"))
    if a.path and b.path:
        try:
            return Path(a.path).expanduser().resolve() == Path(b.path).expanduser().resolve()
        except OSError:
            return False
    return False


def remove_clone(src: Source) -> bool:
    """Delete a git workspace's downloaded copy (only ever inside the cache's repos folder)."""
    import shutil
    import stat
    repo = src.clone_dir()
    base = (cache_dir() / "repos").resolve()
    if not src.git or not repo.exists() or not repo.resolve().is_relative_to(base) or repo.resolve() == base:
        return False

    def writable_retry(func, path, *_):  # git's object files are read-only on Windows
        os.chmod(path, stat.S_IWRITE)
        func(path)

    if sys.version_info >= (3, 12):
        shutil.rmtree(repo, onexc=writable_retry)
    else:
        shutil.rmtree(repo, onerror=writable_retry)
    return True


def find_named(name: str, path: Path | None = None) -> Source | None:
    for s in load(path):
        if s.id == slug(name) or s.name == name:
            return s
    return None
