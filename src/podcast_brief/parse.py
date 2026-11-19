"""Pure parsers: Exa MCP responses, Exa show/episode pages, subtitle formats, RSS."""

from __future__ import annotations

import json
import re
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import date, datetime
from email.utils import parsedate_to_datetime

# Truncated if the transcript ends more than this many seconds before the stated duration.
TRUNCATION_TOLERANCE_S = 120

SHOW_URL_RE = re.compile(r"https://exa\.ai/library/podcast/([a-z0-9]+)(?:/episode/([a-z0-9]+))?")
_EPISODE_LINE_RE = re.compile(
    r"^- \*\*(\d{4}-\d{2}-\d{2})\*\* — \[(.+)\]\((https://exa\.ai/library/podcast/([a-z0-9]+)/episode/([a-z0-9]+))\)\s*$",
    re.M,
)
_BLOCK_RE = re.compile(r"^\*\*(.+?) · ([\d:.]+)–([\d:.]+)\*\*$", re.M)
_FIELD_RE = re.compile(r"^- \*\*(.+?):\*\* (.*)$", re.M)
_LINK_RE = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_AUDIO_RE = re.compile(r"^\[Listen to the audio\]\((\S+)\)\s*$", re.M)
_RSS_RE = re.compile(r"\[RSS feed\]\((\S+?)\)")


class ExaError(Exception):
    """Exa returned a JSON-RPC error or a tool error."""


def parse_sse(body: str) -> dict:
    """Return the JSON-RPC message from an MCP response (SSE stream or plain JSON)."""
    body = body.strip()
    if body.startswith("{"):
        return json.loads(body)
    messages, data = [], []
    for line in body.splitlines() + [""]:
        if line.startswith("data:"):
            data.append(line[5:].removeprefix(" "))
        elif not line and data:
            messages.append(json.loads("\n".join(data)))
            data = []
    replies = [m for m in messages if "result" in m or "error" in m]
    if not replies:
        raise ExaError(f"no JSON-RPC reply in response: {body[:200]!r}")
    return replies[-1]


def tool_text(message: dict) -> str:
    """Text of a tools/call reply; raises ExaError on JSON-RPC or tool errors."""
    if "error" in message:
        raise ExaError(message["error"].get("message", str(message["error"])))
    result = message["result"]
    text = "\n".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
    if result.get("isError"):
        raise ExaError(text or "tool error")
    return text


def seconds(stamp: str) -> float:
    """'87:46.756' or '1:02:03.5' -> seconds."""
    total = 0.0
    for part in stamp.strip().split(":"):
        total = total * 60 + float(part)
    return total


def stamp(secs: float) -> str:
    """Seconds -> 'MM:SS.mmm' (minutes may exceed 59, matching Exa's format)."""
    ms = round(secs * 1000)
    return f"{ms // 60000:02d}:{ms % 60000 // 1000:02d}.{ms % 1000:03d}"


def _plain(value: str) -> str:
    return _LINK_RE.sub(r"\1", value).strip()


def _names(value: str | None) -> list[str]:
    return [n for n in (x.strip() for x in _plain(value or "").split(",")) if n]


@dataclass
class EpisodeRef:
    show_id: str
    episode_id: str
    title: str
    url: str
    published: date

    @property
    def key(self) -> str:
        return f"{self.show_id}__{self.episode_id}"


@dataclass
class ShowPage:
    title: str
    rss_url: str | None
    episodes: list[EpisodeRef]


def parse_show_page(text: str) -> ShowPage:
    title = next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), "")
    rss = _RSS_RE.search(text)
    episodes = [
        EpisodeRef(show_id=m[4], episode_id=m[5], title=m[2], url=m[3], published=date.fromisoformat(m[1]))
        for m in _EPISODE_LINE_RE.finditer(text)
    ]
    return ShowPage(title=title, rss_url=rss[1] if rss else None, episodes=episodes)


def parse_search_results(text: str) -> list[tuple[str, str]]:
    """(title, url) pairs from web_search_exa output."""
    return re.findall(r"^Title: (.*)\nURL: (\S+)", text, re.M)


_PAGE_HEADER_RE = re.compile(r"^# .*\nURL: (\S+)$", re.M)
_FETCH_ERROR_RE = re.compile(r"^Error fetching (\S+): (\S+)$", re.M)


def split_fetch_results(text: str) -> tuple[dict[str, str], dict[str, str]]:
    """Split a multi-URL web_fetch_exa reply into ({url: page text}, {url: error tag}).
    Each page starts with '# <title>' then 'URL: <url>'; failed URLs are listed last as 'Error fetching <url>: <tag>'."""
    errors = {m[1]: m[2] for m in _FETCH_ERROR_RE.finditer(text)}
    text = _FETCH_ERROR_RE.sub("", text)
    heads = list(_PAGE_HEADER_RE.finditer(text))
    pages = {m[1]: text[m.start(): heads[i + 1].start() if i + 1 < len(heads) else len(text)].strip()
             for i, m in enumerate(heads)}
    return pages, errors


@dataclass
class Transcript:
    """A transcript in the shared block format, plus what is known about the episode."""

    body: str  # '## Transcript' section (and optional description), markdown
    end_seconds: float | None  # end time of the last block
    duration_seconds: float | None = None
    title: str = ""
    podcast: str = ""
    published: str = ""
    duration: str = ""
    hosts: list[str] = field(default_factory=list)
    guests: list[str] = field(default_factory=list)
    audio_url: str | None = None

    @property
    def truncated(self) -> bool:
        return is_truncated(self.duration_seconds, self.end_seconds)

    @property
    def coverage(self) -> float:
        return self.end_seconds or 0.0


def is_truncated(duration_s: float | None, end_s: float | None, tolerance: float = TRUNCATION_TOLERANCE_S) -> bool:
    """True when the transcript stops more than `tolerance` seconds short of the duration.
    Unknown duration can't be checked, so it counts as complete; a missing transcript is truncated."""
    if end_s is None:
        return True
    return duration_s is not None and duration_s - end_s > tolerance


def _section(text: str, heading: str) -> str | None:
    m = re.search(rf"^## {re.escape(heading)}\s*$", text, re.M)
    if not m:
        return None
    nxt = re.search(r"^## ", text[m.end():], re.M)
    return text[m.end(): m.end() + nxt.start() if nxt else len(text)].strip("\n")


def parse_episode_page(text: str) -> Transcript:
    """Parse an Exa episode page. A page without transcript blocks yields end_seconds=None."""
    fields = {k: v for k, v in _FIELD_RE.findall(text.split("## Transcript", 1)[0])}
    title = next((ln[2:].strip() for ln in text.splitlines() if ln.startswith("# ")), "")
    transcript = _section(text, "Transcript") or ""
    audio = _AUDIO_RE.search(transcript)
    transcript = _AUDIO_RE.sub("", transcript).strip()
    ends = [seconds(m[3]) for m in _BLOCK_RE.finditer(transcript)]
    body = "## Transcript\n\n" + transcript + "\n"
    description = _section(text, "Episode Description")
    if description:
        body += "\n## Episode Description\n\n" + description + "\n"
    duration = fields.get("Duration", "")
    return Transcript(
        body=body,
        end_seconds=max(ends) if ends else None,
        duration_seconds=seconds(duration) if duration else None,
        title=title,
        podcast=_plain(fields.get("Podcast", "")),
        published=fields.get("Published", ""),
        duration=duration,
        hosts=_names(fields.get("Hosts") or fields.get("Host")),
        guests=_names(fields.get("Guests") or fields.get("Guest")),
        audio_url=audio[1] if audio else None,
    )


def blocks_markdown(cues: list[tuple[float, float, str]], speaker: str = "Unknown speaker") -> str:
    """Render (start, end, text) cues in Exa's block format so one parser reads every source."""
    out = ["## Transcript", ""]
    for start, end, text in cues:
        out += [f"**{speaker} · {stamp(start)}–{stamp(end)}**", "", text, ""]
    return "\n".join(out)


def merge_cues(cues: list[tuple[float, float, str]], span: float = 30.0) -> list[tuple[float, float, str]]:
    """Join short cues into ~`span`-second paragraphs."""
    merged: list[tuple[float, float, str]] = []
    for start, end, text in cues:
        if merged and end - merged[-1][0] <= span:
            s, _, t = merged[-1]
            merged[-1] = (s, end, f"{t} {text}")
        else:
            merged.append((start, end, text))
    return merged


def parse_srt(text: str) -> list[tuple[float, float, str]]:
    cues = []
    for block in re.split(r"\n\s*\n", text.strip()):
        lines = block.strip().splitlines()
        for i, line in enumerate(lines):
            if "-->" in line:
                a, b = (x.strip().replace(",", ".") for x in line.split("-->"))
                words = " ".join(x.strip() for x in lines[i + 1:]).strip()
                if words:
                    cues.append((seconds(a), seconds(b), words))
                break
    return cues


def parse_json3(text: str) -> list[tuple[float, float, str]]:
    """YouTube json3 captions -> cues. Auto-captions also emit newline-only 'append' events; those are skipped."""
    cues = []
    for ev in json.loads(text).get("events", []):
        words = "".join(s.get("utf8", "") for s in ev.get("segs", [])).replace("\n", " ").strip()
        if not words:
            continue
        start = ev["tStartMs"] / 1000
        cues.append((start, start + ev.get("dDurationMs", 0) / 1000, words))
    return cues


@dataclass
class RssItem:
    guid: str
    title: str
    published: datetime | None
    audio_url: str | None
    duration_seconds: float | None


_ITUNES = "{http://www.itunes.com/dtds/podcast-1.0.dtd}"
_ATOM = "{http://www.w3.org/2005/Atom}"


def _atom_item(entry: ET.Element) -> RssItem:
    """An Atom entry (YouTube channel and playlist feeds). The entry's page link stands in for the audio URL."""
    links = entry.findall(f"{_ATOM}link")
    link = next((ln for ln in links if ln.get("rel", "alternate") == "alternate"), None)
    url = link.get("href") if link is not None else None
    try:
        published = datetime.fromisoformat((entry.findtext(f"{_ATOM}published") or entry.findtext(f"{_ATOM}updated") or "").strip())
    except ValueError:
        published = None
    title = (entry.findtext(f"{_ATOM}title") or "").strip()
    return RssItem(guid=(entry.findtext(f"{_ATOM}id") or url or title).strip(), title=title, published=published,
                   audio_url=url, duration_seconds=None)


def parse_rss(xml_text: str | bytes) -> list[RssItem]:
    """Items of an RSS 2.0 feed, or entries of an Atom feed."""
    root = ET.fromstring(xml_text)
    if root.tag == f"{_ATOM}feed":
        return [_atom_item(e) for e in root.iter(f"{_ATOM}entry")]
    items = []
    for it in root.iter("item"):
        enc = it.find("enclosure")
        pub = it.findtext("pubDate")
        try:
            published = parsedate_to_datetime(pub) if pub else None
        except (TypeError, ValueError):
            published = None
        dur = (it.findtext(f"{_ITUNES}duration") or "").strip()
        try:
            duration = seconds(dur) if dur else None
        except ValueError:
            duration = None
        title = (it.findtext("title") or "").strip()
        items.append(RssItem(
            guid=(it.findtext("guid") or (enc.get("url") if enc is not None else "") or title).strip(),
            title=title,
            published=published,
            audio_url=enc.get("url") if enc is not None else None,
            duration_seconds=duration,
        ))
    return items


def normalize_title(title: str) -> str:
    return " ".join(re.sub(r"[^\w\s]", " ", title.lower()).split())
