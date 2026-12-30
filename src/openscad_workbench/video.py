"""`wb video`: the viewer's demo tour as an MP4, drawn frame by frame.

The viewer's own "Record video" button records in real time, so a slow computer drops
frames. Here a hidden browser draws every frame, however long it takes, and hands it to
this process; ffmpeg (or GStreamer) then joins them. The frame endpoints only exist on
the private server started here, never on the one `wb view` runs."""
from __future__ import annotations

import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
from pathlib import Path

from . import apps, build
from .sources import Source
from .viewer import Handler, Server, Viewer
from .workspace import Workspace

START_TIMEOUT = 180  # seconds for the browser to start and OpenSCAD to render the model
FRAME_TIMEOUT = 120  # seconds for one frame

FIREFOX_PREFS = {
    "browser.shell.checkDefaultBrowser": "false",
    "datareporting.policy.dataSubmissionEnabled": "false",
    "dom.allow_scripts_to_close_windows": "true",  # lets the page close the browser when it is done
    "webgl.force-enabled": "true",                 # computers without a graphics card draw in software
}


class VideoError(ValueError):
    pass


# ---------------------------------------------------------------- the MP4 encoder

FRAME = "%06d.jpg"


def encoder_command(out: Path, fps: int) -> list[str]:
    """A command that joins the JPEG frames in its working folder into an H.264 MP4 any phone can play."""
    ffmpeg = os.environ.get("FFMPEG") or shutil.which("ffmpeg")
    if ffmpeg:
        return [ffmpeg, "-y", "-loglevel", "error", "-framerate", str(fps), "-i", FRAME, "-vf", "scale=out_color_matrix=bt709:out_range=tv,format=yuv420p",
                "-c:v", "libx264", "-crf", "21", "-preset", "medium",
                "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
                "-movflags", "+faststart", str(out)]
    gst = shutil.which("gst-launch-1.0")
    if gst and _gst_has("x264enc", "mp4mux", "jpegdec"):
        return [gst, "-q", "multifilesrc", f"location={FRAME}", f"caps=image/jpeg,framerate={fps}/1", "!",
                "jpegdec", "!", "videoconvert", "!", "video/x-raw,format=I420,colorimetry=bt709", "!",
                "x264enc", "pass=quant", "quantizer=23", "speed-preset=medium", "!",
                "video/x-h264,profile=high,stream-format=avc", "!", "mp4mux", "faststart=true", "!",
                "filesink", f"location={out}"]
    hint = {"darwin": "brew install ffmpeg", "win32": "winget install ffmpeg"}.get(sys.platform, "sudo apt install ffmpeg")
    raise VideoError(f"making a video needs ffmpeg. Install it ({hint}), or set FFMPEG to its full path.")


def _gst_has(*elements) -> bool:
    inspect = shutil.which("gst-inspect-1.0")
    return bool(inspect) and all(subprocess.run([inspect, "--exists", e], capture_output=True).returncode == 0
                                 for e in elements)


# ---------------------------------------------------------------- the hidden browser

def browser_command(exe: str, profile: Path, url: str) -> list[str]:
    if "firefox" in Path(exe).name.lower():
        (profile / "user.js").write_text("".join(f'user_pref("{k}", {v});\n' for k, v in FIREFOX_PREFS.items()),
                                         encoding="utf-8", newline="\n")
        return [exe, "--headless", "--no-remote", "--profile", str(profile), url]
    return [exe, "--headless=new", f"--user-data-dir={profile}", "--no-first-run", "--no-default-browser-check",
            "--enable-unsafe-swiftshader", "--disable-background-timer-throttling", url]


def profile_parent(exe: str) -> Path | None:
    """Where the throwaway profile goes; None: the system's temp folder. Snap browsers
    (Ubuntu) can't see that one, only their own folder."""
    name = "firefox" if "firefox" in Path(exe).name.lower() else "chromium"
    snap = os.path.realpath(exe).startswith(("/snap/", "/usr/bin/snap"))
    if not snap and sys.platform.startswith("linux"):
        try:
            with open(exe, "rb") as f:
                head = f.read(2048)
            snap = head.startswith(b"#!") and b"/snap/bin/" in head  # Ubuntu's /usr/bin/firefox
        except OSError:
            pass
    if not snap:
        return None
    parent = Path.home() / "snap" / name / "common"
    parent.mkdir(parents=True, exist_ok=True)
    return parent


# ---------------------------------------------------------------- receiving the frames

class Job:
    """One video being made: checks the frames come in order and keeps them."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.key = secrets.token_urlsafe(16)
        self.frames = 0
        self.total = 0
        self.error: str | None = None
        self.done = threading.Event()
        self.last = time.monotonic()

    def frame(self, n: int, total: int, data: bytes):
        if self.done.is_set():
            raise ValueError("the video is finished")
        if n != self.frames:
            raise ValueError(f"expected frame {self.frames}, got {n}")
        (self.folder / (FRAME % n)).write_bytes(data)
        self.frames, self.total, self.last = n + 1, total, time.monotonic()

    def finish(self, error: str | None = None):
        if not self.done.is_set():
            self.error = error
            self.done.set()


class VideoHandler(Handler):
    def do_POST(self):
        url = urllib.parse.urlparse(self.path)
        if not url.path.startswith("/api/video/"):
            return super().do_POST()
        job = self.server.job
        q = dict(urllib.parse.parse_qsl(url.query))
        body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if not self._host_ok() or not secrets.compare_digest(q.get("key", ""), job.key):
            return self.send_json({"error": "forbidden"}, 403)
        try:
            if url.path == "/api/video/frame":
                job.frame(int(q["n"]), int(q["of"]), body)
            elif url.path == "/api/video/done":
                job.finish()
            elif url.path == "/api/video/fail":
                job.finish(body.decode("utf-8", "replace")[:500] or "the page failed")
            else:
                return self.send_json({"error": "not found"}, 404)
        except (KeyError, ValueError) as e:
            return self.send_json({"error": str(e)}, 400)
        except OSError as e:
            job.finish(f"could not keep the frames: {e}")
            return self.send_json({"error": str(e)}, 500)
        self.send_json({"ok": True})


# ---------------------------------------------------------------- wb video

def parse_size(text: str) -> tuple[int, int]:
    try:
        w, h = (int(v) for v in text.lower().split("x"))
    except ValueError:
        raise VideoError(f"--size is WIDTHxHEIGHT, like 1920x1080 (got {text!r})") from None
    if not (64 <= w <= 3840 and 64 <= h <= 3840) or w % 2 or h % 2:
        raise VideoError("--size needs even numbers from 64 to 3840")
    return w, h


def make(ws: Workspace, src: Path, view: str, out: Path, size=(1920, 1080), fps=30, progress=None) -> tuple[int, float]:
    """Draw the tour of one view into `out`. Returns (frames, seconds of video)."""
    if apps.openscad_problem():
        raise build.OpenSCADMissing(apps.openscad_problem())
    exe = apps.browser_path()
    if not exe:
        raise VideoError("making a video needs Chrome, Chromium, Edge or Firefox. Install one, "
                         "or set WB_BROWSER to its full path.")
    encode = encoder_command(tmp := out.with_name(out.stem + ".tmp.mp4"), fps)  # before the slow part
    out.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="wb-frames-") as frames:
        job = Job(Path(frames))
        _draw(job, exe, ws, src, view, size, fps, progress)
        if job.error or not job.frames:
            raise VideoError(job.error or "the page sent no frames")
        done = subprocess.run(encode, cwd=frames, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace")
    if done.returncode or not tmp.exists():
        tmp.unlink(missing_ok=True)
        raise VideoError(f"the encoder failed: {done.stdout.strip()[-500:] or f'exit code {done.returncode}'}")
    os.replace(tmp, out)
    return job.frames, job.frames / fps


def _draw(job: Job, exe: str, ws: Workspace, src: Path, view: str, size, fps: int, progress):
    """Run the hidden browser on a private server until the page says it is done."""
    source = Source(name=ws.name, path=str(ws.root))
    server = Server(("127.0.0.1", 0), VideoHandler)
    server.viewer = Viewer([source])
    server.job = job
    threading.Thread(target=server.serve_forever, daemon=True).start()
    page = urllib.parse.urlencode({"ws": source.id, "file": ws.rel(src), "view": view, "video": job.key,
                                   "size": f"{size[0]}x{size[1]}", "fps": fps})
    with tempfile.TemporaryDirectory(prefix="wb-video-", dir=profile_parent(exe), ignore_cleanup_errors=True) as profile:
        browser = None
        try:
            browser = subprocess.Popen(browser_command(exe, Path(profile), f"http://127.0.0.1:{server.server_port}/#{page}"),
                                       stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            while not job.done.wait(0.5):
                if progress:
                    progress(job.frames, job.total)
                if browser.poll() is not None and not job.done.wait(1):
                    job.finish(f"the browser stopped ({exe})")
                limit = FRAME_TIMEOUT if job.frames else START_TIMEOUT
                if time.monotonic() - job.last > limit:
                    job.finish(f"nothing from the browser for {limit} seconds ({exe})")
        finally:
            job.finish("stopped")
            _close(browser)
            server.shutdown()
            server.server_close()


def _close(browser):
    """The page closes its own window when done; otherwise stop the browser."""
    if browser is None:
        return
    for stop, wait in ((lambda: None, 5), (browser.terminate, 5), (browser.kill, 5)):
        try:
            stop()
            browser.wait(wait)
            return
        except subprocess.TimeoutExpired:
            continue
        except OSError:  # not allowed to stop it
            return
