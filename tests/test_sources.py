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


class SourcesTest(unittest.TestCase):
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


if __name__ == "__main__":
    unittest.main()
