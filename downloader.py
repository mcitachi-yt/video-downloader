#!/usr/bin/env python3
"""Video Downloader - a CLI for downloading videos from YouTube and other sites.

Built on top of yt-dlp, which supports 1000+ sites (YouTube, Twitter/X,
TikTok, Instagram, Reddit, Vimeo, ...).

Usage examples:
    python downloader.py https://youtu.be/VIDEO_ID
    python downloader.py URL -q 720 -o videos
    python downloader.py URL --audio-only --audio-format mp3
    python downloader.py URL --list-formats
    python downloader.py URL --playlist
"""

from __future__ import annotations

import argparse
import shutil
import sys
from pathlib import Path

try:
    import yt_dlp
except ImportError:
    sys.exit(
        "yt-dlp is not installed. Run:\n"
        "    pip install -r requirements.txt"
    )


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def has_ffmpeg() -> bool:
    """True if ffmpeg is on PATH (needed for merging quality streams / mp3)."""
    return shutil.which("ffmpeg") is not None


def build_format_selector(quality: str) -> str:
    """Translate a quality choice into a yt-dlp format selector string."""
    if quality == "best":
        # Prefer separate video+audio merged into mp4 when ffmpeg exists,
        # otherwise fall back to the best single progressive stream.
        if has_ffmpeg():
            return "bestvideo[ext=mp4]+bestaudio[ext=m4a]/bestvideo+bestaudio/best"
        return "best[ext=mp4]/best"

    height = quality.rstrip("p")
    if not height.isdigit():
        sys.exit(f"Invalid quality: {quality!r} (use best, 2160, 1440, 1080, 720, 480, 360)")

    if has_ffmpeg():
        return (
            f"bestvideo[height<=?{height}][ext=mp4]+bestaudio[ext=m4a]/"
            f"bestvideo[height<=?{height}]+bestaudio/"
            f"best[height<=?{height}]"
        )
    # No ffmpeg: only single-file streams can be downloaded directly.
    return f"best[height<=?{height}][ext=mp4]/best[height<=?{height}]"


def detect_js_runtime() -> str | None:
    """Find a JS runtime for yt-dlp's YouTube extraction (deno preferred, then node)."""
    for runtime in ("deno", "node"):
        if shutil.which(runtime):
            return runtime
    return None


# ---------------------------------------------------------------------------
# Core
# ---------------------------------------------------------------------------

def list_formats(url: str) -> None:
    """Print the available formats for a URL."""
    opts = {"quiet": True, "no_warnings": True, "skip_download": True}
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=False)

    print(f"\nTitle : {info.get('title')}")
    print(f"Site  : {info.get('extractor_key') or info.get('extractor')}")
    print(f"ID    : {info.get('id')}")
    print("\nAvailable formats:")
    print(f"  {'ID':<14}{'EXT':<6}{'RESOLUTION':<12}{'FPS':<6}{'NOTE'}")
    print("  " + "-" * 56)
    for f in info.get("formats", []):
        fmt_id = str(f.get("format_id", "?"))
        ext = str(f.get("ext", "?"))
        height = f.get("height")
        width = f.get("width")
        if height and width:
            res = f"{width}x{height}"
        else:
            res = "audio only" if f.get("vcodec") == "none" else "unknown"
        fps = f.get("fps") or "-"
        note = f.get("format_note") or ""
        acodec = f.get("acodec")
        vcodec = f.get("vcodec")
        if vcodec == "none":
            note = (note + " audio").strip()
        elif acodec == "none":
            note = (note + " video-only").strip()
        print(f"  {fmt_id:<14}{ext:<6}{res:<12}{str(fps):<6}{note}")


def download(url: str, args: argparse.Namespace) -> None:
    """Download a video (or playlist) with the given options."""
    out_dir = Path(args.output_dir).expanduser().resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    opts: dict = {
        "outtmpl": str(out_dir / "%(title).150B [%(id)s].%(ext)s"),
        "format": build_format_selector(args.quality),
        "noplaylist": not args.playlist,
        "quiet": args.quiet,
        "no_warnings": args.quiet,
        "retries": 3,
        "fragment_retries": 5,
        "concurrent_fragment_downloads": 4,
        # Keep filenames Windows-safe
        "windowsfilenames": True,
    }

    runtime = detect_js_runtime()
    if runtime:
        opts["js_runtimes"] = {runtime: {}}
        # Official yt-dlp recommendation: allow its EJS challenge solver
        # (fetched from the yt-dlp-ejs GitHub repo) for reliable extraction.
        opts["remote_components"] = ["ejs:github"]

    if args.audio_only:
        if has_ffmpeg():
            opts["postprocessors"] = [
                {
                    "key": "FFmpegExtractAudio",
                    "preferredcodec": args.audio_format,
                    "preferredquality": "0",
                }
            ]
            opts["format"] = "bestaudio/best"
        else:
            if args.audio_format != "m4a":
                print(
                    "warning: ffmpeg not found - downloading best audio as-is "
                    f"(m4a) instead of converting to {args.audio_format}",
                    file=sys.stderr,
                )
            opts["format"] = "bestaudio/best[ext=m4a]/bestaudio/best"

    if args.write_subs or args.write_auto_subs:
        opts["writeautomaticsub"] = args.write_auto_subs
        opts["writesubtitles"] = args.write_subs
        opts["subtitleslangs"] = args.sub_lang or ["en"]
        opts["subtitlesformat"] = "srt/best"

    if args.cookies_from_browser:
        opts["cookiefile"] = None
        opts["cookiesfrombrowser"] = (args.cookies_from_browser,)

    if args.limit_rate:
        opts["ratelimit"] = parse_rate(args.limit_rate)

    if args.dry_run:
        opts["simulate"] = True

    outtmpl_opts = {}
    if args.playlist:
        outtmpl_opts = {
            "default": str(out_dir / "%(playlist_title).80B/%(title).120B [%(id)s].%(ext)s")
        }
        opts["outtmpl"] = outtmpl_opts

    print(f"Fetching: {url}")
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=not args.dry_run)
        if info is None:
            sys.exit("No downloadable formats found for that URL.")

    if args.playlist and "entries" in info:
        entries = [e for e in info["entries"] if e]
        print(f"\nDone - {len(entries)} video(s) downloaded to {out_dir}")
    elif args.dry_run:
        print(f"\nDry run OK - {info.get('title')!r} is downloadable (nothing saved)")
    else:
        print(f"\nDone - saved to {out_dir}")


def parse_rate(rate: str) -> int:
    """Parse '5M', '500K', '1048576' into bytes/sec."""
    rate = rate.strip().upper()
    multipliers = {"K": 1024, "M": 1024**2, "G": 1024**3}
    if rate and rate[-1] in multipliers:
        try:
            return int(float(rate[:-1]) * multipliers[rate[-1]])
        except ValueError:
            sys.exit(f"Invalid rate: {rate!r}")
    try:
        return int(rate)
    except ValueError:
        sys.exit(f"Invalid rate: {rate!r}")


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="downloader",
        description="Download videos from YouTube and 1000+ other sites (via yt-dlp).",
        formatter_class=argparse.ArgumentDefaultsHelpFormatter,
    )
    p.add_argument("url", nargs="?", help="Video or playlist URL")
    p.add_argument("-o", "--output-dir", default="downloads", help="Output directory")
    p.add_argument(
        "-q",
        "--quality",
        default="best",
        help="Max height: best, 2160, 1440, 1080, 720, 480, 360",
    )
    p.add_argument("-a", "--audio-only", action="store_true", help="Download audio only")
    p.add_argument(
        "--audio-format",
        default="m4a",
        choices=["m4a", "mp3", "opus", "flac", "wav"],
        help="Audio format (needs ffmpeg for anything but m4a)",
    )
    p.add_argument("--list-formats", action="store_true", help="List available formats and exit")
    p.add_argument("-p", "--playlist", action="store_true", help="Download the whole playlist")
    p.add_argument("--write-subs", action="store_true", help="Download subtitles")
    p.add_argument("--write-auto-subs", action="store_true", help="Download auto-generated subtitles")
    p.add_argument("--sub-lang", action="append", help="Subtitle language(s), repeatable (default: en)")
    p.add_argument(
        "--cookies-from-browser",
        choices=["chrome", "firefox", "edge", "brave", "opera", "vivaldi"],
        help="Use cookies from a browser (for age-restricted/private videos)",
    )
    p.add_argument("--limit-rate", help="Rate limit, e.g. 5M or 500K (bytes/sec)")
    p.add_argument("--dry-run", action="store_true", help="Resolve info without downloading")
    p.add_argument("--quiet", action="store_true", help="Suppress progress output")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)

    if not args.url:
        build_parser().print_help()
        return 1

    if not has_ffmpeg() and not args.quiet:
        print(
            "note: ffmpeg not found - max quality merge and mp3 conversion disabled.\n"
            "      install it with: winget install Gyan.FFmpeg\n",
            file=sys.stderr,
        )

    try:
        if args.list_formats:
            list_formats(args.url)
        else:
            download(args.url, args)
    except yt_dlp.utils.DownloadError as e:
        print(f"\nerror: {e}", file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        print("\ninterrupted", file=sys.stderr)
        return 130
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
