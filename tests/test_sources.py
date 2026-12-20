"""Linked workspaces: the per-computer list, git mirrors, and what `wb view` shows."""
import argparse
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openscad_workbench import cli, scaffold, sources  # noqa: E402
from openscad_workbench.workspace import WorkspaceError  # noqa: E402

HAS_GIT = shutil.which("git") is not None


def git(*args, cwd=None):
    subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.com", *args], cwd=cwd,
                   check=True, capture_output=True)


class TempConfig(unittest.TestCase):
    """A scratch config + cache folder and one workspace, "mine"."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)
        self.env = mock.patch.dict(os.environ, {"WB_CONFIG_DIR": str(self.dir / "cfg"),
                                                "WB_CACHE_DIR": str(self.dir / "cache")})
        self.env.start()
        self.mine = self.dir / "mine"
        scaffold.init_workspace(self.mine, "bambu-p1s", name="mine")

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()


class SourcesTest(TempConfig):

    def test_url_or_folder(self):
        self.assertTrue(sources.is_git_url("https://github.com/a/b.git"))
        self.assertTrue(sources.is_git_url("git@github.com:a/b.git"))
        self.assertTrue(sources.is_git_url("https://github.com/a/b"))
        self.assertFalse(sources.is_git_url(str(self.mine)))
        self.assertEqual(sources.make_source("https://github.com/a/x1c-models.git").name, "x1c-models")
        self.assertEqual(sources.make_source("git@github.com:a/b.git", subdir="models/x1c").name, "x1c")
        self.assertEqual(sources.make_source(str(self.mine)).name, "mine")
        with self.assertRaises(WorkspaceError):
            sources.make_source(str(self.dir))  # not a workspace

    def test_redact(self):
        self.assertEqual(sources.redact("https://me:secret@github.com/a/b.git"), "https://github.com/a/b.git")

    def test_save_and_load(self):
        srcs = [sources.Source(name="mine", path=str(self.mine)),
                sources.Source(name='odd "name"', git="https://example.com/r.git", branch="dev",
                               subdir="ws", token_env="TOKEN")]
        sources.save(srcs)
        back = sources.load()
        self.assertEqual(back, srcs)
        self.assertEqual(sources.find_named("odd-name").branch, "dev")

    def test_unique_names(self):
        srcs = sources.unique_names([sources.Source(name="a", path="/x"), sources.Source(name="A", path="/y")])
        self.assertEqual([s.name for s in srcs], ["a", "A-2"])

    def test_bad_file(self):
        sources.registry_file().parent.mkdir(parents=True)
        sources.registry_file().write_text("[[workspace]]\nname = 'x'\n", encoding="utf-8")
        with self.assertRaises(WorkspaceError):
            sources.load()

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_git_mirror(self):
        friend = self.dir / "friend"
        scaffold.init_workspace(friend, "bambu-x1c", name="friend")
        git("init", "-q", "-b", "main", cwd=friend)
        git("add", "-A", cwd=friend)
        git("commit", "-q", "-m", "one", cwd=friend)
        src = sources.make_source(friend.as_uri())
        self.assertEqual(src.kind, "git")
        with self.assertRaises(WorkspaceError):
            src.workspace()  # not downloaded yet
        self.assertTrue(src.sync(), src.error)
        ws = src.workspace()
        self.assertEqual(ws.printer_name(), "Bambu Lab X1 Carbon")
        self.assertTrue(ws.cache.is_relative_to(sources.cache_dir()))  # not inside the mirror
        self.assertFalse(src.sync())  # nothing new
        scaffold.new_project(ws.__class__(friend), "phone stand")
        git("add", "-A", cwd=friend)
        git("commit", "-q", "-m", "two", cwd=friend)
        self.assertTrue(src.sync(), src.error)
        self.assertEqual(len(src.workspace().model_files()), 2)
        bad = sources.Source(name="gone", git=(self.dir / "nope").as_uri())
        self.assertFalse(bad.sync())
        self.assertTrue(bad.error.startswith("git: fatal:"), bad.error)
        # the viewer shows that cause, not just "not downloaded yet"
        from openscad_workbench.viewer import Viewer
        v = Viewer([bad], actions=False)
        v.sync()
        self.assertIn("fatal:", v.info()["workspaces"][0]["error"])

    def test_view_sources(self):
        other = self.dir / "other"
        scaffold.init_workspace(other, "bambu-a1", name="other")
        sources.save([sources.Source(name="other", path=str(other)),
                      sources.Source(name="mine-again", path=str(self.mine))])
        args = argparse.Namespace(workspace=str(self.mine), config=None, only=False, targets=[])
        names = [s.name for s in cli.view_sources(args)]
        self.assertEqual(names, ["mine", "other"])  # the linked copy of the current one is skipped
        args.only = True
        self.assertEqual([s.name for s in cli.view_sources(args)], ["mine"])
        cfg = self.dir / "server.toml"
        sources.save([sources.Source(name="srv", path=str(other))], cfg)
        args = argparse.Namespace(workspace=None, config=str(cfg), only=False, targets=[])
        self.assertEqual([s.name for s in cli.view_sources(args)], ["srv"])


class EditFromPageTest(TempConfig):
    """"+ Add workspace" / remove on the local viewer page, saved in this computer's list."""

    def viewer(self, srcs=None, **kw):
        from openscad_workbench.viewer import Viewer
        kw.setdefault("registry", sources.registry_file())
        return Viewer(srcs if srcs is not None else [sources.Source(name="mine", path=str(self.mine))], **kw)

    def test_add_and_remove_folder(self):
        other = self.dir / "other"
        scaffold.init_workspace(other, "bambu-x1c", name="other")
        v = self.viewer()
        self.assertTrue(v.info()["editable"])
        self.assertFalse(v.info()["workspaces"][0]["removable"])  # the folder `wb view` runs in
        v.add_source(str(other))
        self.assertEqual([s.name for s in sources.load()], ["other"])  # saved in the list
        ws = {w["id"]: w for w in v.info()["workspaces"]}
        self.assertEqual(ws["other"]["printer"], "Bambu Lab X1 Carbon")
        self.assertTrue(ws["other"]["removable"])
        with self.assertRaisesRegex(ValueError, "already in the list"):
            v.add_source(str(other))
        with self.assertRaisesRegex(ValueError, "already in the list"):
            v.add_source(str(self.mine))
        with self.assertRaises(WorkspaceError):
            v.add_source(str(self.dir))  # not a workspace
        with self.assertRaisesRegex(ValueError, "isn't in the saved list"):
            v.remove_source("mine")
        v.remove_source("other")
        self.assertEqual(sources.load(), [])
        self.assertTrue(other.exists())  # a folder is only taken off the list
        self.assertEqual([w["id"] for w in v.info()["workspaces"]], ["mine"])

    def test_read_only_or_server_cannot_edit(self):
        for v in (self.viewer(actions=False), self.viewer(registry=None)):
            self.assertFalse(v.info()["editable"])
            with self.assertRaises(PermissionError):
                v.add_source(str(self.mine))
            with self.assertRaises(PermissionError):
                v.browse(None)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_add_git_repo(self):
        friend = self.dir / "friend"
        scaffold.init_workspace(friend, "bambu-x1c", name="friend")
        git("init", "-q", "-b", "main", cwd=friend)
        git("add", "-A", cwd=friend)
        git("commit", "-q", "-m", "one", cwd=friend)
        v = self.viewer()
        url = friend.as_uri()
        with self.assertRaisesRegex(ValueError, "fatal:"):
            v.add_source((self.dir / "nope").as_uri())
        self.assertEqual(sources.load(), [])  # nothing saved when the download fails
        with self.assertRaisesRegex(ValueError, "folder inside the repo"):
            v.add_source(url, name="wrong", subdir="models")
        self.assertFalse((self.dir / "cache" / "repos" / "wrong").exists())
        src = v.add_source(url, name="pal")
        self.assertTrue(src.clone_dir().exists())
        self.assertEqual(len(v.get("pal").model_files()), 1)
        v.remove_source("pal")
        self.assertFalse(src.clone_dir().exists())  # the downloaded copy goes too
        self.assertEqual(sources.load(), [])

    def test_browse(self):
        v = self.viewer()
        j = v.browse(str(self.dir))
        dirs = {d["name"]: d for d in j["dirs"]}
        self.assertTrue(dirs["mine"]["workspace"])
        self.assertEqual(dirs["mine"]["printer"], "Bambu Lab P1S")
        self.assertFalse(j["workspace"])
        self.assertTrue(v.browse(str(self.mine))["workspace"])
        self.assertEqual(Path(v.browse(None)["path"]), self.dir.resolve())  # starts next to the workspace
        with self.assertRaises(ValueError):
            v.browse(str(self.dir / "missing"))

    def test_only_requests_addressed_to_this_computer(self):
        import http.client
        import threading
        from openscad_workbench import viewer as vmod
        v = self.viewer()
        server = vmod.open_server("127.0.0.1", 0)
        server.viewer = v
        threading.Thread(target=server.serve_forever, daemon=True).start()
        try:
            port = server.server_address[1]

            def status(host, path="/api/models", method="GET"):
                c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
                c.request(method, path, headers={"Host": host, "X-Viewer": "1"})
                r = c.getresponse()
                r.read()
                c.close()
                return r.status

            self.assertEqual(status(f"localhost:{port}"), 200)
            self.assertEqual(status(f"127.0.0.1:{port}", "/api/browse"), 200)
            self.assertEqual(status(f"[::1]:{port}"), 200)
            self.assertEqual(status(f"evil.example:{port}"), 403)  # DNS rebinding
            self.assertEqual(status(f"evil.example:{port}", "/api/workspaces/remove?ws=mine", "POST"), 403)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
