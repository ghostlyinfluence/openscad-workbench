"""Tests for `wb video`. The real render at the end needs OpenSCAD, a browser and ffmpeg
(or GStreamer), and is skipped without them.

  python3 -m unittest discover -s tests -v
"""
import os
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from openscad_workbench import apps, video  # noqa: E402
from openscad_workbench.viewer import Handler, Server, Viewer  # noqa: E402


def can_encode() -> bool:
    try:
        return bool(video.encoder_command(Path("x.mp4"), 30))
    except video.VideoError:
        return False


class SizeTest(unittest.TestCase):
    def test_sizes(self):
        self.assertEqual(video.parse_size("1920x1080"), (1920, 1080))
        self.assertEqual(video.parse_size("1080X1920"), (1080, 1920))
        for bad in ("1920", "axb", "1921x1080", "10x10", "9000x1000", ""):
            with self.assertRaises(video.VideoError, msg=bad):
                video.parse_size(bad)


class CommandTest(unittest.TestCase):
    def test_ffmpeg_first_then_a_hint(self):
        with mock.patch.dict(os.environ, {"FFMPEG": "/opt/ffmpeg"}):
            cmd = video.encoder_command(Path("out.mp4"), 24)
        self.assertEqual((cmd[0], cmd[-1]), ("/opt/ffmpeg", "out.mp4"))
        self.assertIn("24", cmd)
        env = {k: v for k, v in os.environ.items() if k != "FFMPEG"}
        with mock.patch.dict(os.environ, env, clear=True), mock.patch.object(video.shutil, "which", return_value=None):
            with self.assertRaisesRegex(video.VideoError, "ffmpeg"):
                video.encoder_command(Path("out.mp4"), 24)

    def test_browsers_get_a_throwaway_profile(self):
        with tempfile.TemporaryDirectory() as tmp:
            fox = video.browser_command("/usr/bin/firefox", Path(tmp), "http://x/")
            self.assertIn("--headless", fox)
            self.assertIn(tmp, fox)
            self.assertIn("allow_scripts_to_close_windows", (Path(tmp) / "user.js").read_text(encoding="utf-8"))
            chrome = video.browser_command("/usr/bin/google-chrome", Path(tmp), "http://x/")
            self.assertIn(f"--user-data-dir={tmp}", chrome)

    def test_browser_override(self):
        with mock.patch.dict(os.environ, {"WB_BROWSER": sys.executable}):
            self.assertEqual(apps.browser_path(), sys.executable)
        with mock.patch.dict(os.environ, {"WB_BROWSER": "/no/such/browser"}):
            self.assertIsNone(apps.browser_path())


class FramesTest(unittest.TestCase):
    def serve(self, handler):
        server = Server(("127.0.0.1", 0), handler)
        server.viewer = Viewer([])
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        return server

    def post(self, server, path, body=b""):
        req = urllib.request.Request(f"http://127.0.0.1:{server.server_port}{path}", data=body, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                return r.status
        except urllib.error.HTTPError as e:
            e.close()
            return e.code

    def test_frames_need_the_key_and_the_right_order(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = self.serve(video.VideoHandler)
            job = server.job = video.Job(Path(tmp))
            self.assertEqual(self.post(server, "/api/video/frame?key=wrong&n=0&of=2", b"a"), 403)
            self.assertEqual(self.post(server, "/api/video/done"), 403)
            self.assertFalse(job.done.is_set())
            self.assertEqual(self.post(server, f"/api/video/frame?key={job.key}&n=0&of=2", b"a"), 200)
            self.assertEqual(self.post(server, f"/api/video/frame?key={job.key}&n=5&of=2", b"b"), 400)
            self.assertEqual(self.post(server, f"/api/video/frame?key={job.key}&n=1&of=2", b"b"), 200)
            self.assertEqual(self.post(server, f"/api/video/done?key={job.key}"), 200)
            self.assertTrue(job.done.is_set())
            self.assertIsNone(job.error)
            self.assertEqual([p.read_bytes() for p in sorted(Path(tmp).iterdir())], [b"a", b"b"])

    def test_a_failure_on_the_page_is_reported(self):
        with tempfile.TemporaryDirectory() as tmp:
            server = self.serve(video.VideoHandler)
            job = server.job = video.Job(Path(tmp))
            self.post(server, f"/api/video/fail?key={job.key}", b"no WebGL")
            self.assertEqual(job.error, "no WebGL")

    def test_the_viewer_has_no_frame_endpoint(self):
        self.assertEqual(self.post(self.serve(Handler), "/api/video/frame?key=&n=0&of=1", b"a"), 403)


@unittest.skipIf(apps.openscad_problem() or not apps.browser_path() or not can_encode(),
                 "needs OpenSCAD, a browser and ffmpeg")
class RenderTest(unittest.TestCase):
    def test_a_small_video(self):
        env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parents[1] / "src"))
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "ws"

            def run(*a, cwd=root):
                return subprocess.run([sys.executable, "-m", "openscad_workbench", *a], cwd=cwd, env=env,
                                      capture_output=True, text=True, encoding="utf-8")

            self.assertEqual(run("init", "ws", "--printer", "bambu-p1s", cwd=tmp).returncode, 0)
            model = root / "projects" / "stack" / "stack.scad"
            model.parent.mkdir()
            model.write_text("show_assembly = false;\n"
                             'if (show_assembly) { color("red") cube(20); color("blue") translate([0, 0, 21]) cube(10); }\n'
                             "else cube(20);\n", encoding="utf-8")
            r = run("video", str(model), "--size", "320x180", "--fps", "1", "-o", str(root / "stack.mp4"))
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertIn("(assembly)", r.stdout)
            data = (root / "stack.mp4").read_bytes()
            self.assertEqual(data[4:8], b"ftyp")
            self.assertGreater(len(data), 5000)
            self.assertEqual([p.name for p in root.glob("*.tmp.mp4")], [])
            r = run("video", str(model), "--view", "part:nope")
            self.assertNotEqual(r.returncode, 0)
            self.assertIn("assembly", r.stderr)


if __name__ == "__main__":
    unittest.main()
