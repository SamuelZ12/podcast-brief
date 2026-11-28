import os
from datetime import UTC, datetime, timedelta
from pathlib import Path

from podcast_brief.parse import EpisodeRef, ExaError, Transcript, parse_episode_page
from podcast_brief.pipeline import Run, default_cutoff

FIX = Path(__file__).parent / "fixtures"
NOW = datetime(2026, 11, 5, 12, tzinfo=UTC)
SHOW = {"name": "The Example Show", "exa_id": "x7md2q9kf4r"}
EPISODE_URL = "https://exa.ai/library/podcast/x7md2q9kf4r/episode/v3nt8w6jc2m"


class FakeExa:
    """Serves the saved show and episode pages; `broken` URLs fail like Exa's ENTITY_NOT_FOUND."""

    def __init__(self, broken=()):
        self.broken = set(broken)
        self.fetched: list[str] = []
        self.calls = self.rate_limited = self.retried = 0

    def fetch(self, url, max_chars=0):
        self.fetched.append(url)
        if url in self.broken:
            raise ExaError("ENTITY_NOT_FOUND")
        return (FIX / ("episode.md" if "/episode/" in url else "show_page.md")).read_text()

    def fetch_many(self, urls, max_chars=0):
        return {u: self.fetch(u) for u in urls}, {}


def run(root, exa, now=NOW):
    r = Run(root=root, exa=exa, use_fallbacks=False, now=now)
    return r, r.run([SHOW], datetime(2026, 11, 1, tzinfo=UTC))  # window holds only the 2026-11-01 episode


def test_rerun_fetches_nothing_new(tmp_path):
    _, first = run(tmp_path, FakeExa())
    assert [e["path"] for e in first["new"]] == ["data/transcripts/2026-11-01/x7md2q9kf4r__v3nt8w6jc2m.md"]
    saved = (tmp_path / first["new"][0]["path"]).read_text()
    assert saved.startswith("---\nshow: The Example Show\n")
    assert "truncated: false" in saved and "source: exa" in saved

    exa = FakeExa()
    _, second = run(tmp_path, exa, NOW + timedelta(hours=1))
    assert second["new"] == [] and second["failures"] == []
    assert EPISODE_URL not in exa.fetched


def test_failed_episode_is_retried_on_later_runs_until_max_attempts(tmp_path):
    for attempt in (1, 2, 3):
        _, m = run(tmp_path, FakeExa(broken={EPISODE_URL}), NOW + timedelta(days=attempt))
        assert [(f["attempts"], f["will_retry"]) for f in m["failures"]] == [(attempt, attempt < 3)]
    _, m = run(tmp_path, FakeExa(broken={EPISODE_URL}), NOW + timedelta(days=9))
    assert m["failures"] == []  # gave up; still listed in state/seen.json under failures


def test_retry_succeeds_after_episode_drops_out_of_window(tmp_path):
    run(tmp_path, FakeExa(broken={EPISODE_URL}))
    r = Run(root=tmp_path, exa=FakeExa(), use_fallbacks=False, now=NOW + timedelta(days=1))
    m = r.run([SHOW], NOW)  # cutoff after the episode's date: only the retry can reach it
    assert len(m["new"]) == 1 and r.state.failures == {}


def test_default_cutoff_overlaps_last_run_but_not_past_first_window():
    assert default_cutoff(None, None, NOW) == NOW - timedelta(hours=48)
    last = NOW - timedelta(days=1)
    assert default_cutoff(last, last - timedelta(hours=48), NOW) == last - timedelta(hours=48)
    old_start = NOW - timedelta(days=30)
    assert default_cutoff(last, old_start, NOW) == last - timedelta(days=7)


def test_fallback_transcript_keeps_exa_description_as_one_section(tmp_path):
    meta = parse_episode_page((FIX / "episode.md").read_text())
    local = Transcript(body="## Transcript\n\n**Unknown speaker · 00:00.000–00:09.000**\n\nhello\n",
                       end_seconds=9.0, duration_seconds=10.0, audio_url=None)
    ref = EpisodeRef("x7md2q9kf4r", "v3nt8w6jc2m", "Ep", EPISODE_URL, None)
    path = Run(root=tmp_path, exa=FakeExa(), use_fallbacks=False, now=NOW).save(SHOW, ref, local, "vidscribe", meta)
    assert "hello\n\n## Episode Description\n\n**Sam Guest** runs the map table" in path.read_text()


def test_prune_deletes_only_transcripts_saved_before_the_limit(tmp_path):
    folder = tmp_path / "data" / "transcripts"
    old, fresh, alone = folder / "2026-10-01" / "s__old.md", folder / "2026-10-01" / "s__fresh.md", folder / "2026-09-01" / "s__alone.md"
    notes = folder / "2026-10-01" / "notes.md"  # not a transcript name: the reader's own file
    for f, age_days in ((old, 8), (fresh, 6), (alone, 30), (notes, 30)):
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("x")
        saved = (NOW - timedelta(days=age_days)).timestamp()
        os.utime(f, (saved, saved))
    r = Run(root=tmp_path, exa=FakeExa(), use_fallbacks=False, now=NOW)

    assert r.prune(7) == 2
    assert fresh.exists() and notes.exists() and not old.exists() and not alone.parent.exists()
    assert r.prune(7) == 0
