from datetime import date
from pathlib import Path

import pytest

from podcast_brief.parse import (
    ExaError,
    is_truncated,
    merge_cues,
    parse_episode_page,
    parse_json3,
    parse_rss,
    parse_show_page,
    parse_srt,
    parse_sse,
    seconds,
    split_fetch_results,
    tool_text,
)

FIX = Path(__file__).parent / "fixtures"


def fixture(name: str) -> str:
    return (FIX / name).read_text()


# --- SSE / JSON-RPC ---------------------------------------------------------

def test_sse_reply_yields_tool_text():
    text = tool_text(parse_sse(fixture("show_page.sse")))
    assert text.startswith("# The Example Show")
    assert "## Recent episodes" in text


def test_sse_multiline_data_is_joined_and_last_reply_wins():
    body = (
        "event: message\ndata: {\"jsonrpc\":\"2.0\",\"method\":\"notifications/progress\"}\n\n"
        "event: message\ndata: {\"jsonrpc\":\"2.0\",\"id\":1,\n"
        "data: \"result\":{\"content\":[{\"type\":\"text\",\"text\":\"hi\"}]}}\n\n"
    )
    assert tool_text(parse_sse(body)) == "hi"


def test_tool_error_raises_with_exa_message():
    with pytest.raises(ExaError, match="ENTITY_NOT_FOUND"):
        tool_text(parse_sse(fixture("fetch_error.sse")))


def test_plain_json_rate_limit_error_raises():
    body = '{"jsonrpc":"2.0","error":{"code":-32000,"message":"You\'ve hit Exa\'s free MCP rate limit."},"id":null}'
    with pytest.raises(ExaError, match="rate limit"):
        tool_text(parse_sse(body))


def test_sse_without_reply_raises():
    with pytest.raises(ExaError):
        parse_sse("event: ping\n\n")


# --- show page --------------------------------------------------------------

def test_show_page_lists_episodes_newest_first():
    page = parse_show_page(fixture("show_page.md"))
    assert page.title == "The Example Show: Maps | Tools | Trails"
    assert page.rss_url == "https://example.com/podcasts/the-example-show/feed.rss"
    assert len(page.episodes) == 30
    first = page.episodes[0]
    assert (first.show_id, first.episode_id, first.published) == ("x7md2q9kf4r", "v3nt8w6jc2m", date(2026, 11, 1))
    assert first.title.startswith("How a foldout map found its way into every toolkit")
    assert first.url == "https://exa.ai/library/podcast/x7md2q9kf4r/episode/v3nt8w6jc2m"
    assert first.key == "x7md2q9kf4r__v3nt8w6jc2m"


def test_batch_fetch_reply_splits_by_url_and_collects_errors():
    example = fixture("show_page.md")
    other = "# A Second Example Show\nURL: https://exa.ai/library/podcast/n5bj8f2yq7c\n\n# A Second Example Show\n\n## Recent episodes\n\n" \
            "- **2026-10-30** — [Ep](https://exa.ai/library/podcast/n5bj8f2yq7c/episode/q9h5z7mc2v4)\n"
    text = f"{example}\n\n{other}\nError fetching https://exa.ai/library/podcast/zzz: ENTITY_NOT_FOUND"
    pages, errors = split_fetch_results(text)
    assert list(pages) == ["https://exa.ai/library/podcast/x7md2q9kf4r", "https://exa.ai/library/podcast/n5bj8f2yq7c"]
    assert len(parse_show_page(pages["https://exa.ai/library/podcast/x7md2q9kf4r"]).episodes) == 30
    assert [e.title for e in parse_show_page(pages["https://exa.ai/library/podcast/n5bj8f2yq7c"]).episodes] == ["Ep"]
    assert errors == {"https://exa.ai/library/podcast/zzz": "ENTITY_NOT_FOUND"}


def test_show_page_title_with_brackets_and_pipes_kept_whole():
    text = "# X\n\n## Recent episodes\n\n- **2026-11-02** — [Ep 5 | [Live] A, B & C](https://exa.ai/library/podcast/abc/episode/def)\n"
    (ep,) = parse_show_page(text).episodes
    assert ep.title == "Ep 5 | [Live] A, B & C"
    assert ep.episode_id == "def"


# --- episode page / truncation ---------------------------------------------

def test_episode_page_metadata_and_full_coverage():
    t = parse_episode_page(fixture("episode.md"))
    assert t.title.startswith("How a foldout map found its way into every toolkit")
    assert t.podcast == "The Example Show: Maps | Tools | Trails"
    assert t.published == "2026-11-01T13:31:36+00:00"
    assert t.duration == "87:46.756"
    assert t.hosts == ["Alex Host"]
    assert t.guests == ["Sam Guest"]
    assert t.end_seconds == pytest.approx(87 * 60 + 44.684)
    assert not t.truncated


def test_episode_audio_link_extracted_and_removed_from_body():
    t = parse_episode_page(fixture("episode.md"))
    assert t.audio_url == "https://example.com/audio/the-foldout-map.mp3"
    assert "Listen to the audio" not in t.body
    assert t.body.startswith("## Transcript\n\n**Alex Host · 00:00.331–00:03.754**")
    assert "## Episode Description" in t.body
    assert "## Sources" not in t.body


def test_episode_ending_early_is_truncated():
    text = fixture("episode.md")
    cut = text.index("**Alex Host · 87:19.278")
    t = parse_episode_page(text[:cut])
    assert t.end_seconds == pytest.approx(26.855)
    assert t.truncated


def test_episode_without_transcript_blocks_is_truncated():
    t = parse_episode_page("# Ep\n\n- **Duration:** 10:00.000\n\n## Transcript\n\n## Sources\n")
    assert t.end_seconds is None
    assert t.truncated


@pytest.mark.parametrize(
    ("duration", "end", "expected"),
    [(3600, 3480, False), (3600, 3479, True), (None, 10, False), (3600, None, True)],
)
def test_truncation_threshold_is_two_minutes(duration, end, expected):
    assert is_truncated(duration, end) is expected


def test_seconds_accepts_minutes_over_59_and_hours():
    assert seconds("87:46.756") == pytest.approx(5266.756)
    assert seconds("1:02:03.5") == pytest.approx(3723.5)
    assert seconds("3723") == 3723


# --- fallback formats -------------------------------------------------------

def test_srt_cues():
    srt = "1\n00:00:00,000 --> 00:00:29,500\nhello there\nworld\n\n2\n01:00:01,250 --> 01:00:05,000\nbye\n"
    assert parse_srt(srt) == [(0.0, 29.5, "hello there world"), (3601.25, 3605.0, "bye")]


def test_json3_skips_newline_only_events():
    js = (
        '{"events":[{"tStartMs":0,"dDurationMs":2000,"segs":[{"utf8":"hi"},{"utf8":" there"}]},'
        '{"tStartMs":1500,"dDurationMs":10,"aAppend":1,"segs":[{"utf8":"\\n"}]},'
        '{"tStartMs":2000,"dDurationMs":1000}]}'
    )
    assert parse_json3(js) == [(0.0, 2.0, "hi there")]


def test_merge_cues_groups_into_spans():
    cues = [(0, 10, "a"), (10, 25, "b"), (25, 40, "c"), (40, 45, "d")]
    assert merge_cues(cues, span=30) == [(0, 25, "a b"), (25, 45, "c d")]


def test_rss_items():
    xml = """<rss xmlns:itunes="http://www.itunes.com/dtds/podcast-1.0.dtd"><channel>
      <item><title> Ep 1 </title><guid>g1</guid><pubDate>Sun, 01 Nov 2026 13:31:36 GMT</pubDate>
        <enclosure url="https://x/1.mp3" type="audio/mpeg"/><itunes:duration>1:02:03</itunes:duration></item>
      <item><title>Ep 0</title><enclosure url="https://x/0.mp3"/><itunes:duration>3723</itunes:duration></item>
    </channel></rss>"""
    a, b = parse_rss(xml)
    assert (a.guid, a.title, a.audio_url, a.duration_seconds) == ("g1", "Ep 1", "https://x/1.mp3", 3723)
    assert a.published.date() == date(2026, 11, 1)
    assert (b.guid, b.published, b.duration_seconds) == ("https://x/0.mp3", None, 3723)


def test_atom_entries():
    xml = """<?xml version="1.0" encoding="UTF-8"?>
    <feed xmlns:yt="http://www.youtube.com/xml/schemas/2015" xmlns="http://www.w3.org/2005/Atom">
      <link rel="self" href="http://www.youtube.com/feeds/videos.xml?playlist_id=PL1"/>
      <title>a show</title>
      <entry><id>yt:video:abc</id><title> Ep 2 </title>
        <link rel="alternate" href="https://www.youtube.com/watch?v=abc"/>
        <published>2026-11-14T00:28:46+00:00</published><updated>2026-11-18T17:38:13+00:00</updated></entry>
      <entry><title>Ep 1</title><link href="https://www.youtube.com/watch?v=def"/><published>soon</published></entry>
    </feed>"""
    a, b = parse_rss(xml)
    assert (a.guid, a.title, a.audio_url, a.duration_seconds) == ("yt:video:abc", "Ep 2", "https://www.youtube.com/watch?v=abc", None)
    assert a.published.date() == date(2026, 11, 14)
    assert (b.guid, b.published) == ("https://www.youtube.com/watch?v=def", None)
