"""The `fetch` run: discover new episodes, get full transcripts, save them, track state, write a manifest."""

from __future__ import annotations

import hashlib
import json
import re
import sys
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from pathlib import Path

import yaml

from . import fallback
from .exa import Exa, RateLimited
from .parse import EpisodeRef, ExaError, RssItem, Transcript, parse_episode_page, parse_show_page
from .state import MAX_ATTEMPTS, State

DEFAULT_WINDOW = timedelta(hours=48)
# Exa indexes episodes days after they air, dated by air date (Nov 4 2026: newest indexed episodes were
# 2 days old, some daily shows 4+). So without --since a run looks back this far before the last run;
# seen.json keeps the overlap from fetching anything twice.
LAST_RUN_OVERLAP = timedelta(days=7)
SHOW_PAGE_CHARS = 60_000
SHOW_PAGE_BATCH = 10


def show_url(show: dict) -> str:
    return f"https://exa.ai/library/podcast/{show['exa_id']}"


def log(msg: str) -> None:
    print(msg, file=sys.stderr, flush=True)


def default_cutoff(last_run: datetime | None, window_start: datetime | None, now: datetime) -> datetime:
    """Overlap the last run by LAST_RUN_OVERLAP, but never reach back before the earliest cutoff any run
    has used, so the first scheduled runs don't backfill episodes the initial window left out."""
    if not last_run:
        return now - DEFAULT_WINDOW
    cutoff = last_run - LAST_RUN_OVERLAP
    return max(cutoff, window_start) if window_start else cutoff


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")[:40]


def rss_episode(show: dict, item: RssItem) -> EpisodeRef:
    """An episode known only from RSS (show not on Exa): ids are derived from the show name and item guid."""
    return EpisodeRef(show_id=f"rss-{_slug(show['name'])}", episode_id=hashlib.sha1(item.guid.encode()).hexdigest()[:11],
                      title=item.title, url=item.audio_url or "", published=item.published.date())


@dataclass
class Run:
    root: Path
    exa: Exa
    use_fallbacks: bool = True
    now: datetime = field(default_factory=lambda: datetime.now(UTC))
    new: list[dict] = field(default_factory=list)
    failures: list[dict] = field(default_factory=list)
    show_failures: list[dict] = field(default_factory=list)
    found: int = 0
    aborted: str | None = None

    def __post_init__(self):
        self.state = State(self.root / "state" / "seen.json")
        self._rss: dict[str, list[RssItem] | None] = {}
        self.attempted: set[str] = set()  # failures retried this run, so discovery doesn't try them twice
        self._pages: dict[str, str] = {}
        self._page_errors: dict[str, str] = {}

    # --- discovery ---------------------------------------------------------

    def prefetch_show_pages(self, shows: list[dict]) -> None:
        """Fetch show pages SHOW_PAGE_BATCH per call: fewer calls than one per page."""
        urls = [show_url(s) for s in shows if s.get("exa_id")]
        for i in range(0, len(urls), SHOW_PAGE_BATCH):
            pages, errors = self.exa.fetch_many(urls[i: i + SHOW_PAGE_BATCH], SHOW_PAGE_CHARS)
            self._pages.update(pages)
            self._page_errors.update(errors)

    def discover(self, show: dict, cutoff: date) -> tuple[list[EpisodeRef], str | None]:
        """New episodes for a show since `cutoff`, and the show's RSS URL if known."""
        rss_url = show.get("rss")
        if show.get("exa_id"):
            url = show_url(show)
            if url in self._page_errors:
                raise ExaError(self._page_errors[url])
            page = parse_show_page(self._pages.get(url) or self.exa.fetch(url, SHOW_PAGE_CHARS))
            if not page.episodes:  # every Exa show page lists recent episodes; none means the format changed
                raise ExaError("no episodes parsed from show page")
            return [e for e in page.episodes if e.published >= cutoff], rss_url or page.rss_url
        if rss_url:
            items = self.rss_items(rss_url) or []
            return [rss_episode(show, it) for it in items if it.published and it.published.date() >= cutoff], rss_url
        raise ExaError("no exa_id or rss configured; run `podcast-brief resolve`")

    def rss_items(self, url: str | None) -> list[RssItem] | None:
        if not url:
            return None
        if url not in self._rss:
            try:
                self._rss[url] = fallback.fetch_rss(url)
            except Exception as e:  # noqa: BLE001 - any feed problem just disables this fallback
                log(f"  rss {url}: {e}")
                self._rss[url] = None
        return self._rss[url]

    # --- transcripts ---------------------------------------------------------

    def transcript(self, show: dict, ep: EpisodeRef, rss_url: str | None) -> tuple[Transcript, str, Transcript | None, list[str]]:
        """Best transcript for an episode: (transcript, source, exa metadata page, errors from attempts)."""
        errors: list[str] = []
        attempts: list[tuple[Transcript, str]] = []
        meta: Transcript | None = None
        if not ep.show_id.startswith("rss-"):
            try:
                meta = parse_episode_page(self.exa.fetch(ep.url))
                if meta.end_seconds is not None:
                    if not meta.truncated:
                        return meta, "exa", meta, errors
                    attempts.append((meta, "exa"))
                    errors.append(f"exa: truncated at {meta.end_seconds:.0f}s of {meta.duration_seconds:.0f}s")
                else:
                    errors.append("exa: no transcript")
            except RateLimited:
                raise
            except ExaError as e:
                errors.append(f"exa: {e}")
        if not self.use_fallbacks:
            return self._best(attempts, errors, meta)

        item = None
        items = self.rss_items(rss_url)
        if items:
            item = fallback.match_rss_item(items, ep.title, ep.published)
        duration = (meta.duration_seconds if meta else None) or (item.duration_seconds if item else None)

        try:
            log("  trying YouTube captions")
            yt = fallback.youtube_transcript(show["name"], ep.title, show.get("youtube"), duration)
            if not yt.truncated:
                return yt, "youtube", meta, errors
            attempts.append((yt, "youtube"))
            errors.append(f"youtube: truncated at {yt.end_seconds:.0f}s")
        except Exception as e:  # noqa: BLE001 - fallbacks are best effort; the error is reported
            errors.append(f"youtube: {e}")

        audio = (meta.audio_url if meta else None) or (item.audio_url if item else None) or (ep.url if ep.show_id.startswith("rss-") else None)
        if audio:
            try:
                log("  transcribing audio locally with vidscribe")
                local = fallback.vidscribe_transcript(audio, duration)
                if not local.truncated:
                    return local, "vidscribe", meta, errors
                attempts.append((local, "vidscribe"))
                errors.append(f"vidscribe: truncated at {local.end_seconds:.0f}s")
            except Exception as e:  # noqa: BLE001
                errors.append(f"vidscribe: {e}")
        else:
            errors.append("vidscribe: no audio URL (Exa page or RSS)")
        return self._best(attempts, errors, meta)

    @staticmethod
    def _best(attempts, errors, meta):
        if not attempts:
            raise ExaError("; ".join(errors) or "no transcript")
        best, source = max(attempts, key=lambda a: a[0].coverage)
        return best, source, meta, errors

    def save(self, show: dict, ep: EpisodeRef, t: Transcript, source: str, meta: Transcript | None) -> Path:
        info = meta or t
        published = info.published or (ep.published.isoformat() if ep.published else "")
        day = (published or self.now.date().isoformat())[:10]
        path = self.root / "data" / "transcripts" / day / f"{ep.key}.md"
        front = {
            "show": show["name"],
            "show_id": ep.show_id,
            "episode_id": ep.episode_id,
            "title": info.title or ep.title,
            "url": ep.url,
            "published": published,
            "duration": info.duration or None,
            "duration_seconds": t.duration_seconds,
            "transcript_end_seconds": t.end_seconds,
            "hosts": info.hosts,
            "guests": info.guests,
            "tags": show.get("tags") or [],
            "source": source,
            "speaker_names": source == "exa",
            "fetched_at": self.now.isoformat(timespec="seconds"),
            "truncated": t.truncated,
        }
        body = t.body
        if source != "exa" and meta and "## Episode Description" in meta.body:
            body += "\n## Episode Description" + meta.body.split("## Episode Description", 1)[1]
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("---\n" + yaml.safe_dump(front, sort_keys=False, allow_unicode=True, width=1000) + "---\n\n"
                        + f"# {front['title']}\n\n" + body)
        return path

    # --- run -----------------------------------------------------------------

    def process(self, show: dict, ep: EpisodeRef, rss_url: str | None) -> None:
        log(f"  {ep.published} {ep.title}")
        record = {"show": show["name"], "show_id": ep.show_id, "episode_id": ep.episode_id, "title": ep.title,
                  "url": ep.url, "published": ep.published.isoformat(), "rss": rss_url}
        try:
            t, source, meta, errors = self.transcript(show, ep, rss_url)
        except RateLimited:
            raise
        except ExaError as e:
            attempts = self.state.mark_failed(ep.key, record, str(e))
            self.failures.append({**record, "error": str(e), "attempts": attempts, "will_retry": attempts < MAX_ATTEMPTS})
            log(f"  FAILED: {e}")
            return
        path = self.save(show, ep, t, source, meta)
        rel = str(path.relative_to(self.root))
        entry = {**record, "path": rel, "source": source, "truncated": t.truncated, "notes": errors}
        self.new.append(entry)
        self.state.mark_done(ep.key, {"path": rel, "source": source, "truncated": t.truncated,
                                      "published": record["published"], "fetched_at": self.now.isoformat(timespec="seconds")})
        log(f"  saved {rel} ({source}{', TRUNCATED' if t.truncated else ''})")

    def run(self, shows: list[dict], cutoff: datetime) -> dict:
        cutoff_day = cutoff.astimezone(UTC).date()
        by_name = {s["name"]: s for s in shows}
        try:
            for key, rec in self.state.retryable().items():
                show = by_name.get(rec["show"], {"name": rec["show"]})
                ep = EpisodeRef(rec["show_id"], rec["episode_id"], rec["title"], rec["url"], date.fromisoformat(rec["published"]))
                log(f"retry {rec['show']}")
                self.found += 1
                self.attempted.add(key)
                self.process(show, ep, rec.get("rss"))
            self.prefetch_show_pages(shows)
            for show in shows:
                log(f"{show['name']}")
                try:
                    episodes, rss_url = self.discover(show, cutoff_day)
                except RateLimited:
                    raise
                except ExaError as e:
                    self.show_failures.append({"show": show["name"], "error": str(e)})
                    log(f"  FAILED: {e}")
                    continue
                todo = [e for e in episodes if not (self.state.seen(e.key) or self.state.gave_up(e.key) or e.key in self.attempted)]
                self.found += len(todo)
                for ep in todo:
                    self.process(show, ep, rss_url)
        except RateLimited as e:
            self.aborted = f"rate limited: {e}"
            log(f"ABORTED: {self.aborted}")
        if not self.aborted:
            self.state.last_run = self.now
            self.state.window_start = min(filter(None, (self.state.window_start, cutoff)))
            self.state.save()
        return self.manifest(cutoff, len(shows))

    def manifest(self, cutoff: datetime, n_shows: int) -> dict:
        return {
            "run_at": self.now.isoformat(timespec="seconds"),
            "cutoff": cutoff.isoformat(timespec="seconds"),
            "shows_checked": n_shows,
            "episodes_found": self.found,
            "new": self.new,
            "truncated": [e["path"] for e in self.new if e["truncated"]],
            "failures": self.failures,
            "show_failures": self.show_failures,
            "aborted": self.aborted,
            "exa": {"calls": self.exa.calls, "rate_limited": self.exa.rate_limited, "retries": self.exa.retried},
        }

    def prune(self, keep_days: int) -> int:
        """Delete transcripts (<showId>__<episodeId>.md) saved more than keep_days ago, by file time,
        so a late retry isn't deleted for its old air date. Returns how many were deleted."""
        limit = (self.now - timedelta(days=keep_days)).timestamp()
        days = [d for d in (self.root / "data" / "transcripts").glob("*") if d.is_dir() and not d.is_symlink()]
        old = [f for d in days for f in d.glob("*__*.md")
               if f.is_file() and not f.is_symlink() and f.stat().st_mtime < limit]
        for f in old:
            f.unlink()
        for folder in {f.parent for f in old}:
            if not any(folder.iterdir()):
                folder.rmdir()
        return len(old)

    def write_manifest(self, manifest: dict) -> Path:
        path = self.root / "data" / "runs" / f"{self.now.strftime('%Y-%m-%dT%H%M%SZ')}.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n")
        return path
