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


class ServerEditTest(TempConfig):
    """Adding repos from a server's page: with a password, git over http(s) only."""
    PW = "correct horse"

    def setUp(self):
        super().setUp()
        from openscad_workbench import viewer
        self.vmod = viewer
        self.config = [sources.Source(name="mine", path=str(self.mine)),
                       sources.Source(name="private", git="https://github.com/me/private.git", token_env="GH_TOKEN")]
        self.added = self.dir / "data" / "added.toml"
        self.v = viewer.Viewer(self.config, actions=False, registry=self.added, password=self.PW)

    def test_off_without_password(self):
        v = self.vmod.Viewer(self.config, actions=False, registry=self.added)
        info = v.info("anything")
        self.assertFalse(info["editable"] or info["locked"])
        with self.assertRaises(PermissionError):
            v.login("anything")
        with self.assertRaises(PermissionError):
            v.add_source("https://github.com/a/b")

    def test_password_unlocks(self):
        locked = self.v.info()
        self.assertTrue(locked["locked"])
        self.assertFalse(locked["editable"])
        self.assertEqual((locked["registry"], locked["tokens"]), (None, []))
        with mock.patch.object(self.vmod.time, "sleep") as slept:
            self.assertIsNone(self.v.login("wrong"))
        slept.assert_called_once_with(1)
        key = self.v.login(self.PW)
        self.assertNotIn(self.PW, key)
        info = self.v.info(key)
        self.assertTrue(info["editable"])
        self.assertFalse(info["locked"] or info["folders"])
        self.assertEqual(info["tokens"], [{"env": "GH_TOKEN", "host": "github.com"}])
        self.assertTrue(self.v.info(key + "0")["locked"])
        with self.assertRaises(PermissionError):
            self.v.browse(None)  # a server's folders stay private, unlocked or not

    def test_only_safe_repos(self):
        for bad in (str(self.mine), self.mine.as_uri(), "git@github.com:a/b.git", "ssh://git@github.com/a/b",
                    "ext::sh -c id .git", "--upload-pack=id.git", "https://me:secret@github.com/a/b.git",
                    "https://github.com\\@evil.example/a.git", "https://github.com/a b.git"):
            with self.subTest(bad), self.assertRaises(ValueError), \
                    mock.patch.object(sources.Source, "sync", side_effect=AssertionError("tried to download")):
                self.v.add_source(bad)
        # the server's token only goes to the host its own config uses it with
        for url, env in (("https://evil.example/a.git", "GH_TOKEN"), ("http://github.com/a/b.git", "GH_TOKEN"),
                         ("https://github.com.evil.example/a.git", "GH_TOKEN"),
                         ("https://github.com/a/b.git", "WB_EDIT_PASSWORD")):
            with self.subTest(url), self.assertRaisesRegex(ValueError, "no token"):
                self.v.add_source(url, token_env=env)

    @unittest.skipUnless(HAS_GIT, "needs git")
    def test_added_repo_is_kept_apart_from_the_config(self):
        friend = self.dir / "friend"
        scaffold.init_workspace(friend, "bambu-x1c", name="friend")
        git("init", "-q", "-b", "main", cwd=friend)
        git("add", "-A", cwd=friend)
        git("commit", "-q", "-m", "one", cwd=friend)
        with mock.patch.object(self.v, "_check_server_repo"):  # stands in for an https:// address
            self.v.add_source(friend.as_uri(), name="friend")
        self.assertEqual([s.name for s in sources.load(self.added)], ["friend"])
        key = self.v.login(self.PW)
        self.assertEqual({w["id"]: w["removable"] for w in self.v.info(key)["workspaces"]},
                         {"mine": False, "private": False, "friend": True})
        self.assertFalse(any(w["removable"] for w in self.v.info()["workspaces"]))
        with self.assertRaisesRegex(ValueError, "server's own config"):
            self.v.remove_source("mine")
        # a restart shows the config's list plus the added ones
        names = [s.name for s in cli._with_added(self.config, self.added)]
        self.assertEqual(names, ["mine", "private", "friend"])
        self.added.write_text("not toml [", encoding="utf-8")
        with mock.patch("sys.stderr"):
            self.assertEqual(cli._with_added(self.config, self.added), self.config)

    def test_over_http(self):
        import http.client
        import json
        import threading
        server = self.vmod.open_server("127.0.0.1", 0)
        server.viewer = self.v
        threading.Thread(target=server.serve_forever, daemon=True).start()

        def post(path, body=None, **headers):
            c = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=20)
            c.request("POST", path, body=json.dumps(body or {}), headers={"Host": "3d.home", "X-Viewer": "1", **headers})
            r = c.getresponse()
            out = r.status, json.loads(r.read())
            c.close()
            return out

        try:
            with mock.patch.object(self.vmod.time, "sleep"):
                self.assertEqual(post("/api/login", {"password": "nope"})[0], 401)
            status, j = post("/api/login", {"password": self.PW})
            self.assertEqual(status, 200)
            self.assertEqual(post("/api/workspaces/add", {"target": "https://github.com/a/b"})[0], 401)
            self.assertEqual(post("/api/workspaces/remove?ws=mine")[0], 401)
            self.assertEqual(post("/api/workspaces/remove?ws=mine", **{"X-Viewer-Key": "bad"})[0], 401)
            self.assertEqual(post("/api/workspaces/remove?ws=mine", **{"X-Viewer-Key": j["key"]})[0], 400)
        finally:
            server.shutdown()
            server.server_close()

    def test_view_command(self):
        """What `wb view` passes on: a server gets the password (once), the local viewer ignores it."""
        cfg = self.dir / "server.toml"
        sources.save([sources.Source(name="srv", path=str(self.mine))], cfg)
        added = self.dir / "cfg" / "added-workspaces.toml"

        def run(password, *argv):
            with mock.patch.dict(os.environ, {"WB_EDIT_PASSWORD": password}), \
                    mock.patch.object(self.vmod, "serve", return_value=0) as serve, mock.patch("sys.stderr"):
                with self.assertRaises(SystemExit) as done:
                    cli.main(["view", "--no-open", "--config", str(cfg), *argv])
                self.assertEqual(done.exception.code, 0)
                self.assertNotIn("WB_EDIT_PASSWORD", os.environ)
            return serve.call_args.kwargs

        kw = run(self.PW, "--host", "0.0.0.0", "--read-only")
        self.assertEqual((kw["password"], kw["registry"]), (self.PW, added))
        self.assertFalse(run("short", "--host", "0.0.0.0")["password"])
        kw = run(self.PW)
        self.assertEqual((kw["password"], kw["registry"]), (None, cfg))


class GitArgumentsTest(unittest.TestCase):
    def test_nothing_git_would_read_as_an_option(self):
        for kw in ({"branch": "--upload-pack=id"}, {"subdir": "../../etc"}, {"subdir": "/etc"},
                   {"subdir": "a/../../b"}, {"subdir": "C:\\x"}):
            with self.subTest(kw), self.assertRaises(ValueError):
                sources.make_source("https://github.com/a/b.git", **kw)
        self.assertEqual(sources.make_source("https://github.com/a/b.git", subdir="models/x1c").subdir, "models/x1c")


if __name__ == "__main__":
    unittest.main()
