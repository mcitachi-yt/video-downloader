#!/usr/bin/env python3
"""savefrom-style web UI for the video downloader.

Paste a URL in the browser, see the thumbnail/title, pick a quality,
and download the file. Runs locally on http://127.0.0.1:8090

Run:
    python app.py
"""

from __future__ import annotations

import re
import shutil
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import urlparse

from flask import Flask, jsonify, render_template, request, send_file

import yt_dlp

app = Flask(__name__)

JOBS: dict[str, dict] = {}
JOBS_LOCK = threading.Lock()

TEMP_ROOT = Path(tempfile.gettempdir()) / "video-downloader-web"
TEMP_ROOT.mkdir(parents=True, exist_ok=True)

MAX_AGE_SECONDS = 3600  # downloaded files are kept for 1 hour


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def has_ffmpeg() -> bool:
    return shutil.which("ffmpeg") is not None


def clean_stale_jobs() -> None:
    """Remove leftover files from previous runs / old downloads."""
    now = time.time()
    for d in TEMP_ROOT.iterdir() if TEMP_ROOT.exists() else []:
        try:
            if now - d.stat().st_mtime > MAX_AGE_SECONDS:
                shutil.rmtree(d, ignore_errors=True)
        except OSError:
            pass
    with JOBS_LOCK:
        for jid in [j for j, v in JOBS.items()
                    if now - v.get("created", now) > MAX_AGE_SECONDS]:
            JOBS.pop(jid, None)


def safe_filename(name: str) -> str:
    name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", name)
    return name.strip(" .") or "video"


URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)
BROWSERS = {"chrome", "edge", "firefox", "brave", "opera", "vivaldi", "chromium"}


def normalize_url(raw: str) -> str:
    """Pull the first link out of pasted text and add an https:// scheme if missing.

    Handles share text ("look at this https://youtu.be/..."), bare domains
    ("youtu.be/..."), and links pasted without a scheme.
    """
    text = (raw or "").strip()
    if not text:
        return ""
    match = URL_RE.search(text)
    candidate = match.group(0) if match else text.split()[0]
    if "://" not in candidate:
        candidate = "https://" + candidate
    candidate = candidate.rstrip(".,;:!?)]}'\"")
    parsed = urlparse(candidate)
    host = parsed.hostname or ""
    if parsed.scheme not in ("http", "https") or ("." not in host and host != "localhost"):
        return ""
    return candidate


def friendly_error(e: BaseException) -> str:
    """Turn yt-dlp's long messages into something a person can act on."""
    msg = str(e).strip()
    low = msg.lower()
    if "unsupported url" in low or "no suitable extractor" in low:
        return ("That site isn't supported. DRM services (Netflix, Disney+, Prime Video, "
                "Spotify) can't be downloaded; try YouTube, TikTok, Instagram, X, Facebook, "
                "Vimeo or Reddit.")
    if any(k in low for k in ("sign in", "log in", "login", "cookies", "age-restricted",
                              "age restricted", "private video", "members-only", "confirm you")):
        return ("This video needs a signed-in session. Pick your browser under "
                "'Sign-in cookies' and try again.")
    if "not available in your country" in low or "geo" in low or "blocked" in low:
        return "This video is blocked in your region."
    if "video unavailable" in low or "does not exist" in low or "removed" in low:
        return "This video is unavailable (removed, private, or blocked)."
    if "http error 403" in low or "forbidden" in low:
        return ("The site refused the request. Try again in a moment, or pick your browser "
                "under 'Sign-in cookies'.")
    if "no video formats" in low:
        return "No downloadable video was found at that link."
    return msg.split("\n")[-1][:300]


def build_format_selector(quality: str) -> str:
    """Translate a quality choice into a yt-dlp format selector."""
    if quality == "audio":
        return "bestaudio/best"
    if quality == "best":
        if has_ffmpeg():
            return "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
        return "best[ext=mp4]/best"
    height = quality.rstrip("p")
    if not height.isdigit():
        raise ValueError(f"Invalid quality: {quality}")
    if has_ffmpeg():
        return (
            f"bestvideo[height<=?{height}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<=?{height}]+bestaudio/"
            f"best[height<=?{height}]"
        )
    return f"best[height<=?{height}][ext=mp4]/best[height<=?{height}]"


def base_opts(quiet: bool = True, browser: str | None = None) -> dict:
    opts: dict = {
        "quiet": quiet,
        "no_warnings": quiet,
        "retries": 3,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        "windowsfilenames": True,
    }
    for runtime in ("deno", "node"):
        if shutil.which(runtime):
            opts["js_runtimes"] = {runtime: {}}
            opts["remote_components"] = ["ejs:github"]
            break
    if browser in BROWSERS:
        opts["cookiesfrombrowser"] = (browser,)
    return opts


NETWORK_ERROR_MARKERS = (
    "getaddrinfo",
    "timed out",
    "timeout",
    "connection",
    "network is unreachable",
    "temporary failure",
    "errno 110",
    "errno 100",
    "errno 10054",
    "errno 10060",
)


def is_network_error(e: BaseException) -> bool:
    msg = str(e).lower()
    return any(marker in msg for marker in NETWORK_ERROR_MARKERS)


def with_network_retries(fn, attempts: int = 3, base_delay: float = 2.0):
    """Run fn(), retrying only on transient network/DNS failures."""
    last: BaseException | None = None
    for attempt in range(attempts):
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            last = e
            if attempt == attempts - 1 or not is_network_error(e):
                raise
            time.sleep(base_delay * (attempt + 1))
    raise last if last else RuntimeError("unreachable")


# ---------------------------------------------------------------------------
# Download job
# ---------------------------------------------------------------------------

def run_download(job_id: str, url: str, quality: str, browser: str | None = None) -> None:
    job = JOBS[job_id]
    out_dir = TEMP_ROOT / job_id
    out_dir.mkdir(parents=True, exist_ok=True)

    def hook(d: dict) -> None:
        if d["status"] == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                job["percent"] = round(d.get("downloaded_bytes", 0) / total * 100, 1)
                job["speed"] = d.get("_speed_str", "").strip()
        elif d["status"] == "finished":
            job["percent"] = 100.0
            job["stage"] = "processing"

    opts = base_opts(browser=browser)
    opts.update(
        {
            "outtmpl": str(out_dir / "%(title).120B [%(id)s].%(ext)s"),
            "format": build_format_selector(quality),
            "noplaylist": True,
            "progress_hooks": [hook],
        }
    )

    if quality == "audio":
        if has_ffmpeg():
            opts["postprocessors"] = [
                {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "0"}
            ]
        else:
            opts["format"] = "bestaudio/best[ext=m4a]/bestaudio/best"

    try:
        def _download():
            with yt_dlp.YoutubeDL(opts) as ydl:
                return ydl.extract_info(url, download=True)

        info = with_network_retries(_download)
        if info is None:
            raise RuntimeError("No downloadable formats found for that URL.")
        if info.get("_type") == "playlist":
            raise RuntimeError("That's a playlist link. Open one video in the playlist and paste its link.")

        files = [p for p in out_dir.iterdir() if not p.name.endswith(".part")]
        if not files:
            raise RuntimeError("Download finished but no file was produced.")

        job.update(
            status="done",
            title=info.get("title") or "video",
            filename=files[0].name,
            path=str(files[0]),
            percent=100.0,
            stage="done",
        )
    except Exception as e:  # noqa: BLE001 - surface any failure to the UI
        job.update(status="error", error=friendly_error(e), stage="error")


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.get("/")
def index():
    clean_stale_jobs()
    return render_template("index.html")


@app.post("/api/info")
def api_info():
    data = request.json or {}
    url = normalize_url(data.get("url", ""))
    if not url:
        return jsonify(error="Paste a video link (for example https://youtu.be/...)."), 400
    browser = (data.get("cookies") or "").strip().lower()

    opts = base_opts(browser=browser)
    opts.update({"skip_download": True, "noplaylist": True})

    def _extract():
        with yt_dlp.YoutubeDL(opts) as ydl:
            return ydl.extract_info(url, download=False)

    try:
        info = with_network_retries(_extract)
    except Exception as e:  # noqa: BLE001
        return jsonify(error=friendly_error(e)), 422

    if info is None:
        return jsonify(error="Could not read that URL."), 422
    if info.get("_type") == "playlist":
        return jsonify(error="That's a playlist link. Open one video in the playlist and paste its link."), 422

    duration = info.get("duration")
    return jsonify(
        url=info.get("webpage_url") or url,
        title=info.get("title") or "Untitled",
        thumbnail=info.get("thumbnail"),
        uploader=info.get("uploader") or info.get("channel") or info.get("extractor_key"),
        duration=f"{int(duration // 60)}:{int(duration % 60):02d}" if duration else None,
        webpage_url=info.get("webpage_url") or url,
    )


@app.post("/api/download")
def api_download():
    data = request.json or {}
    url = normalize_url(data.get("url", ""))
    quality = data.get("quality") or "best"
    browser = (data.get("cookies") or "").strip().lower()
    if not url:
        return jsonify(error="Missing or invalid URL."), 400
    if quality not in {"best", "audio", "2160", "1440", "1080", "720", "480", "360"}:
        return jsonify(error="Invalid quality."), 400

    clean_stale_jobs()
    job_id = uuid.uuid4().hex[:12]
    with JOBS_LOCK:
        JOBS[job_id] = {
            "status": "downloading",
            "percent": 0.0,
            "stage": "starting",
            "created": time.time(),
        }
    threading.Thread(target=run_download, args=(job_id, url, quality, browser), daemon=True).start()
    return jsonify(job_id=job_id)


@app.get("/api/progress/<job_id>")
def api_progress(job_id: str):
    job = JOBS.get(job_id)
    if not job:
        return jsonify(status="error", error="Unknown or expired job."), 404
    return jsonify(
        status=job["status"],
        percent=job.get("percent", 0),
        stage=job.get("stage"),
        speed=job.get("speed"),
        title=job.get("title"),
        error=job.get("error"),
    )


@app.get("/api/file/<job_id>")
def api_file(job_id: str):
    job = JOBS.get(job_id)
    if not job or job.get("status") != "done" or not job.get("path"):
        return jsonify(error="Download not available."), 404
    path = Path(job["path"])
    if not path.exists():
        return jsonify(error="File expired."), 404

    download_name = safe_filename(job.get("title", "video")) + path.suffix

    def cleanup_later() -> None:
        time.sleep(60)
        shutil.rmtree(TEMP_ROOT / job_id, ignore_errors=True)
        with JOBS_LOCK:
            JOBS.pop(job_id, None)

    threading.Thread(target=cleanup_later, daemon=True).start()
    return send_file(path, as_attachment=True, download_name=download_name)


EXT_DIR = Path(__file__).resolve().parent / "extension_dist"


@app.get("/ext/update.xml")
def ext_update():
    """Update manifest for Edge/Chrome self-hosted (enterprise policy) installs."""
    path = EXT_DIR / "update.xml"
    if not path.exists():
        return jsonify(error="No packaged extension available."), 404
    return send_file(path, mimetype="application/xml")


@app.get("/ext/video-downloader.crx")
def ext_crx():
    path = EXT_DIR / "video-downloader.crx"
    if not path.exists():
        return jsonify(error="No packaged extension available."), 404
    return send_file(path, mimetype="application/x-chrome-extension")


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

if __name__ == "__main__":
    clean_stale_jobs()
    print("Video Downloader web UI: http://127.0.0.1:8090  (Ctrl+C to stop)")
    app.run(host="127.0.0.1", port=8090, debug=False, threaded=True)
