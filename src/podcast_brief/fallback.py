"""Transcript fallbacks for episodes Exa lacks or truncates: YouTube captions, then local transcription."""

from __future__ import annotations

import difflib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
from datetime import date
from pathlib import Path

from .parse import (
    RssItem,
    Transcript,
    blocks_markdown,
    merge_cues,
    normalize_title,
    parse_json3,
    parse_rss,
    parse_srt,
)

USER_AGENT = "podcast-brief/0.1 (+https://github.com/SamuelZ12/podcast-brief)"
VIDSCRIBE = os.environ.get("VIDSCRIBE", str(Path.home() / ".local/bin/vidscribe"))
TITLE_MATCH = 0.75


class FallbackError(Exception):
    pass


def title_similarity(a: str, b: str) -> float:
    """0..1. YouTube and RSS titles often drop or reorder parts of the podcast title
    ("Modal CEO: Who Wins the Inference Market | ..." vs "20VC: Who Wins the Inference Market | ... with
    Erik Bernhardsson, Modal CEO"), so a title whose words all appear in the other counts as a match
    once it has enough words to be specific."""
    a, b = normalize_title(a), normalize_title(b)
    if not a or not b:
        return 0.0
    if f" {a} " in f" {b} " or f" {b} " in f" {a} ":
        return 1.0
    ta, tb = set(a.split()), set(b.split())
    small = min(len(ta), len(tb))
    containment = len(ta & tb) / small if small >= 5 else 0.0
    return max(containment, difflib.SequenceMatcher(None, a, b).ratio())


def _run(cmd: list[str], timeout: float) -> subprocess.CompletedProcess:
    try:
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    except subprocess.TimeoutExpired as e:
        raise FallbackError(f"{Path(cmd[0]).name} timed out after {timeout:.0f}s") from e
    except FileNotFoundError as e:
        raise FallbackError(f"{cmd[0]} not installed") from e
    if proc.returncode != 0:
        raise FallbackError(f"{Path(cmd[0]).name} exited {proc.returncode}: {proc.stderr.strip()[-400:]}")
    return proc


# --- YouTube ---------------------------------------------------------------

def find_youtube_video(show_name: str, title: str, youtube: str | None, duration_s: float | None) -> dict | None:
    """Best title match among the show's channel uploads (if configured) or a YouTube search."""
    source = f"{youtube.rstrip('/')}/videos" if youtube and "/playlist" not in youtube and "watch?" not in youtube else youtube
    target = source or f"ytsearch8:{show_name} {' '.join(title.split()[:14])}"
    proc = _run(["yt-dlp", "--flat-playlist", "-J", "--playlist-end", "40", "--no-warnings", target], 180)
    entries = json.loads(proc.stdout).get("entries") or []
    best, best_score = None, TITLE_MATCH
    for e in entries:
        score = title_similarity(title, e.get("title") or "")
        dur = e.get("duration")
        if duration_s and dur and abs(dur - duration_s) > max(300, 0.1 * duration_s):
            continue  # same title, different cut (clip, trailer)
        if score >= best_score:
            best, best_score = e, score
    return best


def youtube_transcript(show_name: str, title: str, youtube: str | None, duration_s: float | None) -> Transcript:
    video = find_youtube_video(show_name, title, youtube, duration_s)
    if not video:
        raise FallbackError("no matching YouTube video")
    url = video.get("url") or f"https://www.youtube.com/watch?v={video['id']}"
    with tempfile.TemporaryDirectory() as tmp:
        # one track: "en.*" also pulls dozens of auto-translations and trips YouTube's 429
        _run(["yt-dlp", "--skip-download", "--write-subs", "--write-auto-subs", "--sub-langs", "en",
              "--sub-format", "json3", "--no-warnings", "-o", f"{tmp}/%(id)s.%(ext)s", url], 300)
        files = sorted(Path(tmp).glob("*.json3"))
        if not files:
            raise FallbackError(f"no English captions on {url}")
        cues = parse_json3(files[0].read_text())
    if not cues:
        raise FallbackError(f"empty captions on {url}")
    duration = duration_s or video.get("duration")
    return Transcript(body=blocks_markdown(merge_cues(cues)), end_seconds=max(c[1] for c in cues),
                      duration_seconds=float(duration) if duration else None, audio_url=None,
                      title=video.get("title") or title)


# --- RSS + local transcription -------------------------------------------

def fetch_rss(url: str) -> list[RssItem]:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    with urllib.request.urlopen(req, timeout=60) as resp:
        return parse_rss(resp.read())


def match_rss_item(items: list[RssItem], title: str, published: date | None) -> RssItem | None:
    best, best_score = None, TITLE_MATCH
    for it in items:
        if published and it.published and abs((it.published.date() - published).days) > 3:
            continue
        score = title_similarity(title, it.title)
        if score >= best_score:
            best, best_score = it, score
    return best


def vidscribe_transcript(audio_url: str, duration_s: float | None, timeout: float = 3 * 3600) -> Transcript:
    if not shutil.which(VIDSCRIBE):
        raise FallbackError(f"vidscribe not found at {VIDSCRIBE}")
    with tempfile.TemporaryDirectory() as tmp:
        proc = _run([VIDSCRIBE, audio_url, "-a", "-f", "srt", "-o", tmp], timeout)
        paths = [ln.split("transcript: ", 1)[1].strip() for ln in proc.stderr.splitlines() if ln.startswith("transcript: ")]
        srt = Path(paths[-1]) if paths else next(Path(tmp).glob("*.srt"), None)
        if not srt or not srt.exists():
            raise FallbackError("vidscribe produced no transcript")
        cues = parse_srt(srt.read_text())
    if not cues:
        raise FallbackError("vidscribe transcript is empty")
    return Transcript(body=blocks_markdown(merge_cues(cues)), end_seconds=max(c[1] for c in cues),
                      duration_seconds=duration_s, audio_url=audio_url)
