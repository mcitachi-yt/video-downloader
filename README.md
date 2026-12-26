# Video Downloader

A command-line video downloader for YouTube and 1000+ other sites, built on
[yt-dlp](https://github.com/yt-dlp/yt-dlp).

## Setup

```powershell
cd video-downloader
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -r requirements.txt
```

Optional but recommended (enables max quality merging and mp3 conversion):

```powershell
winget install Gyan.FFmpeg
```

## Web UI (savefrom-style)

```powershell
python app.py
```

Then open **http://127.0.0.1:8090** — paste a link, see the thumbnail and
title, pick a quality, and click **Download**. The file is saved straight to
your browser's downloads folder with a live progress bar. The server runs
locally only; your links are never sent anywhere else. Stop it with `Ctrl+C`.

Paste anything: a bare link without `https://`, or share text with the link
inside it — the first URL is picked out. For private, members-only or
age-restricted videos choose your browser under **Sign-in cookies**; its
cookies are read locally and never leave the machine. Playlist links are
rejected (open a single video and paste that). DRM services such as Netflix,
Disney+, Prime Video and Spotify cannot be downloaded.

## Edge extension

The `extension/` folder is a Manifest V3 Microsoft Edge extension that puts the
downloader in your toolbar. It uses the same local service, so keep
`python app.py` running on **http://127.0.0.1:8090** while you use it.

Install (unpacked, no store needed):

1. Open `edge://extensions/` in Edge.
2. Turn on **Developer mode** (left sidebar).
3. Click **Load unpacked** and pick the `extension` folder in this project
   (for example `C:\Users\ELCOT\video-downloader\extension`).

Then click the **Video Downloader** icon in the toolbar:

- The popup pre-fills the video open in the current tab. Paste any link or share
  text and it looks it up right away — bare links without `https://` work too.
- Choose the quality and the **Sign-in cookies** browser, then click
  **Download**. The file is saved to your Downloads folder and the toolbar badge
  shows progress.
- Right-click a link on any page → **Download with Video Downloader**.
- If the popup says it can't reach the local service, start the server
  (`python app.py`) and try again.

The extension ID is `iojphligpcfjcoaiboffdehfmnhcbnjj` (fixed by the public
`key` in `extension/manifest.json`). Only source is tracked in git: packaged
builds, the signing key in `extension_dist/`, virtualenvs and downloads are
ignored.

## CLI usage

```powershell
# Download best available quality
python downloader.py https://youtu.be/VIDEO_ID

# Download in 720p into a custom folder
python downloader.py URL -q 720 -o videos

# Audio only, converted to mp3
python downloader.py URL --audio-only --audio-format mp3

# See what formats are available
python downloader.py URL --list-formats

# Download an entire playlist
python downloader.py PLAYLIST_URL --playlist

# Age-restricted / private videos (uses your browser's login cookies, read-only)
python downloader.py URL --cookies-from-browser chrome

# Rate-limited download
python downloader.py URL --limit-rate 5M
```

Run `python downloader.py --help` for all options.

## Options

| Option | Description |
|---|---|
| `-o, --output-dir DIR` | Output directory (default: `downloads`) |
| `-q, --quality H` | Max height: `best`, `2160`, `1440`, `1080`, `720`, `480`, `360` |
| `-a, --audio-only` | Download audio only |
| `--audio-format FMT` | `m4a`, `mp3`, `opus`, `flac`, `wav` (mp3+ needs ffmpeg) |
| `--list-formats` | List available formats and exit |
| `-p, --playlist` | Download the whole playlist |
| `--write-subs` / `--write-auto-subs` | Download subtitles |
| `--sub-lang LANG` | Subtitle language, repeatable (default: `en`) |
| `--cookies-from-browser B` | Use browser cookies for restricted videos |
| `--limit-rate R` | Rate limit, e.g. `5M` or `500K` |
| `--dry-run` | Resolve info without downloading |
| `--quiet` | Suppress progress output |

## Notes

- Filenames are automatically sanitized and Windows-safe.
- Without ffmpeg, downloads are limited to single-file streams (typically up
  to 1080p); install ffmpeg for merged 1440p/4K and mp3 conversion.
- Download only content you have the right to download, and respect each
  site's terms of service.
