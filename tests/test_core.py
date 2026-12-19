"""Tests that need only Python. Those that need OpenSCAD skip themselves when it is missing.

    python -m unittest discover -s tests -v
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openscad_workbench import apps, scaffold  # noqa: E402
from openscad_workbench.workspace import (  # noqa: E402
    KIT_SCAD, Workspace, WorkspaceError, find_workspace, parts_of, read_deps)


class DepsTest(unittest.TestCase):
    def parse(self, text):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "x.d"
            p.write_bytes(text.encode())
            return [str(d) for d in read_deps(p)]

    def test_unix_with_escaped_spaces(self):
        deps = self.parse("/Users/me/My Models/out.stl: /Users/me/My\\ Models/a.scad \\\n /lib/print.scad\n")
        self.assertEqual(deps, [str(Path("/Users/me/My Models/a.scad")), str(Path("/lib/print.scad"))])

    def test_windows_drive_letters_and_crlf(self):
        deps = self.parse("C:\\ws\\exports\\out.stl: C:\\ws\\a.scad \\\r\n C:\\Users\\me\\print.scad\r\n")
        self.assertEqual(len(deps), 2)
        self.assertTrue(deps[0].endswith("a.scad"))
        self.assertTrue(deps[1].endswith("print.scad"))

    def test_missing_file(self):
        self.assertIsNone(read_deps(Path("/definitely/not/here.d")))


class WorkspaceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "my models"
        scaffold.init_workspace(self.root, "bambu-x1c", name="friend")

    def tearDown(self):
        self.tmp.cleanup()

    def test_init_files(self):
        for f in ("workbench.toml", "printer.scad", "README.md", "CLAUDE.md", ".gitignore",
                  ".vscode/tasks.json", ".claude/launch.json", "projects/calibration-fit/calibration_fit.scad"):
            self.assertTrue((self.root / f).exists(), f)
        json.loads((self.root / ".vscode" / "tasks.json").read_text(encoding="utf-8"))
        self.assertIn("Bambu Lab X1 Carbon", (self.root / "README.md").read_text(encoding="utf-8"))

    def test_init_keeps_existing_files(self):
        (self.root / "printer.scad").write_text("// mine\n", encoding="utf-8")
        created, kept = scaffold.init_workspace(self.root, "bambu-p1s")
        self.assertIn("printer.scad", kept)
        self.assertEqual((self.root / "printer.scad").read_text(encoding="utf-8"), "// mine\n")

    def test_find_from_subfolder(self):
        sub = self.root / "projects" / "calibration-fit"
        ws = find_workspace(start=sub)
        self.assertEqual(ws.root, self.root.resolve())
        self.assertEqual(ws.name, "friend")

    def test_find_fails_outside(self):
        with tempfile.TemporaryDirectory() as other:
            with self.assertRaises(WorkspaceError):
                find_workspace(start=Path(other))

    def test_printer_and_bed(self):
        ws = Workspace(self.root)
        self.assertEqual(ws.printer_name(), "Bambu Lab X1 Carbon")
        self.assertEqual(ws.bed_size(), [256.0, 256.0, 250.0])

    def test_models_and_parts(self):
        ws = Workspace(self.root)
        models = ws.model_files()
        self.assertEqual([m.name for m in models], ["calibration_fit.scad"])
        self.assertEqual(parts_of(models[0]), ["plate", "peg"])
        self.assertEqual(ws.rel(models[0]), "projects/calibration-fit/calibration_fit.scad")

    def test_search_path_order(self):
        ws = Workspace(self.root)
        self.assertEqual(ws.search_path(), [ws.root, KIT_SCAD])
        (self.root / "lib").mkdir()
        self.assertEqual(Workspace(self.root).search_path()[0], self.root.resolve() / "lib")
        env = ws.scad_env({"OPENSCADPATH": "/extra"})
        self.assertTrue(env["OPENSCADPATH"].endswith(os.pathsep + "/extra"))

    def test_new_project(self):
        ws = Workspace(self.root)
        src = scaffold.new_project(ws, "Wall Hook v2")
        self.assertEqual(ws.rel(src), "projects/wall-hook-v2/wall_hook_v2.scad")
        with self.assertRaises(FileExistsError):
            scaffold.new_project(ws, "wall hook v2")


class ProfilesTest(unittest.TestCase):
    def test_every_profile_has_the_numbers(self):
        profiles = scaffold.printer_profiles()
        self.assertIn("bambu-p1s", profiles)
        self.assertIn("bambu-x1c", profiles)
        for pid in profiles:
            text = (KIT_SCAD / "printers" / f"{pid}.scad").read_text(encoding="utf-8")
            for name in ("PRINTER", "NOZZLE", "LINE", "LAYER", "BED", "CLEAR", "PRESS", "HOLE_COMP", "$fa", "$fs"):
                self.assertRegex(text, rf"(?m)^{name.replace('$', '[$]')}\s*=", f"{pid}: {name}")

    def test_bundled_bosl2(self):
        self.assertTrue((KIT_SCAD / "BOSL2" / "std.scad").exists())
        self.assertTrue((KIT_SCAD / "print.scad").exists())


class AppsTest(unittest.TestCase):
    def test_lookups_do_not_crash(self):
        apps.openscad_path()
        apps.bambu_command()
        apps.openscad_problem()

    def test_no_opengl_is_recognised(self):
        from openscad_workbench.build import no_opengl
        self.assertTrue(no_opengl(["ERROR: Framebuffer Objects not supported"]))
        self.assertTrue(no_opengl(["Can't create OpenGL OffscreenView. Code: 0"]))
        self.assertFalse(no_opengl(["ERROR: Parser error in file x.scad, line 3"]))


@unittest.skipIf(apps.openscad_problem(), "needs an OpenSCAD development snapshot")
class BuildTest(unittest.TestCase):
    def test_init_build_check(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"
            env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
            run = lambda *a: subprocess.run([sys.executable, "-m", "openscad_workbench", *a],  # noqa: E731
                                            cwd=tmp if a[0] == "init" else root, env=env,
                                            capture_output=True, text=True)
            self.assertEqual(run("init", "ws", "--printer", "bambu-p1s").returncode, 0)
            r = run("build")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertTrue((root / "projects" / "calibration-fit" / "exports" / "calibration_fit-peg.stl").exists())
            r = run("check")
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            # a broken model fails the check with a file/line message
            bad = root / "projects" / "bad" / "bad.scad"
            bad.parent.mkdir()
            bad.write_text("include <print.scad>\ncube(nope);\n", encoding="utf-8")
            r = run("check")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("projects/bad/bad.scad", r.stdout)


if __name__ == "__main__":
    unittest.main()
