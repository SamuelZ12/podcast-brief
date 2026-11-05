from datetime import UTC, date, datetime

from podcast_brief.fallback import TITLE_MATCH, match_rss_item, title_similarity
from podcast_brief.parse import RssItem

PODCAST = ("20VC: Who Wins the Inference Market | Has Open-Source LLM Inference Peaked? | What Happens to the "
           "Cost of Compute | The Real Limits of Post-Training and RL with Erik Bernhardsson, Modal CEO")


def test_reworded_youtube_title_matches():
    youtube = "Modal CEO: Who Wins the Inference Market | Has Open-Source LLM Inference Peaked?"
    assert title_similarity(PODCAST, youtube) >= TITLE_MATCH


def test_other_episode_of_same_show_does_not_match():
    other = "20VC: Why the Best Founders Never Raise a Seed Round | The Future of Venture with Harry Stebbings"
    assert title_similarity(PODCAST, other) < TITLE_MATCH


def test_short_titles_need_more_than_shared_words():
    assert title_similarity("Ep 5", "Ep 50 bonus") < TITLE_MATCH


def item(title, day):
    return RssItem(guid=title, title=title, published=datetime(2026, 11, day, tzinfo=UTC), audio_url=f"https://x/{day}.mp3",
                   duration_seconds=None)


def test_rss_match_prefers_title_within_date_window():
    items = [item("Twice Married, To Each Other", 2), item("Twice Married, To Each Other (Rebroadcast)", 20)]
    assert match_rss_item(items, "Twice Married, To Each Other", date(2026, 11, 2)).audio_url == "https://x/2.mp3"
    assert match_rss_item(items[:1], "Twice Married, To Each Other", date(2026, 11, 12)) is None
